"""Uncalibrated experimental thermal prediction and residual baseline (Task B-07)."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Sequence

from pistonsense.contracts import CanonicalMeasurement, QualityStatus
from pistonsense.contracts.measurement import check_temporal_eligibility, select_domain_observation_time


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
    eff_domain = clock_domain if clock_domain is not None else "source_time_s"
    if eff_domain == "source_time_s" and m.timestamps.source_time_s is None and m.timestamps.observed_time_s is None:
        return m.timestamps.mono_elapsed_s
    return select_domain_observation_time(m.timestamps, clock_domain=eff_domain)


def _validate_context_obs(
    obs: CanonicalMeasurement | None,
    *,
    expected_signal_id: str,
    session_id: str,
    target_time_s: float,
    max_age_s: float,
    clock_domain: str,
    decision_time_s: float | None,
    availability_clock_domain: str | None,
    continuity_segment_id: str | None,
) -> tuple[float | None, QualityStatus]:
    if obs is None:
        return None, QualityStatus.MISSING
    if obs.signal_id != expected_signal_id:
        raise ValueError(f"Expected signal_id '{expected_signal_id}', got '{obs.signal_id}'")
    if obs.session_id != session_id:
        raise ValueError(f"Session mismatch for '{expected_signal_id}': expected '{session_id}', got '{obs.session_id}'")

    eligible, status_q, reason = check_temporal_eligibility(
        timestamps=obs.timestamps,
        observation_clock_domain=clock_domain,
        target_time_s=target_time_s,
        max_age_s=max_age_s,
        decision_time_s=decision_time_s,
        availability_clock_domain=availability_clock_domain,
        expected_continuity_segment_id=continuity_segment_id,
    )
    if not eligible:
        if status_q == QualityStatus.INVALID:
            raise ValueError(f"Invalid temporal boundary on '{expected_signal_id}': {reason}")
        return None, status_q

    if obs.quality != QualityStatus.VALID or obs.value is None:
        return None, obs.quality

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
    decision_time_s: float | None = None,
    availability_clock_domain: str | None = None,
    continuity_segment_id: str | None = None,
) -> ThermalBaselinePoint:
    """Uncalibrated linear/lagged experimental heuristic for expected CHT (no target leakage).

    Requires all three context inputs (OAT, MAP, RPM) to be VALID and causal at time_s,
    and enforces strictly prior timestamps (t < time_s) on any prior_cht_obs history.
    """
    if isinstance(time_s, bool) or not isinstance(time_s, (int, float)) or not math.isfinite(float(time_s)):
        t_val = float(time_s) if isinstance(time_s, (int, float)) and not isinstance(time_s, bool) else float("nan")
        return ThermalBaselinePoint(
            time_s=t_val,
            expected_cht_deg_c=None,
            observed_cht_deg_c=None,
            residual_deg_c=None,
            prediction_quality=QualityStatus.INVALID,
            observed_quality=QualityStatus.INVALID,
            residual_quality=QualityStatus.INVALID,
            quality=QualityStatus.INVALID,
            note="non_finite_time_s",
        )
    target_t = float(time_s)
    eff_domain = clock_domain if clock_domain is not None else "source_time_s"
    if eff_domain not in {"source_time_s", "mono_elapsed_s"}:
        raise ValueError(f"Unsupported clock_domain: {eff_domain!r}")

    if isinstance(max_age_s, bool) or not isinstance(max_age_s, (int, float)) or not math.isfinite(float(max_age_s)) or float(max_age_s) < 0.0:
        raise ValueError("max_age_s must be finite and non-negative")

    resolved_session = session_id
    if resolved_session is None:
        for candidate_obs in (cht_obs, oat_obs, map_kpa_obs, rpm_obs, *prior_cht_obs):
            if candidate_obs is not None:
                resolved_session = candidate_obs.session_id
                break
    if not resolved_session:
        raise ValueError("session_id could not be determined from inputs")

    obs_cht: float | None = None
    obs_qual: QualityStatus = QualityStatus.MISSING
    cht_eligible = False
    if cht_obs is not None:
        if cht_obs.signal_id != "cht_deg_c":
            raise ValueError(f"Expected signal_id 'cht_deg_c', got '{cht_obs.signal_id}'")
        if cht_obs.session_id != resolved_session:
            raise ValueError(f"CHT session_id '{cht_obs.session_id}' does not match '{resolved_session}'")

        obs_qual = cht_obs.quality
        eligible_cht, status_cht, reason_cht = check_temporal_eligibility(
            timestamps=cht_obs.timestamps,
            observation_clock_domain=eff_domain,
            target_time_s=target_t,
            max_age_s=float(max_age_s),
            decision_time_s=decision_time_s,
            availability_clock_domain=availability_clock_domain,
            expected_continuity_segment_id=continuity_segment_id,
        )
        if not eligible_cht:
            if status_cht == QualityStatus.INVALID:
                raise ValueError(f"Invalid temporal boundary on 'cht_deg_c': {reason_cht}")
            obs_qual = status_cht
        elif cht_obs.quality == QualityStatus.VALID and cht_obs.value is not None and math.isfinite(float(cht_obs.value)):
            obs_cht = float(cht_obs.value)
            cht_eligible = True
        elif cht_obs.quality == QualityStatus.VALID:
            obs_qual = QualityStatus.INVALID

    oat_v, oat_q = _validate_context_obs(
        oat_obs,
        expected_signal_id="oat_deg_c",
        session_id=resolved_session,
        target_time_s=target_t,
        max_age_s=float(max_age_s),
        clock_domain=eff_domain,
        decision_time_s=decision_time_s,
        availability_clock_domain=availability_clock_domain,
        continuity_segment_id=continuity_segment_id,
    )
    map_v, map_q = _validate_context_obs(
        map_kpa_obs,
        expected_signal_id="manifold_pressure_kpa",
        session_id=resolved_session,
        target_time_s=target_t,
        max_age_s=float(max_age_s),
        clock_domain=eff_domain,
        decision_time_s=decision_time_s,
        availability_clock_domain=availability_clock_domain,
        continuity_segment_id=continuity_segment_id,
    )
    rpm_v, rpm_q = _validate_context_obs(
        rpm_obs,
        expected_signal_id="engine_rpm",
        session_id=resolved_session,
        target_time_s=target_t,
        max_age_s=float(max_age_s),
        clock_domain=eff_domain,
        decision_time_s=decision_time_s,
        availability_clock_domain=availability_clock_domain,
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
        t_prior = select_domain_observation_time(p_obs.timestamps, clock_domain=eff_domain)
        if t_prior is None or not math.isfinite(t_prior) or t_prior >= target_t:
            raise ValueError(
                f"prior_cht_obs timestamp {t_prior!r} must be strictly less than target time_s={target_t}"
            )
            if decision_time_s is not None and p_obs.timestamps.available_time_s is not None:
                avail_prior = float(p_obs.timestamps.available_time_s)
                if not math.isfinite(avail_prior):
                    raise ValueError("non_finite_available_time_s on prior_cht_obs")
                req_avail_dom = availability_clock_domain if availability_clock_domain is not None else eff_domain
                ts_avail_dom = p_obs.timestamps.availability_clock_domain
                if availability_clock_domain is not None and ts_avail_dom is not None and ts_avail_dom != availability_clock_domain:
                    raise ValueError("availability_clock_domain_mismatch on prior_cht_obs")
                comp_dom = ts_avail_dom if ts_avail_dom is not None else req_avail_dom
                if comp_dom == req_avail_dom and avail_prior > float(decision_time_s):
                    continue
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
            time_s=target_t,
            expected_cht_deg_c=None,
            observed_cht_deg_c=obs_cht if cht_eligible else None,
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
            time_s=target_t,
            expected_cht_deg_c=None,
            observed_cht_deg_c=obs_cht if cht_eligible else None,
            residual_deg_c=None,
            prediction_quality=QualityStatus.INVALID,
            observed_quality=obs_qual,
            residual_quality=QualityStatus.INVALID,
            quality=QualityStatus.INVALID,
            note="non_finite_baseline_output",
        )

    if cht_eligible and obs_cht is not None:
        raw_res = obs_cht - expected
        if math.isfinite(raw_res):
            res_val: float | None = round(raw_res, 4)
            res_qual = QualityStatus.VALID
        else:
            res_val = None
            res_qual = QualityStatus.INVALID
    else:
        res_val = None
        res_qual = obs_qual

    return ThermalBaselinePoint(
        time_s=target_t,
        expected_cht_deg_c=round(expected, 4),
        observed_cht_deg_c=obs_cht if cht_eligible else None,
        residual_deg_c=res_val,
        prediction_quality=QualityStatus.VALID,
        observed_quality=obs_qual,
        residual_quality=res_qual,
        quality=QualityStatus.VALID,
        note="uncalibrated_experimental_thermal_heuristic",
    )