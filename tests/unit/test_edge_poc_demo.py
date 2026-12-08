from __future__ import annotations

from pathlib import Path
import json

from l0_sim import edge_poc_demo
from l0_sim.dataset_builder import DatasetBuildConfig, build_initial_edge_dataset
from l0_sim.edge_pipeline import run_edge_model_fusion_pipeline


def test_edge_poc_demo_runner_writes_report(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    edge_poc_demo.main()

    report_path = tmp_path / "outputs" / "edge_poc_demo" / "benchmark_report.json"
    assert report_path.exists()
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["runs"] == 3
    assert report["observational_only"] is True
    assert report["physical_engine_validated"] is False
    assert report["control_authority"] == "NONE"


def test_fusion_elevates_on_large_thermal_residual(tmp_path: Path) -> None:
    ds_cfg = DatasetBuildConfig(
        dataset_id="ds_elevated_check",
        base_seed=42,
        num_lineages=4,
        duration_sec=2.5,
        dt_sec=0.5,
        waveform_windows_per_lineage=4,
        waveform_sample_rate_hz=500.0,
        waveform_duration_s=0.1,
    )
    ds_dir = build_initial_edge_dataset(ds_cfg, tmp_path)

    # Low threshold forces residual exceedance on synthetic test split
    res = run_edge_model_fusion_pipeline(
        dataset_dir=ds_dir,
        session_id="elevated_check",
        residual_warn_deg_c=0.01,
    )
    assert res.fused_advisory_level == "ADVISORY_ELEVATED"
