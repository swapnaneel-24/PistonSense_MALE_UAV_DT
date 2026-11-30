"""Uncalibrated experimental thermal prediction and residual baseline (Task B-07)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from pistonsense.contracts import CanonicalMeasurement, QualityStatus


@dataclass(frozen=True)
class ThermalBaselinePoint:
    """Causal thermal baseline output separating prediction, observation, and residual quality."""

    time_s: float
    expected_cht_deg_c: float | None
    observed_cht_deg_c: float | None
    residual_deg_c: float | None
    prediction_quality: QualityStatus
    observed_quality: QualityStatus
    residual_quality: QualityStatus
    quality: QualityStatus
    note: str


def _obs_time_s(m: CanonicalMeasurement, *, clock_domain: str | None = None) -> float | None:
    if clock_domain == "mono_elapsed_s":
        return m.timestamps.mono_elapsed_s
    if clock_domain == "source_time_s":
        return m.timestamps.source_time_s
    if m.timestamps.source_time_s is not None:
        return m.timestamps.source_time_s
    return m.timestamps.mono_elapsed_s


def _validate_context_obs(
    obs: CanonicalMeasurement | None,
    *,
    expected_signal_id: str,
    session_id: str,
    target_time_s: float,
    max_age_s: float,
    clock_domain: str | None,
    continuity_segment_id: str | None,
) -> tuple[float | None, QualityStatus]:
    if obs is None:
        return None, QualityStatus.MISSING
    if obs.signal_id != expected_signal_id:
        raise ValueError(f"Expected signal_id '{expected_signal_id}', got '{obs.signal_id}'")
    if obs.session_id != session_id:
        raise ValueError(f"Session mismatch for '{expected_signal_id}': expected '{session_id}', got '{obs.session_id}'")
    if continuity_segment_id is not None and obs.timestamps.continuity_segment_id is not None:
        if obs.timestamps.continuity_segment_id != continuity_segment_id:
            raise ValueError(
                f"Continuity segment mismatch for '{expected_signal_id}': "
                f"expected '{continuity_segment_id}', got '{obs.timestamps.continuity_segment_id}'"
            )
    if obs.quality != QualityStatus.VALID or obs.value is None:
        return None, obs.quality

    t_obs = _obs_time_s(obs, clock_domain=clock_domain)
    if t_obs is None or not math.isfinite(t_obs) or t_obs > target_time_s:
        raise ValueError(f"Non-causal or missing timestamp on '{expected_signal_id}' for target_time_s={target_time_s}")
    if (target_time_s - t_obs) > max_age_s:
        return None, QualityStatus.STALE

    avail_t = obs.timestamps.available_time_s
    if avail_t is not None and avail_t > target_time_s:
        raise ValueError(f"Observation '{expected_signal_id}' available_time_s={avail_t} exceeds target_time_s={target_time_s}")

    val = float(obs.value)
    if not math.isfinite(val):
        return None, QualityStatus.INVALID
    return val, QualityStatus.VALID


def evaluate_causal_thermal_baseline(
    *,
    time_s: float,
    cht_obs: CanonicalMeasurement | None,
    oat_obs: CanonicalMeasurement | None,
    map_kpa_obs: CanonicalMeasurement | None,
    rpm_obs: CanonicalMeasurement | None,
    session_id: str | None = None,
    max_age_s: float = 2.0,
    prior_cht_obs: Sequence[CanonicalMeasurement] = (),
    clock_domain: str | None = None,
    continuity_segment_id: str | None = None,
) -> ThermalBaselinePoint:
    """Uncalibrated linear/lagged experimental heuristic for expected CHT (no target leakage).

    Requires all three context inputs (OAT, MAP, RPM) to be VALID and causal at time_s,
    and enforces strictly prior timestamps (t < time_s) on any prior_cht_obs history.
    """
    if not math.isfinite(time_s):
        return ThermalBaselinePoint(
            time_s=time_s,
            expected_cht_deg_c=None,
            observed_cht_deg_c=None,
            residual_deg_c=None,
            prediction_quality=QualityStatus.INVALID,
            observed_quality=QualityStatus.INVALID,
            residual_quality=QualityStatus.INVALID,
            quality=QualityStatus.INVALID,
            note="non_finite_time_s",
        )
    if max_age_s < 0.0 or not math.isfinite(max_age_s):
        raise ValueError("max_age_s must be finite and non-negative")

    resolved_session = session_id
    if resolved_session is None:
        for candidate_obs in (cht_obs, oat_obs, map_kpa_obs, rpm_obs, *prior_cht_obs):
            if candidate_obs is not None:
                resolved_session = candidate_obs.session_id
                break
    if not resolved_session:
        raise ValueError("session_id could not be determined from inputs")

    if cht_obs is not None:
        if cht_obs.signal_id != "cht_deg_c":
            raise ValueError(f"Expected signal_id 'cht_deg_c', got '{cht_obs.signal_id}'")
        if cht_obs.session_id != resolved_session:
            raise ValueError(f"CHT session_id '{cht_obs.session_id}' does not match '{resolved_session}'")

    obs_cht: float | None = None
    obs_qual: QualityStatus = QualityStatus.MISSING
    if cht_obs is not None:
        obs_qual = cht_obs.quality
        if cht_obs.quality == QualityStatus.VALID and cht_obs.value is not None and math.isfinite(float(cht_obs.value)):
            obs_cht = float(cht_obs.value)
        elif cht_obs.quality == QualityStatus.VALID:
            obs_qual = QualityStatus.INVALID

    oat_v, oat_q = _validate_context_obs(
        oat_obs,
        expected_signal_id="oat_deg_c",
        session_id=resolved_session,
        target_time_s=time_s,
        max_age_s=max_age_s,
        clock_domain=clock_domain,
        continuity_segment_id=continuity_segment_id,
    )
    map_v, map_q = _validate_context_obs(
        map_kpa_obs,
        expected_signal_id="manifold_pressure_kpa",
        session_id=resolved_session,
        target_time_s=time_s,
        max_age_s=max_age_s,
        clock_domain=clock_domain,
        continuity_segment_id=continuity_segment_id,
    )
    rpm_v, rpm_q = _validate_context_obs(
        rpm_obs,
        expected_signal_id="engine_rpm",
        session_id=resolved_session,
        target_time_s=time_s,
        max_age_s=max_age_s,
        clock_domain=clock_domain,
        continuity_segment_id=continuity_segment_id,
    )

    valid_prior_vals: list[float] = []
    for p_obs in prior_cht_obs:
        if p_obs.signal_id != "cht_deg_c":
            raise ValueError(f"prior_cht_obs must contain 'cht_deg_c', got '{p_obs.signal_id}'")
        if p_obs.session_id != resolved_session:
            raise ValueError(f"prior_cht_obs session_id '{p_obs.session_id}' does not match '{resolved_session}'")
        if continuity_segment_id is not None and p_obs.timestamps.continuity_segment_id is not None:
            if p_obs.timestamps.continuity_segment_id != continuity_segment_id:
                raise ValueError("prior_cht_obs crosses continuity segment boundary")
        t_prior = _obs_time_s(p_obs, clock_domain=clock_domain)
        if t_prior is None or not math.isfinite(t_prior) or t_prior >= time_s:
            raise ValueError(
                f"prior_cht_obs timestamp {t_prior!r} must be strictly less than target time_s={time_s}"
            )
        avail_prior = p_obs.timestamps.available_time_s
        if avail_prior is not None and avail_prior > time_s:
            raise ValueError(f"prior_cht_obs available_time_s={avail_prior} exceeds target time_s={time_s}")
        if p_obs.quality == QualityStatus.VALID and p_obs.value is not None and math.isfinite(float(p_obs.value)):
            valid_prior_vals.append(float(p_obs.value))

    context_qualities = (oat_q, map_q, rpm_q)
    if any(q == QualityStatus.INVALID for q in context_qualities):
        pred_qual = QualityStatus.INVALID
    elif any(q == QualityStatus.MISSING for q in context_qualities):
        pred_qual = QualityStatus.MISSING
    elif any(q == QualityStatus.STALE for q in context_qualities):
        pred_qual = QualityStatus.STALE
    else:
        pred_qual = QualityStatus.VALID

    if pred_qual != QualityStatus.VALID or oat_v is None or map_v is None or rpm_v is None:
        return ThermalBaselinePoint(
            time_s=time_s,
            expected_cht_deg_c=None,
            observed_cht_deg_c=obs_cht,
            residual_deg_c=None,
            prediction_quality=pred_qual,
            observed_quality=obs_qual,
            residual_quality=pred_qual if obs_qual == QualityStatus.VALID else obs_qual,
            quality=pred_qual,
            note="uncalibrated_experimental_thermal_heuristic_unavailable_context",
        )

    expected = 80.0 + 0.85 * oat_v + 0.45 * (map_v - 80.0) + 0.025 * (rpm_v - 2000.0)
    if valid_prior_vals:
        prior_mean = sum(valid_prior_vals) / len(valid_prior_vals)
        expected = 0.5 * expected + 0.5 * prior_mean

    if not math.isfinite(expected):
        return ThermalBaselinePoint(
            time_s=time_s,
            expected_cht_deg_c=None,
            observed_cht_deg_c=obs_cht,
            residual_deg_c=None,
            prediction_quality=QualityStatus.INVALID,
            observed_quality=obs_qual,
            residual_quality=QualityStatus.INVALID,
            quality=QualityStatus.INVALID,
            note="non_finite_baseline_output",
        )

    if obs_qual == QualityStatus.VALID and obs_cht is not None:
        res_val = round(obs_cht - expected, 4)
        res_qual = QualityStatus.VALID
    else:
        res_val = None
        res_qual = obs_qual

    return ThermalBaselinePoint(
        time_s=time_s,
        expected_cht_deg_c=round(expected, 4),
        observed_cht_deg_c=obs_cht,
        residual_deg_c=res_val,
        prediction_quality=QualityStatus.VALID,
        observed_quality=obs_qual,
        residual_quality=res_qual,
        quality=QualityStatus.VALID,
        note="uncalibrated_experimental_thermal_heuristic",
    )