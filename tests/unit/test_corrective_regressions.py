"""End-to-end temporal, continuity, round-trip, and scope/CLI regressions."""

import hashlib
import json
from pathlib import Path
import pytest

from pistonsense.baselines import ThermalBaselinePoint, evaluate_causal_thermal_baseline
from pistonsense.contracts import CanonicalMeasurement, ProvenanceCategory, QualityStatus, TimestampBundle
from pistonsense.contracts.measurement import check_temporal_eligibility
from pistonsense.edge import EdgeAdvisoryConfig, EdgeHealthState, evaluate_edge_health_window
from pistonsense.gcs import build_gcs_session_digest
from pistonsense.integrity import assess_session_integrity, build_pilot_freeze_fixture_session
from pistonsense.pipeline import run_offline_session_audit
from pistonsense.pipeline.cli import main as cli_main


def _tree_snapshot(root: Path) -> dict[str, tuple[str, str | None]]:
    snap: dict[str, tuple[str, str | None]] = {}
    for p in sorted(root.rglob("*")):
        rel = str(p.relative_to(root))
        if p.is_symlink():
            snap[rel] = ("symlink", None)
        elif p.is_dir():
            snap[rel] = ("dir", None)
        elif p.is_file():
            snap[rel] = ("file", hashlib.sha256(p.read_bytes()).hexdigest())
    return snap


