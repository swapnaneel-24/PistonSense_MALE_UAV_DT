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


@dataclass(frozen=True)
class SessionAuditBundle:
    """Complete read-only observational audit bundle for a single recorded session."""

    report: SessionIntegrityReport
    edge_summary: EdgeHealthSummary
    gcs_digest: GcsSessionDigest
    markdown_report: str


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
    history_by_signal: dict[str, deque[CanonicalMeasurement]],
    signal_id: str,
    frame_t: float,
) -> CanonicalMeasurement | None:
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

    discontinuity_types = {
        member
        for member in ClockEventType
        if member.name in {"CLOCK_RESET", "CLOCK_JUMP", "CLOCK_STALL", "STALLED_SIM_CLOCK"}
    }
    discontinuity_indices: dict[int, ClockEventType] = {}
    for ev in report.clock_events:
        if ev.event_type in discontinuity_types:
            idx = getattr(ev, "frame_index", getattr(ev, "row_index", None))
            if isinstance(idx, int):
                discontinuity_indices[idx] = ev.event_type

    history_by_signal: dict[str, deque[CanonicalMeasurement]] = {}
    prior_cht_history: deque[CanonicalMeasurement] = deque(maxlen=max_history_items)
    thermal_points: list[ThermalBaselinePoint] = []
    last_src_t: float | None = None

    for frame in engine.frames():
        frame_by_sig: dict[str, CanonicalMeasurement] = {}
        frame_src_t: float | None = None
        for m in frame.measurements:
            if m.signal_id not in frame_by_sig:
                frame_by_sig[m.signal_id] = m
            src_t = _source_obs_time(m)
            if src_t is not None and frame_src_t is None:
                frame_src_t = src_t

        if frame_src_t is None and getattr(frame, "source_time_s", None) is not None:
            raw_ft = frame.source_time_s
            if not isinstance(raw_ft, bool) and math.isfinite(float(raw_ft)):
                frame_src_t = float(raw_ft)

        frame_ev = getattr(frame, "clock_event", None)
        ev_type = discontinuity_indices.get(frame.frame_index) or (
            frame_ev if frame_ev in discontinuity_types else None
        )

        if ev_type is not None or frame_src_t is None:
            history_by_signal.clear()
            prior_cht_history.clear()
            last_src_t = None
            continue

        if last_src_t is not None and frame_src_t < last_src_t:
            history_by_signal.clear()
            prior_cht_history.clear()

        cht_obs = frame_by_sig.get("cht_deg_c")
        cht_is_usable = False
        if cht_obs is not None:
            c_t = _source_obs_time(cht_obs)
            cht_is_usable = (
                c_t is not None
                and abs(c_t - frame_src_t) <= 1e-9
                and _is_available_at_source_time(cht_obs, frame_src_t)
            )

        oat_obs = _select_context_observation(frame_by_sig, history_by_signal, "oat_deg_c", frame_src_t)
        map_obs = _select_context_observation(
            frame_by_sig, history_by_signal, "manifold_pressure_kpa", frame_src_t
        )
        rpm_obs = _select_context_observation(frame_by_sig, history_by_signal, "engine_rpm", frame_src_t)

        bounded_prior_cht: list[CanonicalMeasurement] = []
        for c in prior_cht_history:
            c_t = _source_obs_time(c)
            if c_t is None:
                continue
            if (
                c_t < frame_src_t
                and _is_available_at_source_time(c, frame_src_t)
                and (frame_src_t - c_t) <= max_history_horizon_s
            ):
                bounded_prior_cht.append(c)

        try:
            pt = evaluate_causal_thermal_baseline(
                time_s=frame_src_t,
                cht_obs=cht_obs if cht_is_usable else None,
                oat_obs=oat_obs,
                map_kpa_obs=map_obs,
                rpm_obs=rpm_obs,
                session_id=report.session_id,
                prior_cht_obs=bounded_prior_cht,
                clock_domain="source_time_s",
            )
            thermal_points.append(pt)
        except ValueError:
            pass

        if (
            cht_obs is not None
            and cht_is_usable
            and cht_obs.quality == QualityStatus.VALID
            and cht_obs.value is not None
        ):
            prior_cht_history.append(cht_obs)

        for sig_id, meas in frame_by_sig.items():
            m_t = _source_obs_time(meas)
            if m_t is not None and m_t <= frame_src_t and _is_available_at_source_time(meas, frame_src_t):
                q = history_by_signal.setdefault(sig_id, deque(maxlen=max_history_items))
                q.append(meas)

        last_src_t = frame_src_t

    edge_summary = evaluate_edge_health_window(
        session_id=report.session_id,
        thermal_points=thermal_points,
        config=edge_config,
    )
    gcs_digest = build_gcs_session_digest(report=report, edge_summaries=[edge_summary])
    markdown_report = render_gcs_digest_markdown(gcs_digest)

    return SessionAuditBundle(
        report=report,
        edge_summary=edge_summary,
        gcs_digest=gcs_digest,
        markdown_report=markdown_report,
    )