"""Deterministic read-only session audit orchestrator across integrity, replay, Edge, and GCS."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from pistonsense.baselines import ThermalBaselinePoint, evaluate_causal_thermal_baseline
from pistonsense.contracts import CanonicalMeasurement, QualityStatus
from pistonsense.edge import EdgeAdvisoryConfig, EdgeHealthSummary, evaluate_edge_health_window
from pistonsense.gcs import GcsSessionDigest, build_gcs_session_digest, render_gcs_digest_markdown
from pistonsense.integrity import (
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


def _latest_valid_before(
    history_by_signal: dict[str, list[CanonicalMeasurement]],
    signal_id: str,
    t_s: float,
) -> CanonicalMeasurement | None:
    best: CanonicalMeasurement | None = None
    best_t: float | None = None
    for m in history_by_signal.get(signal_id, ()):
        if m.quality != QualityStatus.VALID or m.value is None:
            continue
        obs_t = m.timestamps.source_time_s if m.timestamps.source_time_s is not None else m.timestamps.mono_elapsed_s
        if obs_t is None or obs_t > t_s:
            continue
        if best_t is None or obs_t >= best_t:
            best = m
            best_t = obs_t
    return best


def run_offline_session_audit(
    session_dir: Path,
    *,
    replay_mode: str = "causal",
    stall_threshold_s: float = 1.5,
    jump_threshold_s: float = 1.0,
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

    history_by_signal: dict[str, list[CanonicalMeasurement]] = {}
    prior_cht_history: list[CanonicalMeasurement] = []
    thermal_points: list[ThermalBaselinePoint] = []

    for frame in engine.frames():
        by_sig: dict[str, CanonicalMeasurement] = {}
        frame_t: float | None = None
        for m in frame.measurements:
            by_sig[m.signal_id] = m
            obs_t = m.timestamps.source_time_s if m.timestamps.source_time_s is not None else m.timestamps.mono_elapsed_s
            if obs_t is not None and frame_t is None:
                frame_t = obs_t

        if frame_t is not None:
            cht_obs = by_sig.get("cht_deg_c")
            oat_obs = by_sig.get("oat_deg_c") or _latest_valid_before(history_by_signal, "oat_deg_c", frame_t)
            map_obs = by_sig.get("manifold_pressure_kpa") or _latest_valid_before(
                history_by_signal, "manifold_pressure_kpa", frame_t
            )
            rpm_obs = by_sig.get("engine_rpm") or _latest_valid_before(history_by_signal, "engine_rpm", frame_t)

            strictly_prior_cht = [
                c
                for c in prior_cht_history
                if c.quality == QualityStatus.VALID
                and c.value is not None
                and (
                    (c.timestamps.source_time_s is not None and c.timestamps.source_time_s < frame_t)
                    or (
                        c.timestamps.source_time_s is None
                        and c.timestamps.mono_elapsed_s is not None
                        and c.timestamps.mono_elapsed_s < frame_t
                    )
                )
            ]

            pt = evaluate_causal_thermal_baseline(
                time_s=frame_t,
                cht_obs=cht_obs,
                oat_obs=oat_obs,
                map_kpa_obs=map_obs,
                rpm_obs=rpm_obs,
                session_id=report.session_id,
                prior_cht_obs=strictly_prior_cht,
            )
            thermal_points.append(pt)

            if (
                cht_obs is not None
                and cht_obs.quality == QualityStatus.VALID
                and cht_obs.value is not None
            ):
                prior_cht_history.append(cht_obs)

        for m in frame.measurements:
            history_by_signal.setdefault(m.signal_id, []).append(m)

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