def _build_continuous_8frame_session(tmp_path: Path, *, name: str = "cont_8f") -> Path:
    sdir = tmp_path / name
    sdir.mkdir(parents=True, exist_ok=True)
    header = (
        "sample_idx,recv_utc_iso,mono_elapsed_s,sim_time_raw,"
        "oat_degc__val,oat_degc__status,"
        "map_inhg__val,map_inhg__status,"
        "rpm_cockpit__val,rpm_cockpit__status,"
        "cht_cockpit__val,cht_cockpit__status"
    )
    rows = [header]
    for i in range(8):
        t_val = 10.0 + 0.5 * i
        m_val = 1.0 + 0.5 * i
        cht_val = 140.0 + 1.0 * i
        rows.append(
            f"{i},2026-12-01T00:00:0{i}Z,{m_val:.2f},{t_val:.2f},"
            f"15.0,OK,29.0,OK,2300.0,OK,{cht_val:.2f},OK"
        )
    csv_path = sdir / "raw_telemetry.csv"
    csv_path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    csv_sha = hashlib.sha256(csv_path.read_bytes()).hexdigest()
    manifest = {
        "session_id": name,
        "source_id": "xp12_continuous_test",
        "provenance_category": "SIMULATED_NATIVE_XPLANE12",
        "configuration_id": "xp12_rotax914f_surrogate_v1",
        "observational_only": True,
        "physical_engine_validated": False,
        "artifacts": {
            "raw_telemetry_csv": {"path": "raw_telemetry.csv", "sha256": csv_sha}
        },
    }
    (sdir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return sdir


def test_continuous_8frame_session_segment_and_coverage(tmp_path: Path) -> None:
    sdir = _build_continuous_8frame_session(tmp_path)
    before = _tree_snapshot(sdir)
    bundle = run_offline_session_audit(sdir, replay_mode="causal", stall_threshold_s=1.5, jump_threshold_s=2.0)
    assert _tree_snapshot(sdir) == before
    assert bundle.coverage is not None
    assert bundle.coverage.input_frame_count == 8
    assert bundle.coverage.evaluated_frame_count == 8
    assert bundle.coverage.skipped_frame_count == 0
    assert bundle.coverage.audit_coverage == 1.0
    assert bundle.gcs_digest.window_count == 1
    assert bundle.gcs_digest.window_statuses[0]["state"] == EdgeHealthState.NOMINAL.value
    assert bundle.gcs_digest.total_valid_residuals == 8


def test_delayed_availability_and_exceedance_streak_boundary() -> None:
    delayed_obs = CanonicalMeasurement(
        signal_id="oat_deg_c",
        value=15.0,
        unit="deg_C",
        provenance=ProvenanceCategory.EMULATED,
        quality=QualityStatus.VALID,
        timestamps=TimestampBundle(
            source_time_s=100.0,
            mono_elapsed_s=12.0,
            clock_domain="source_time_s",
            availability_clock_domain="mono_elapsed_s",
            available_time_s=12.0,
        ),
        source_id="emu",
        session_id="s_delay",
    )
    ok_early, q_early, _ = check_temporal_eligibility(
        timestamps=delayed_obs.timestamps,
        observation_clock_domain="source_time_s",
        target_time_s=100.0,
        decision_time_s=11.9,
        availability_clock_domain="mono_elapsed_s",
    )
    assert ok_early is False and q_early == QualityStatus.MISSING

    ok_ready, q_ready, _ = check_temporal_eligibility(
        timestamps=delayed_obs.timestamps,
        observation_clock_domain="source_time_s",
        target_time_s=100.0,
        decision_time_s=12.0,
        availability_clock_domain="mono_elapsed_s",
    )
    assert ok_ready is True and q_ready == QualityStatus.VALID

    pts = [
        ThermalBaselinePoint(1.0, 100.0, 135.0, 35.0, QualityStatus.VALID, QualityStatus.VALID, QualityStatus.VALID, QualityStatus.VALID, "ok"),
        ThermalBaselinePoint(2.0, 100.0, 135.0, 35.0, QualityStatus.VALID, QualityStatus.VALID, QualityStatus.VALID, QualityStatus.VALID, "ok"),
    ]
    summary = evaluate_edge_health_window(
        session_id="s_delay",
        thermal_points=pts,
        config=EdgeAdvisoryConfig(thermal_residual_warn_deg_c=25.0, consecutive_thermal_exceedances=3),
    )
    assert summary.consecutive_residual_exceedances == 2
    assert summary.state == EdgeHealthState.NOMINAL


def test_reporting_roundtrip_and_contradictory_scope_rejected(tmp_path: Path, capsys) -> None:
    sdir = _build_continuous_8frame_session(tmp_path, name="rt_sess")
    out_dir = tmp_path / "rt_out"
    rc = cli_main([str(sdir), "--out-dir", str(out_dir)])
    assert rc == 0
    stdout_obj = json.loads(capsys.readouterr().out)
    file_obj = json.loads((out_dir / "rt_sess" / "gcs_digest.json").read_text(encoding="utf-8"))
    assert stdout_obj["sessions"][0] == file_obj
    assert "data_quality_counts" in file_obj
    assert "window_statuses" in file_obj
    assert "coverage" in file_obj

    rep = assess_session_integrity(sdir)
    bad_rep = rep.__class__(**{**rep.__dict__, "physical_engine_validated": True})
    with pytest.raises(ValueError):
        build_gcs_session_digest(report=bad_rep, edge_summaries=[])

    fdir = build_pilot_freeze_fixture_session(tmp_path)
    f_bundle = run_offline_session_audit(fdir)
    assert f_bundle.gcs_digest.observational_only is True

    pt = evaluate_causal_thermal_baseline(
        time_s=1010.0,
        cht_obs=CanonicalMeasurement("cht_deg_c", 150.0, "deg_C", ProvenanceCategory.EMULATED, QualityStatus.VALID, TimestampBundle(source_time_s=1010.0), "emu", "rt_sess"),
        oat_obs=CanonicalMeasurement("oat_deg_c", 15.0, "deg_C", ProvenanceCategory.EMULATED, QualityStatus.VALID, TimestampBundle(source_time_s=1010.0), "emu", "rt_sess"),
        map_kpa_obs=CanonicalMeasurement("manifold_pressure_kpa", 98.0, "kPa", ProvenanceCategory.EMULATED, QualityStatus.VALID, TimestampBundle(source_time_s=1010.0), "emu", "rt_sess"),
        rpm_obs=CanonicalMeasurement("engine_rpm", 2300.0, "rpm", ProvenanceCategory.EMULATED, QualityStatus.VALID, TimestampBundle(source_time_s=1010.0), "emu", "rt_sess"),
    )
    assert pt.residual_quality == QualityStatus.VALID
