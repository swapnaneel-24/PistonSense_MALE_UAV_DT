"""Deterministic read-only session audit orchestrator across integrity, replay, Edge, and GCS."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
from pathlib import Path

from pistonsense.baselines import ThermalBaselinePoint, evaluate_causal_thermal_baseline
from pistonsense.contracts import CanonicalMeasurement, QualityStatus
from pistonsense.edge import EdgeAdvisoryConfig, EdgeHealthSummary, evaluate_edge_health_window
from pistonsense.gcs import GcsSessionDigest, build_gcs_session_digest, render_gcs_digest_markdown
from pistonsense.integrity import (
    ClockEventType,
    SessionIntegrityReport,
    SessionReplayEngine,
    assess_session_integrity,
)

_DISCONTINUITY_EVENTS: frozenset[ClockEventType] = frozenset(
    {
        ClockEventType.SUSTAINED_STALL,
        ClockEventType.CLOCK_RESET,
        ClockEventType.CLOCK_JUMP,
        ClockEventType.MISSING_SOURCE_CLOCK,
    }
)


@dataclass(frozen=True)
class AuditCoverageSummary:
    """Explicit frame and residual coverage accounting for an offline audit run."""

    input_frame_count: int
    evaluated_frame_count: int
    valid_residual_count: int
    non_valid_residual_count: int
    skipped_frame_count: int
    skipped_frame_reasons: dict[str, int]
    evaluated_valid_fraction: float | None
    audit_coverage: float | None


@dataclass(frozen=True)
class SessionAuditBundle:
    """Complete read-only observational audit bundle for a single recorded session."""

    report: SessionIntegrityReport
    edge_summary: EdgeHealthSummary
    gcs_digest: GcsSessionDigest
    markdown_report: str
    coverage: AuditCoverageSummary | None = None


def _validate_history_config(max_history_horizon_s: float, max_history_items: int) -> tuple[float, int]:
    if (
        isinstance(max_history_horizon_s, bool)
        or not isinstance(max_history_horizon_s, (int, float))
        or not math.isfinite(float(max_history_horizon_s))
        or float(max_history_horizon_s) <= 0.0
    ):
        raise ValueError(f"max_history_horizon_s must be finite and positive, got {max_history_horizon_s!r}")
    if isinstance(max_history_items, bool) or not isinstance(max_history_items, int) or max_history_items <= 0:
        raise ValueError(f"max_history_items must be a positive integer, got {max_history_items!r}")
    return float(max_history_horizon_s), max_history_items


def _source_obs_time(m: CanonicalMeasurement) -> float | None:
    """Return observation time strictly in source_time_s; never fall back to mono_elapsed_s."""
    src_t = m.timestamps.source_time_s
    if src_t is None or isinstance(src_t, bool) or not math.isfinite(float(src_t)):
        return None
    return float(src_t)


def _is_available_at_source_time(m: CanonicalMeasurement, t_s: float) -> bool:
    """Check availability at t_s only within a compatible source-time domain (never mono_elapsed_s)."""
    avail_t = m.timestamps.available_time_s
    if avail_t is None:
        return True
    if isinstance(avail_t, bool) or not math.isfinite(float(avail_t)):
        return False
    avail_dom = m.timestamps.availability_clock_domain
    if avail_dom == "mono_elapsed_s" and m.timestamps.clock_domain != "mono_elapsed_s":
        return True
    if avail_dom is not None and avail_dom not in {"source_time_s", "emulated_source_time"}:
        return True
    return float(avail_t) <= t_s


def _latest_source_observation_at_or_before(
    observations: deque[CanonicalMeasurement],
    t_s: float,
) -> CanonicalMeasurement | None:
    """Return latest available observation with source_time_s <= t_s without skipping newer non-VALID rows."""
    best: CanonicalMeasurement | None = None
    best_t: float | None = None
    for m in observations:
        obs_t = _source_obs_time(m)
        if obs_t is None or obs_t > t_s:
            continue
        if not _is_available_at_source_time(m, t_s):
            continue
        if best_t is None or obs_t >= best_t:
            best = m
            best_t = obs_t
    return best


def _select_context_observation(
    frame_by_sig: dict[str, CanonicalMeasurement],
    ambiguous_sigs: set[str],
    history_by_signal: dict[str, deque[CanonicalMeasurement]],
    signal_id: str,
    frame_t: float,
) -> CanonicalMeasurement | None:
    if signal_id in ambiguous_sigs:
        return None
    current = frame_by_sig.get(signal_id)
    if current is not None:
        obs_t = _source_obs_time(current)
        if obs_t is not None and obs_t <= frame_t and _is_available_at_source_time(current, frame_t):
            return current
    hist_q = history_by_signal.get(signal_id)
    if not hist_q:
        return None
    return _latest_source_observation_at_or_before(hist_q, frame_t)


def run_offline_session_audit(
    session_dir: Path,
    *,
    replay_mode: str = "causal",
    stall_threshold_s: float = 1.5,
    jump_threshold_s: float = 1.0,
    max_history_horizon_s: float = 30.0,
    max_history_items: int = 128,
    edge_config: EdgeAdvisoryConfig = EdgeAdvisoryConfig(),
) -> SessionAuditBundle:
    """Run integrity assessment, replay, causal thermal baseline, Edge window, and GCS digest."""
    horizon_s, hist_items = _validate_history_config(max_history_horizon_s, max_history_items)

    report = assess_session_integrity(
        session_dir,
        stall_threshold_s=stall_threshold_s,
        jump_threshold_s=jump_threshold_s,
    )
    engine = SessionReplayEngine(
        session_dir,
        replay_mode=replay_mode,
        stall_threshold_s=stall_threshold_s,
        jump_threshold_s=jump_threshold_s,
    )

    history_by_signal: dict[str, deque[CanonicalMeasurement]] = {}
    prior_cht_history: deque[CanonicalMeasurement] = deque(maxlen=hist_items)
    segment_points: list[ThermalBaselinePoint] = []
    edge_summaries: list[EdgeHealthSummary] = []
    last_src_t: float | None = None
    last_valid_mono_t: float | None = None
    active_segment_id: str | None = None

    input_frame_count = 0
    evaluated_frame_count = 0
    valid_residual_count = 0
    non_valid_residual_count = 0
    skipped_frame_count = 0
    skipped_reasons: dict[str, int] = {}

    def _record_skip(reason: str) -> None:
        nonlocal skipped_frame_count
        skipped_frame_count += 1
        skipped_reasons[reason] = skipped_reasons.get(reason, 0) + 1

    def _flush_segment() -> None:
        nonlocal segment_points
        if segment_points:
            edge_summaries.append(
                evaluate_edge_health_window(
                    session_id=report.session_id,
                    thermal_points=segment_points,
                    config=edge_config,
                )
            )
            segment_points = []

    for frame in engine.frames():
        input_frame_count += 1

        # Detect conflicting/ambiguous duplicate measurements for the same signal_id within one frame
        frame_by_sig: dict[str, CanonicalMeasurement] = {}
        ambiguous_sigs: set[str] = set()
        frame_src_t: float | None = frame.source_time_s
        for m in frame.measurements:
            existing = frame_by_sig.get(m.signal_id)
            if existing is None:
                frame_by_sig[m.signal_id] = m
            elif (
                existing.value != m.value
                or existing.quality != m.quality
                or existing.engine_id != m.engine_id
                or existing.source_id != m.source_id
                or existing.shaft_reference != m.shaft_reference
                or existing.provenance != m.provenance
                or existing.timestamps != m.timestamps
            ):
                ambiguous_sigs.add(m.signal_id)
            src_t = _source_obs_time(m)
            if src_t is not None and frame_src_t is None:
                frame_src_t = src_t

        if frame.clock_event in _DISCONTINUITY_EVENTS or frame_src_t is None:
            _flush_segment()
            history_by_signal.clear()
            prior_cht_history.clear()
            last_src_t = None
            last_valid_mono_t = None
            active_segment_id = None
            reason = frame.clock_event.value.lower() if frame.clock_event in _DISCONTINUITY_EVENTS else "missing_source_time"
            _record_skip(reason)
            continue

        if frame.mono_elapsed_s is not None and last_valid_mono_t is not None and frame.mono_elapsed_s < last_valid_mono_t:
            _flush_segment()
            history_by_signal.clear()
            prior_cht_history.clear()
            last_src_t = None
            if frame.mono_elapsed_s is not None:
                last_valid_mono_t = frame.mono_elapsed_s
            active_segment_id = None
            _record_skip("reversed_mono_clock")
            continue

        if last_src_t is not None and frame_src_t < last_src_t:
            _flush_segment()
            history_by_signal.clear()
            prior_cht_history.clear()
            last_src_t = None
            if frame.mono_elapsed_s is not None:
                last_valid_mono_t = frame.mono_elapsed_s
            active_segment_id = None
            _record_skip("non_monotonic_source_time")
            continue

        if active_segment_id is not None and frame.continuity_segment_id != active_segment_id:
            _flush_segment()
            history_by_signal.clear()
            prior_cht_history.clear()
        active_segment_id = frame.continuity_segment_id

        cht_obs = None if "cht_deg_c" in ambiguous_sigs else frame_by_sig.get("cht_deg_c")
        cht_is_usable = False
        if cht_obs is not None:
            c_t = _source_obs_time(cht_obs)
            cht_is_usable = (
                c_t is not None
                and abs(c_t - frame_src_t) <= 1e-9
                and _is_available_at_source_time(cht_obs, frame_src_t)
            )

        oat_obs = _select_context_observation(frame_by_sig, ambiguous_sigs, history_by_signal, "oat_deg_c", frame_src_t)
        map_obs = _select_context_observation(
            frame_by_sig, ambiguous_sigs, history_by_signal, "manifold_pressure_kpa", frame_src_t
        )
        rpm_obs = _select_context_observation(frame_by_sig, ambiguous_sigs, history_by_signal, "engine_rpm", frame_src_t)

        bounded_prior_cht: list[CanonicalMeasurement] = []
        for c in prior_cht_history:
            c_t = _source_obs_time(c)
            if c_t is None:
                continue
            if (
                c_t < frame_src_t
                and _is_available_at_source_time(c, frame_src_t)
                and (frame_src_t - c_t) <= horizon_s
            ):
                bounded_prior_cht.append(c)

        pt = evaluate_causal_thermal_baseline(
            time_s=frame_src_t,
            cht_obs=cht_obs if cht_is_usable else None,
            oat_obs=oat_obs,
            map_kpa_obs=map_obs,
            rpm_obs=rpm_obs,
            session_id=report.session_id,
            prior_cht_obs=bounded_prior_cht,
            clock_domain="source_time_s",
            decision_time_s=frame.mono_elapsed_s,
            availability_clock_domain="mono_elapsed_s" if frame.mono_elapsed_s is not None else None,
            continuity_segment_id=frame.continuity_segment_id,
        )
        segment_points.append(pt)
        evaluated_frame_count += 1
        if pt.residual_quality == QualityStatus.VALID and pt.residual_deg_c is not None:
            valid_residual_count += 1
        else:
            non_valid_residual_count += 1

        if (
            cht_obs is not None
            and cht_is_usable
            and cht_obs.quality == QualityStatus.VALID
            and cht_obs.value is not None
        ):
            prior_cht_history.append(cht_obs)

        for sig_id, meas in frame_by_sig.items():
            if sig_id in ambiguous_sigs:
                continue
            m_t = _source_obs_time(meas)
            if m_t is not None and m_t <= frame_src_t and _is_available_at_source_time(meas, frame_src_t):
                q = history_by_signal.setdefault(sig_id, deque(maxlen=hist_items))
                q.append(meas)

        last_src_t = frame_src_t
        if frame.mono_elapsed_s is not None:
            last_valid_mono_t = frame.mono_elapsed_s

    _flush_segment()
    if not edge_summaries:
        edge_summaries.append(
            evaluate_edge_health_window(
                session_id=report.session_id,
                thermal_points=[],
                config=edge_config,
            )
        )

    primary_edge = edge_summaries[0]
    gcs_digest = build_gcs_session_digest(report=report, edge_summaries=edge_summaries)
    markdown_report = render_gcs_digest_markdown(gcs_digest)

    coverage = AuditCoverageSummary(
        input_frame_count=input_frame_count,
        evaluated_frame_count=evaluated_frame_count,
        valid_residual_count=valid_residual_count,
        non_valid_residual_count=non_valid_residual_count,
        skipped_frame_count=skipped_frame_count,
        skipped_frame_reasons=skipped_reasons,
        evaluated_valid_fraction=(valid_residual_count / evaluated_frame_count) if evaluated_frame_count > 0 else None,
        audit_coverage=(valid_residual_count / input_frame_count) if input_frame_count > 0 else None,
    )

    return SessionAuditBundle(
        report=report,
        edge_summary=primary_edge,
        gcs_digest=gcs_digest,
        markdown_report=markdown_report,
        coverage=coverage,
    )