from __future__ import annotations

from pathlib import Path

from l0_sim.dataset_builder import DatasetBuildConfig, build_initial_edge_dataset
from l0_sim.edge_pipeline import run_edge_model_fusion_pipeline


def test_edge_model_fusion_pipeline_end_to_end(tmp_path: Path) -> None:
    ds_cfg = DatasetBuildConfig(
        dataset_id="ds_e8_fusion",
        base_seed=73,
        num_lineages=4,
        duration_sec=2.5,
        dt_sec=0.5,
        waveform_windows_per_lineage=4,
        waveform_sample_rate_hz=500.0,
        waveform_duration_s=0.1,
    )
    ds_dir = build_initial_edge_dataset(ds_cfg, tmp_path)
    res = run_edge_model_fusion_pipeline(dataset_dir=ds_dir)

    assert res.observational_only is True
    assert res.physical_engine_validated is False
    assert res.control_authority == "NONE"
    assert len(res.mechanical_predicted_classes) > 0
    assert len(res.thermal_predictions_deg_c) > 0
    assert len(res.thermal_residuals_deg_c) == len(res.thermal_predictions_deg_c)
    assert "# GCS Observational Digest" in res.digest_markdown
