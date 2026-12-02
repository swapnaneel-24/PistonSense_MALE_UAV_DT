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


class EdgeDataQuality(str, Enum):
    """Thermal/window observation quality status independent of advisory thresholds."""

    NOMINAL = "NOMINAL"
    DEGRADED = "DEGRADED"
    INSUFFICIENT = "INSUFFICIENT"


class EdgeAdvisoryEvidence(str, Enum):
    """Threshold/persistence advisory evidence status (experimental/uncalibrated)."""

    NONE = "NONE"
    ELEVATED = "ELEVATED"


class EdgeAssessmentApplicability(str, Enum):
    """Observational applicability status (never claims physical engine validation)."""

    LIMITED_EXPERIMENTAL = "LIMITED_EXPERIMENTAL"
    INSUFFICIENT = "INSUFFICIENT"


class EdgeMechanicalStatus(str, Enum):
    """Explicit status for optional waveform/mechanical samples."""

    NOT_PROVIDED = "NOT_PROVIDED"
    VALID_OBSERVED = "VALID_OBSERVED"
    INVALID_OR_UNDEFINED = "INVALID_OR_UNDEFINED"


@dataclass(frozen=True)
class EdgeAdvisoryConfig:
    """Configurable advisory thresholds for experimental/emulated observation streams."""

    thermal_residual_warn_deg_c: float = 25.0
    consecutive_thermal_exceedances: int = 3
    min_valid_thermal_observations: int = 1
    max_streak_gap_s: float = 5.0
    crest_factor_warn_threshold: float = 6.0
    max_non_valid_fraction: float = 0.25

    def __post_init__(self) -> None:
        for fname in (
            "thermal_residual_warn_deg_c",
            "max_streak_gap_s",
            "crest_factor_warn_threshold",
        ):
            val = getattr(self, fname)
            if (
                isinstance(val, bool)
                or not isinstance(val, (int, float))
                or not math.isfinite(float(val))
                or float(val) <= 0.0
            ):
                raise ValueError(f"{fname} must be positive and finite, got {val!r}")

        for iname in ("consecutive_thermal_exceedances", "min_valid_thermal_observations"):
            ival = getattr(self, iname)
            if isinstance(ival, bool) or not isinstance(ival, int) or ival <= 0:
                raise ValueError(f"{iname} must be a positive integer, got {ival!r}")

        frac = self.max_non_valid_fraction
        if (
            isinstance(frac, bool)
            or not isinstance(frac, (int, float))
            or not math.isfinite(float(frac))
            or not (0.0 <= float(frac) <= 1.0)
        ):
            raise ValueError(f"max_non_valid_fraction must be within [0.0, 1.0], got {frac!r}")


@dataclass(frozen=True)
class EdgeHealthSummary:
    """Bounded Edge summary window (observational advisory only; no control authority).

    Note: NOMINAL indicates observations remained within configured uncalibrated
    experimental thresholds; it does not establish healthy physical engine operation.
    """

    session_id: str
    state: EdgeHealthState
    data_quality: EdgeDataQuality
    advisory_evidence: EdgeAdvisoryEvidence
    assessment_applicability: EdgeAssessmentApplicability
    mechanical_status: EdgeMechanicalStatus
    observational_only: bool
    physical_engine_validated: bool
    valid_residual_count: int
    non_valid_residual_count: int
    max_abs_residual_deg_c: float | None
    consecutive_residual_exceedances: int
    rms_value: float | None
    crest_factor_value: float | None
    reasons: tuple[str, ...]


_VALID_OPERATING_CONTEXTS = frozenset(
    {"stationary", "transient", "steady_state", "unspecified", "missing_context"}
)


