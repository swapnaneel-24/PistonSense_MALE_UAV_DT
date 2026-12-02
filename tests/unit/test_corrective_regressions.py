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

def test_xp12_channel_specs_canonical_units_and_conversions() -> None:
    import math
    from pistonsense.adapters.xp12_raw_adapter import CHANNEL_SPECS, map_telemetry_row_to_measurements
    from pistonsense.contracts import ProvenanceCategory, QualityStatus
    from pistonsense.contracts.measurement import CANONICAL_UNITS_BY_SIGNAL

    for alias, (sig_id, unit, _) in CHANNEL_SPECS.items():
        assert sig_id in CANONICAL_UNITS_BY_SIGNAL, f"{alias} -> {sig_id} missing from CANONICAL_UNITS_BY_SIGNAL"
        assert CANONICAL_UNITS_BY_SIGNAL[sig_id] == unit, f"Unit mismatch for {sig_id}"

    row = {
        "sample_idx": "0",
        "mono_elapsed_s": "1.0",
        "sim_time_raw": "10.0",
        "map_inhg__val": "29.92126",
        "map_inhg__status": "OK",
        "oil_press_psi__val": "50.0",
        "oil_press_psi__status": "OK",
        "ias_kts_pilot__val": "100.0",
        "ias_kts_pilot__status": "OK",
        "baro_pa__val": "101325.0",
        "baro_pa__status": "OK",
        "fuel_flow_kg_sec__val": "0.005",
        "fuel_flow_kg_sec__status": "OK",
    }
    meas_list, next_t = map_telemetry_row_to_measurements(
        row,
        session_id="unit_check_s1",
        provenance=ProvenanceCategory.NATIVE,
    )
    assert next_t == 10.0
    by_sig = {m.signal_id: m for m in meas_list}
    assert by_sig["manifold_pressure_kpa"].quality == QualityStatus.VALID
    assert math.isclose(by_sig["manifold_pressure_kpa"].value, 29.92126 * 3.3863886666667, rel_tol=1e-9)
    assert math.isclose(by_sig["oil_pressure_kpa"].value, 50.0 * 6.894757293168361, rel_tol=1e-9)
    assert math.isclose(by_sig["indicated_airspeed_m_s"].value, 100.0 * 0.5144444444444445, rel_tol=1e-9)
    assert math.isclose(by_sig["atmospheric_pressure_kpa"].value, 101.325, rel_tol=1e-9)
    assert math.isclose(by_sig["fuel_flow_kg_s"].value, 0.005, rel_tol=1e-9)

def test_slice3_manifest_configuration_id_and_scope_validation(tmp_path: Path) -> None:
    sdir = _build_continuous_8frame_session(tmp_path, name="s3_cfg_sess")
    report = assess_session_integrity(sdir)
    assert report.configuration_id == "xp12_rotax914f_surrogate_v1"
    assert report.observational_only is True
    assert report.physical_engine_validated is False

    bad_dir = tmp_path / "s3_bad_scope"
    bad_dir.mkdir(parents=True, exist_ok=True)
    csv_src = sdir / "raw_telemetry.csv"
    csv_dst = bad_dir / "raw_telemetry.csv"
    csv_dst.write_bytes(csv_src.read_bytes())
    sha = hashlib.sha256(csv_dst.read_bytes()).hexdigest()
    bad_manifest = {
        "session_id": "s3_bad_scope",
        "source_id": "xp12_continuous_test",
        "provenance_category": "SIMULATED_NATIVE_XPLANE12",
        "configuration_id": "xp12_rotax914f_surrogate_v1",
        "observational_only": True,
        "physical_engine_validated": True,
        "artifacts": {"raw_telemetry_csv": {"path": "raw_telemetry.csv", "sha256": sha}},
    }
    (bad_dir / "manifest.json").write_text(json.dumps(bad_manifest, indent=2), encoding="utf-8")
    with pytest.raises(ValueError, match="physical_engine_validated"):
        assess_session_integrity(bad_dir)

def test_slice4_regime_metadata_and_dataset_admission(tmp_path: Path) -> None:
    from pistonsense.dataset.preparation import SessionCandidate, select_eligible_sessions

    sdir = _build_continuous_8frame_session(tmp_path, name="s4_regime_sess")
    report = assess_session_integrity(sdir)

    cand_steady = SessionCandidate(
        session_id="s4_regime_sess",
        lineage_id="lineage_xp12_a",
        report=report,
        regime_label="steady_state",
        configuration_fingerprint="cfg_fp_001",
    )
    cand_stationary = SessionCandidate(
        session_id="s4_regime_sess",
        lineage_id="lineage_xp12_a",
        report=report,
        regime_label="stationary",
    )

    elig, rej = select_eligible_sessions(
        [cand_steady, cand_stationary],
        task="replay_testing",
        allowed_regimes=["steady_state"],
    )
    assert [c.regime_label for c in elig] == ["steady_state"]
    assert len(rej) == 1
    assert rej[0][0] == "s4_regime_sess"
    assert "regime_not_permitted:stationary" in rej[0][1]

