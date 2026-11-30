"""Observational Edge health-state aggregator over thermal and mechanical baselines (Domain C)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math
from typing import Sequence

from pistonsense.baselines import ThermalBaselinePoint, compute_crest_factor, compute_rms
from pistonsense.contracts import QualityStatus


class EdgeHealthState(str, Enum):
    """Non-controlling advisory health classification for observational monitoring (INV-11)."""

    NOMINAL = "NOMINAL"
    ADVISORY_ELEVATED = "ADVISORY_ELEVATED"
    DEGRADED_QUALITY = "DEGRADED_QUALITY"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


@dataclass(frozen=True)
class EdgeAdvisoryConfig:
    """Configurable advisory thresholds for experimental/emulated observation streams."""

    thermal_residual_warn_deg_c: float = 25.0
    consecutive_thermal_exceedances: int = 3
    crest_factor_warn_threshold: float = 6.0
    max_non_valid_fraction: float = 0.25

    def __post_init__(self) -> None:
        for fname in ("thermal_residual_warn_deg_c", "crest_factor_warn_threshold"):
            val = getattr(self, fname)
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)) or float(val) <= 0.0:
                raise ValueError(f"{fname} must be positive and finite, got {val!r}")
        if (
            isinstance(self.consecutive_thermal_exceedances, bool)
            or not isinstance(self.consecutive_thermal_exceedances, int)
            or self.consecutive_thermal_exceedances <= 0
        ):
            raise ValueError("consecutive_thermal_exceedances must be a positive integer")
        frac = self.max_non_valid_fraction
        if isinstance(frac, bool) or not isinstance(frac, (int, float)) or not math.isfinite(float(frac)) or not (0.0 <= float(frac) <= 1.0):
            raise ValueError(f"max_non_valid_fraction must be within [0.0, 1.0], got {frac!r}")


@dataclass(frozen=True)
class EdgeHealthSummary:
    """Bounded Edge summary window (observational advisory only; no control authority)."""

    session_id: str
    state: EdgeHealthState
    observational_only: bool
    physical_engine_validated: bool
    valid_residual_count: int
    non_valid_residual_count: int
    max_abs_residual_deg_c: float | None
    consecutive_residual_exceedances: int
    rms_value: float | None
    crest_factor_value: float | None
    reasons: tuple[str, ...]


def evaluate_edge_health_window(
    *,
    session_id: str,
    thermal_points: Sequence[ThermalBaselinePoint],
    waveform_samples: Sequence[float] = (),
    config: EdgeAdvisoryConfig = EdgeAdvisoryConfig(),
) -> EdgeHealthSummary:
    """Evaluate a window of thermal baseline points and optional waveform samples causally."""
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("session_id must be a non-empty string")

    valid_residuals: list[float] = []
    non_valid_count = 0
    streak = 0
    max_streak = 0
    max_abs_res: float | None = None

    for pt in thermal_points:
        if (
            pt.residual_quality == QualityStatus.VALID
            and pt.residual_deg_c is not None
            and math.isfinite(float(pt.residual_deg_c))
        ):
            res = float(pt.residual_deg_c)
            valid_residuals.append(res)
            abs_res = abs(res)
            max_abs_res = abs_res if max_abs_res is None else max(max_abs_res, abs_res)
            if abs_res >= config.thermal_residual_warn_deg_c:
                streak += 1
                if streak > max_streak:
                    max_streak = streak
            else:
                streak = 0
        else:
            non_valid_count += 1
            streak = 0

    total_pts = len(thermal_points)
    rms_val = compute_rms(waveform_samples) if waveform_samples else None
    cf_val = compute_crest_factor(waveform_samples, eps=1e-9) if waveform_samples else None

    reasons: list[str] = []
    if total_pts == 0 or not valid_residuals:
        reasons.append("no_valid_thermal_residuals_in_window")
        return EdgeHealthSummary(
            session_id=session_id,
            state=EdgeHealthState.INSUFFICIENT_DATA,
            observational_only=True,
            physical_engine_validated=False,
            valid_residual_count=len(valid_residuals),
            non_valid_residual_count=non_valid_count,
            max_abs_residual_deg_c=max_abs_res,
            consecutive_residual_exceedances=max_streak,
            rms_value=rms_val,
            crest_factor_value=cf_val,
            reasons=tuple(reasons),
        )

    non_valid_ratio = non_valid_count / float(total_pts)
    if non_valid_ratio > config.max_non_valid_fraction:
        reasons.append(f"non_valid_thermal_fraction_exceeded:{non_valid_ratio:.3f}")

    if max_streak >= config.consecutive_thermal_exceedances:
        reasons.append(f"sustained_thermal_residual_exceedance:{max_streak}")

    if cf_val is not None and cf_val >= config.crest_factor_warn_threshold:
        reasons.append(f"elevated_crest_factor:{cf_val:.3f}")

    if any(r.startswith("sustained_thermal_residual_exceedance") or r.startswith("elevated_crest_factor") for r in reasons):
        state = EdgeHealthState.ADVISORY_ELEVATED
    elif any(r.startswith("non_valid_thermal_fraction_exceeded") for r in reasons):
        state = EdgeHealthState.DEGRADED_QUALITY
    else:
        state = EdgeHealthState.NOMINAL
        reasons.append("within_advisory_thresholds_uncalibrated")

    return EdgeHealthSummary(
        session_id=session_id,
        state=state,
        observational_only=True,
        physical_engine_validated=False,
        valid_residual_count=len(valid_residuals),
        non_valid_residual_count=non_valid_count,
        max_abs_residual_deg_c=round(max_abs_res, 4) if max_abs_res is not None else None,
        consecutive_residual_exceedances=max_streak,
        rms_value=round(rms_val, 6) if rms_val is not None else None,
        crest_factor_value=round(cf_val, 6) if cf_val is not None else None,
        reasons=tuple(reasons),
    )