def evaluate_edge_health_window(
    *,
    session_id: str,
    thermal_points: Sequence[ThermalBaselinePoint],
    waveform_samples: Sequence[float] = (),
    config: EdgeAdvisoryConfig = EdgeAdvisoryConfig(),
    operating_context: str | None = None,
) -> EdgeHealthSummary:
    """Evaluate a window of thermal baseline points and optional waveform samples causally."""
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("session_id must be a non-empty string")
    norm_ctx: str | None = None
    if operating_context is not None:
        if not isinstance(operating_context, str) or not operating_context.strip():
            raise ValueError(f"operating_context must be non-empty when provided, got {operating_context!r}")
        norm_ctx = operating_context.strip().lower()
        if norm_ctx not in _VALID_OPERATING_CONTEXTS:
            raise ValueError(f"Unsupported operating_context {operating_context!r}")

    valid_residuals: list[float] = []
    non_valid_count = 0
    streak = 0
    max_streak = 0
    last_exceed_t: float | None = None
    max_abs_res: float | None = None

    for pt in thermal_points:
        pt_t = float(pt.time_s) if math.isfinite(float(pt.time_s)) else None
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
                if pt_t is None:
                    streak = 0
                    last_exceed_t = None
                elif last_exceed_t is None:
                    streak = 1
                    last_exceed_t = pt_t
                else:
                    dt = pt_t - last_exceed_t
                    if 0.0 < dt <= config.max_streak_gap_s:
                        streak += 1
                        last_exceed_t = pt_t
                    else:
                        # Non-increasing timestamp or gap beyond threshold breaks streak continuity
                        streak = 1
                        last_exceed_t = pt_t
                if streak > max_streak:
                    max_streak = streak
            else:
                streak = 0
                last_exceed_t = None
        else:
            non_valid_count += 1
            streak = 0
            last_exceed_t = None

    rms_val: float | None = None
    cf_val: float | None = None
    if not waveform_samples:
        mech_status = EdgeMechanicalStatus.NOT_PROVIDED
    else:
        rms_val = compute_rms(waveform_samples)
        cf_val = compute_crest_factor(waveform_samples, eps=1e-9)
        if rms_val is None or cf_val is None:
            mech_status = EdgeMechanicalStatus.INVALID_OR_UNDEFINED
        else:
            mech_status = EdgeMechanicalStatus.VALID_OBSERVED

    total_pts = len(thermal_points)
    reasons: list[str] = []

    mech_elevated = (
        mech_status == EdgeMechanicalStatus.VALID_OBSERVED
        and cf_val is not None
        and cf_val >= config.crest_factor_warn_threshold
    )
    if mech_elevated and cf_val is not None:
        reasons.append(f"elevated_crest_factor:{cf_val:.3f}")
    elif mech_status == EdgeMechanicalStatus.INVALID_OR_UNDEFINED:
        reasons.append("waveform_rms_or_crest_factor_unavailable")

    if total_pts == 0 or not valid_residuals:
        reasons.append("no_valid_thermal_residuals_in_window")
        state = EdgeHealthState.ADVISORY_ELEVATED if mech_elevated else EdgeHealthState.INSUFFICIENT_DATA
        return EdgeHealthSummary(
            session_id=session_id,
            state=state,
            data_quality=EdgeDataQuality.INSUFFICIENT,
            advisory_evidence=EdgeAdvisoryEvidence.ELEVATED if mech_elevated else EdgeAdvisoryEvidence.NONE,
            assessment_applicability=EdgeAssessmentApplicability.INSUFFICIENT,
            mechanical_status=mech_status,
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

    non_valid_ratio = non_valid_count / float(total_pts)
    quality_degraded = non_valid_ratio > config.max_non_valid_fraction
    insufficient_min_obs = len(valid_residuals) < config.min_valid_thermal_observations

    if quality_degraded:
        reasons.append(f"non_valid_thermal_fraction_exceeded:{non_valid_ratio:.3f}")
    if insufficient_min_obs:
        reasons.append(
            f"below_min_valid_thermal_observations:{len(valid_residuals)}<{config.min_valid_thermal_observations}"
        )

    thermal_streak_elevated = max_streak >= config.consecutive_thermal_exceedances
    if thermal_streak_elevated:
        reasons.append(f"sustained_thermal_residual_exceedance:{max_streak}")

    any_elevated = thermal_streak_elevated or mech_elevated
    advisory_ev = EdgeAdvisoryEvidence.ELEVATED if any_elevated else EdgeAdvisoryEvidence.NONE

    if quality_degraded:
        data_q = EdgeDataQuality.DEGRADED
        applicability = EdgeAssessmentApplicability.INSUFFICIENT
    elif insufficient_min_obs:
        data_q = EdgeDataQuality.INSUFFICIENT
        applicability = EdgeAssessmentApplicability.INSUFFICIENT
    else:
        data_q = EdgeDataQuality.NOMINAL
        if norm_ctx == "missing_context":
            applicability = EdgeAssessmentApplicability.INSUFFICIENT
            reasons.append("missing_operating_context")
        else:
            applicability = EdgeAssessmentApplicability.LIMITED_EXPERIMENTAL
    if norm_ctx is not None:
        reasons.append(f"context:{norm_ctx}")

    if data_q == EdgeDataQuality.DEGRADED:
        state = EdgeHealthState.DEGRADED_QUALITY
    elif data_q == EdgeDataQuality.INSUFFICIENT:
        state = EdgeHealthState.INSUFFICIENT_DATA if not any_elevated else EdgeHealthState.ADVISORY_ELEVATED
    elif any_elevated:
        state = EdgeHealthState.ADVISORY_ELEVATED
    else:
        state = EdgeHealthState.NOMINAL
        reasons.append("within_advisory_thresholds_uncalibrated")

    return EdgeHealthSummary(
        session_id=session_id,
        state=state,
        data_quality=data_q,
        advisory_evidence=advisory_ev,
        assessment_applicability=applicability,
        mechanical_status=mech_status,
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