def test_slice5_context_gating_preserves_transient_advisory_and_separates_applicability() -> None:
    from pistonsense.baselines import ThermalBaselinePoint
    from pistonsense.contracts import QualityStatus
    from pistonsense.edge import (
        EdgeAdvisoryConfig,
        EdgeAdvisoryEvidence,
        EdgeAssessmentApplicability,
        EdgeDataQuality,
        EdgeHealthState,
        evaluate_edge_health_window,
    )

    pts = [
        ThermalBaselinePoint(1.0, 100.0, 145.0, 45.0, QualityStatus.VALID, QualityStatus.VALID, QualityStatus.VALID, QualityStatus.VALID, "transient_step"),
        ThermalBaselinePoint(2.0, 100.0, 148.0, 48.0, QualityStatus.VALID, QualityStatus.VALID, QualityStatus.VALID, QualityStatus.VALID, "transient_step"),
        ThermalBaselinePoint(3.0, 100.0, 150.0, 50.0, QualityStatus.VALID, QualityStatus.VALID, QualityStatus.VALID, QualityStatus.VALID, "transient_step"),
    ]
    cfg = EdgeAdvisoryConfig(thermal_residual_warn_deg_c=25.0, consecutive_thermal_exceedances=3)

    trans_summary = evaluate_edge_health_window(
        session_id="s5_ctx",
        thermal_points=pts,
        config=cfg,
        operating_context="transient",
    )
    assert trans_summary.data_quality == EdgeDataQuality.NOMINAL
    assert trans_summary.advisory_evidence == EdgeAdvisoryEvidence.ELEVATED
    assert trans_summary.assessment_applicability == EdgeAssessmentApplicability.LIMITED_EXPERIMENTAL
    assert trans_summary.state == EdgeHealthState.ADVISORY_ELEVATED
    assert trans_summary.max_abs_residual_deg_c == 50.0

    missing_ctx_summary = evaluate_edge_health_window(
        session_id="s5_ctx",
        thermal_points=pts,
        config=cfg,
        operating_context="missing_context",
    )
    assert missing_ctx_summary.data_quality == EdgeDataQuality.NOMINAL
    assert missing_ctx_summary.advisory_evidence == EdgeAdvisoryEvidence.ELEVATED
    assert missing_ctx_summary.assessment_applicability == EdgeAssessmentApplicability.INSUFFICIENT
    assert "missing_operating_context" in missing_ctx_summary.reasons

def test_slice7_source_independent_thermal_baseline_and_segment_isolation() -> None:
    from pistonsense.baselines import evaluate_causal_thermal_baseline
    from pistonsense.contracts import CanonicalMeasurement, ProvenanceCategory, QualityStatus, TimestampBundle

    def _mk_obs(sig: str, val: float, unit: str, t: float, src_id: str, prov: ProvenanceCategory, seg: str = "seg_0") -> CanonicalMeasurement:
        return CanonicalMeasurement(
            signal_id=sig,
            value=val,
            unit=unit,
            provenance=prov,
            quality=QualityStatus.VALID,
            timestamps=TimestampBundle(source_time_s=t, continuity_segment_id=seg),
            source_id=src_id,
            session_id="s7_thermal_sess",
        )

    prior_a = [_mk_obs("cht_deg_c", 130.0, "deg_C", 9.0, "src_alpha", ProvenanceCategory.NATIVE, "seg_0")]
    prior_b = [_mk_obs("cht_deg_c", 130.0, "deg_C", 9.0, "src_beta", ProvenanceCategory.EMULATED, "seg_0")]

    pt_a = evaluate_causal_thermal_baseline(
        time_s=10.0,
        cht_obs=_mk_obs("cht_deg_c", 142.0, "deg_C", 10.0, "src_alpha", ProvenanceCategory.NATIVE, "seg_0"),
        oat_obs=_mk_obs("oat_deg_c", 15.0, "deg_C", 10.0, "src_alpha", ProvenanceCategory.NATIVE, "seg_0"),
        map_kpa_obs=_mk_obs("manifold_pressure_kpa", 95.0, "kPa", 10.0, "src_alpha", ProvenanceCategory.NATIVE, "seg_0"),
        rpm_obs=_mk_obs("engine_rpm", 2200.0, "rpm", 10.0, "src_alpha", ProvenanceCategory.NATIVE, "seg_0"),
        prior_cht_obs=prior_a,
        continuity_segment_id="seg_0",
    )
    pt_b = evaluate_causal_thermal_baseline(
        time_s=10.0,
        cht_obs=_mk_obs("cht_deg_c", 142.0, "deg_C", 10.0, "src_beta", ProvenanceCategory.EMULATED, "seg_0"),
        oat_obs=_mk_obs("oat_deg_c", 15.0, "deg_C", 10.0, "src_beta", ProvenanceCategory.EMULATED, "seg_0"),
        map_kpa_obs=_mk_obs("manifold_pressure_kpa", 95.0, "kPa", 10.0, "src_beta", ProvenanceCategory.EMULATED, "seg_0"),
        rpm_obs=_mk_obs("engine_rpm", 2200.0, "rpm", 10.0, "src_beta", ProvenanceCategory.EMULATED, "seg_0"),
        prior_cht_obs=prior_b,
        continuity_segment_id="seg_0",
    )
    assert pt_a.expected_cht_deg_c == pt_b.expected_cht_deg_c
    assert pt_a.residual_deg_c == pt_b.residual_deg_c
    assert pt_a.prediction_quality == QualityStatus.VALID

    cross_seg_prior = [_mk_obs("cht_deg_c", 130.0, "deg_C", 9.0, "src_alpha", ProvenanceCategory.NATIVE, "seg_1")]
    with pytest.raises(ValueError, match="continuity segment"):
        evaluate_causal_thermal_baseline(
            time_s=10.0,
            cht_obs=_mk_obs("cht_deg_c", 142.0, "deg_C", 10.0, "src_alpha", ProvenanceCategory.NATIVE, "seg_0"),
            oat_obs=_mk_obs("oat_deg_c", 15.0, "deg_C", 10.0, "src_alpha", ProvenanceCategory.NATIVE, "seg_0"),
            map_kpa_obs=_mk_obs("manifold_pressure_kpa", 95.0, "kPa", 10.0, "src_alpha", ProvenanceCategory.NATIVE, "seg_0"),
            rpm_obs=_mk_obs("engine_rpm", 2200.0, "rpm", 10.0, "src_alpha", ProvenanceCategory.NATIVE, "seg_0"),
            prior_cht_obs=cross_seg_prior,
            continuity_segment_id="seg_0",
        )

