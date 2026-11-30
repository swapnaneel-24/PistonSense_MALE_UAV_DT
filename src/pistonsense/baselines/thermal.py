"""Causal healthy-state thermal baseline and residual helper (Task B-07)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from pistonsense.contracts import CanonicalMeasurement, QualityStatus


@dataclass(frozen=True)
class ThermalBaselinePoint:
    """Causal thermal baseline output without leaking current target temperature."""

    time_s: float
    expected_cht_deg_c: float | None
    observed_cht_deg_c: float | None
    residual_deg_c: float | None
    quality: QualityStatus
    note: str


def _valid_val(m: CanonicalMeasurement | None) -> float | None:
    if m is None or m.quality != QualityStatus.VALID or m.value is None:
        return None
    return float(m.value) if math.isfinite(float(m.value)) else None


def evaluate_causal_thermal_baseline(
    *,
    time_s: float,
    cht_obs: CanonicalMeasurement | None,
    oat_obs: CanonicalMeasurement | None,
    map_kpa_obs: CanonicalMeasurement | None,
    rpm_obs: CanonicalMeasurement | None,
    prior_cht_vals: Sequence[float] = (),
) -> ThermalBaselinePoint:
    """Simple causal linear/lagged baseline for expected CHT (no current target leakage).

    Uses only causal context inputs (OAT, MAP, RPM) and optional strictly prior CHT history
    (never the current observed CHT to predict itself). Returns None values when inputs are
    missing, non-VALID, or non-finite.
    """
    oat_v = _valid_val(oat_obs)
    map_v = _valid_val(map_kpa_obs)
    rpm_v = _valid_val(rpm_obs)
    obs_cht = _valid_val(cht_obs)

    if not math.isfinite(time_s):
        return ThermalBaselinePoint(
            time_s=time_s,
            expected_cht_deg_c=None,
            observed_cht_deg_c=obs_cht,
            residual_deg_c=None,
            quality=QualityStatus.INVALID,
            note="non_finite_time_s",
        )

    if oat_v is None and map_v is None and rpm_v is None and not prior_cht_vals:
        return ThermalBaselinePoint(
            time_s=time_s,
            expected_cht_deg_c=None,
            observed_cht_deg_c=obs_cht,
            residual_deg_c=None,
            quality=QualityStatus.MISSING,
            note="no_valid_causal_context_inputs",
        )

    # Simple deterministic linear combination over available causal context + prior CHT mean
    expected = 80.0
    if oat_v is not None:
        expected += 0.85 * oat_v
    if map_v is not None:
        expected += 0.45 * (map_v - 80.0)
    if rpm_v is not None:
        expected += 0.025 * (rpm_v - 2000.0)

    finite_prior = [float(x) for x in prior_cht_vals if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x))]
    if finite_prior:
        prior_mean = sum(finite_prior) / len(finite_prior)
        expected = 0.5 * expected + 0.5 * prior_mean

    if not math.isfinite(expected):
        return ThermalBaselinePoint(
            time_s=time_s,
            expected_cht_deg_c=None,
            observed_cht_deg_c=obs_cht,
            residual_deg_c=None,
            quality=QualityStatus.INVALID,
            note="non_finite_baseline_output",
        )

    residual = (obs_cht - expected) if obs_cht is not None else None
    out_qual = QualityStatus.VALID if obs_cht is not None else QualityStatus.MISSING
    return ThermalBaselinePoint(
        time_s=time_s,
        expected_cht_deg_c=round(expected, 4),
        observed_cht_deg_c=obs_cht,
        residual_deg_c=round(residual, 4) if residual is not None else None,
        quality=out_qual,
        note="unvalidated_linear_causal_baseline_experimental",
    )