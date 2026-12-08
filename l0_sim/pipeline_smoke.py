from __future__ import annotations

from pathlib import Path

from l0_sim.contract_adapter import load_l0_observations_as_measurements
from pistonsense.baselines.thermal import ThermalBaselinePoint, evaluate_causal_thermal_baseline
from pistonsense.contracts import CanonicalMeasurement
from pistonsense.edge import EdgeAdvisoryConfig, evaluate_edge_health_window
from pistonsense.gcs.digest import build_gcs_session_digest, render_gcs_digest_markdown
from pistonsense.integrity.session_integrity import SessionIntegrityReport


def run_l0_to_gcs_smoke(run_dir: Path) -> str:
    measurements = load_l0_observations_as_measurements(run_dir)
    if not measurements:
        raise ValueError(f"No measurements loaded from {run_dir}")

    session_id = measurements[0].session_id
    source_id = measurements[0].source_id

    by_time: dict[float, dict[str, CanonicalMeasurement]] = {}
    for m in measurements:
        t_s = float(m.timestamps.source_time_s)
        by_time.setdefault(t_s, {})[m.signal_id] = m

    sorted_times = sorted(by_time.keys())
    thermal_points: list[ThermalBaselinePoint] = []
    prior_cht: list[CanonicalMeasurement] = []

    for t_s in sorted_times:
        slot = by_time[t_s]
        pt = evaluate_causal_thermal_baseline(
            time_s=t_s,
            cht_obs=slot.get("cht_deg_c"),
            oat_obs=slot.get("oat_deg_c"),
            map_kpa_obs=slot.get("manifold_pressure_kpa"),
            rpm_obs=slot.get("engine_rpm"),
            session_id=session_id,
            max_age_s=2.0,
            prior_cht_obs=tuple(prior_cht[-4:]),
            clock_domain="source_time_s",
            continuity_segment_id=f"{session_id}:seg0",
        )
        thermal_points.append(pt)
        cht_m = slot.get("cht_deg_c")
        if cht_m is not None:
            prior_cht.append(cht_m)

    edge_summary = evaluate_edge_health_window(
        session_id=session_id,
        thermal_points=thermal_points,
        config=EdgeAdvisoryConfig(),
        operating_context="steady_state",
    )

    duration_s = round(sorted_times[-1] - sorted_times[0], 6) if len(sorted_times) >= 2 else None
    cadence_hz = round((len(sorted_times) - 1) / duration_s, 3) if (duration_s and duration_s > 0) else None

    report = SessionIntegrityReport(
        session_id=session_id,
        source_id=source_id,
        provenance_category="SYNTHETIC_NUMERICAL_L0",
        observational_only=True,
        physical_engine_validated=False,
        row_count=len(sorted_times),
        actual_host_duration_s=duration_s,
        effective_cadence_hz=cadence_hz,
        source_time_start_s=sorted_times[0],
        source_time_end_s=sorted_times[-1],
        checksum_status={"l0_observations": True},
        host_clock_issues=[],
        clock_events=[],
        channel_summaries={},
        intervals=[],
        task_eligibility={
            "replay_testing": False,
            "thermal_baseline_training": False,
            "mechanical_dsp_training": False,
        },
        configuration_id=None,
    )

    digest = build_gcs_session_digest(report=report, edge_summaries=[edge_summary])
    return render_gcs_digest_markdown(digest)


if __name__ == "__main__":
    md = run_l0_to_gcs_smoke(Path("outputs/l0_runs/l0_baseline_001_seed42"))
    print(md)