def test_slice8_mechanical_dsp_numerical_and_gearbox_order_ratios() -> None:
    import math
    from pistonsense.baselines import compute_crest_factor, compute_rms, gearbox_order_ratios
    from pistonsense.contracts import ShaftReference

    assert compute_rms([]) is None
    assert compute_rms([1.0, float("nan")]) is None
    assert compute_rms([True, 1.0]) is None
    assert compute_rms([0.0, 0.0, 0.0]) == 0.0
    assert compute_crest_factor([0.0, 0.0, 0.0], eps=1e-12) is None

    large_samples = [1e200, -1e200]
    rms_large = compute_rms(large_samples)
    assert rms_large is not None and math.isfinite(rms_large)
    assert math.isclose(rms_large, 1e200, rel_tol=1e-12)
    cf_large = compute_crest_factor(large_samples, eps=1e-12)
    assert cf_large is not None and math.isclose(cf_large, 1.0, rel_tol=1e-12)

    with pytest.raises(ValueError, match="eps"):
        compute_crest_factor([1.0, 2.0], eps=0.0)

    assert gearbox_order_ratios(
        gear_ratio_crank_to_prop=2.43,
        blade_count=2,
        input_shaft_reference=ShaftReference.UNSPECIFIED,
    ) is None

    ratios = gearbox_order_ratios(
        gear_ratio_crank_to_prop=2.43,
        blade_count=2,
        input_shaft_reference=ShaftReference.CRANKSHAFT,
    )
    assert ratios is not None
    assert math.isclose(ratios["prop_shaft_order_wrt_crank"], 1.0 / 2.43, rel_tol=1e-12)
    assert math.isclose(ratios["blade_passing_order_wrt_crank"], 2.0 / 2.43, rel_tol=1e-12)

def test_slice9_gcs_digest_preserves_observational_boundary_and_rollup() -> None:
    from pistonsense.edge import (
        EdgeAdvisoryEvidence,
        EdgeAssessmentApplicability,
        EdgeDataQuality,
        EdgeHealthState,
        EdgeHealthSummary,
        EdgeMechanicalStatus,
    )
    from pistonsense.gcs import build_gcs_session_digest, render_gcs_digest_markdown

    sdir = _build_continuous_8frame_session(Path(pytest.importorskip("tempfile").mkdtemp()), name="s9_gcs_sess")
    report = assess_session_integrity(sdir)
    summary = EdgeHealthSummary(
        session_id=report.session_id,
        state=EdgeHealthState.NOMINAL,
        data_quality=EdgeDataQuality.NOMINAL,
        advisory_evidence=EdgeAdvisoryEvidence.NONE,
        assessment_applicability=EdgeAssessmentApplicability.LIMITED_EXPERIMENTAL,
        mechanical_status=EdgeMechanicalStatus.NOT_PROVIDED,
        observational_only=True,
        physical_engine_validated=False,
        valid_residual_count=4,
        non_valid_residual_count=0,
        max_abs_residual_deg_c=3.2,
        consecutive_residual_exceedances=0,
        rms_value=None,
        crest_factor_value=None,
        reasons=("within_advisory_thresholds_uncalibrated",),
    )
    digest = build_gcs_session_digest(report=report, edge_summaries=[summary])
    assert digest.session_id == report.session_id
    assert digest.configuration_id == report.configuration_id
    assert digest.observational_only is True
    assert digest.physical_engine_validated is False
    assert digest.total_valid_residuals == 4
    assert digest.peak_abs_residual_deg_c == 3.2

    md = render_gcs_digest_markdown(digest)
    assert digest.session_id in md
    assert "False" in md
