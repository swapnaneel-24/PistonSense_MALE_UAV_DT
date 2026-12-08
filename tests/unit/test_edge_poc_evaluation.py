from __future__ import annotations

import json
from pathlib import Path

from l0_sim.edge_poc_evaluation import _partition_70_15_15, run_edge_poc_evaluation
from l0_sim.xgb_thermal_model import build_temporal_thermal_features


def test_lineage_partition_and_causal_thermal_features() -> None:
    splits = _partition_70_15_15([f"l_{i}" for i in range(10)])
    s_tr, s_va, s_te = set(splits["train"]), set(splits["val"]), set(splits["test"])
    assert s_tr.isdisjoint(s_va) and s_tr.isdisjoint(s_te) and s_va.isdisjoint(s_te)

    rows = [
        {"lineage_id": "a", "t_sec": 0.0, "rpm": 2000.0, "oat_deg_c": 15.0, "manifold_pressure_kpa": 95.0, "cht_deg_c": 150.0, "cht_quality": "VALID"},
        {"lineage_id": "a", "t_sec": 0.5, "rpm": 2100.0, "oat_deg_c": 15.0, "manifold_pressure_kpa": 95.0, "cht_deg_c": None, "cht_quality": "MISSING"},
        {"lineage_id": "a", "t_sec": 1.0, "rpm": 2200.0, "oat_deg_c": 15.0, "manifold_pressure_kpa": 95.0, "cht_deg_c": 154.0, "cht_quality": "VALID"},
    ]
    x_out, y_out, _ = build_temporal_thermal_features(rows, {"a"}, lag_steps=1, rolling_window=2)
    assert len(y_out) == 2
    assert float(y_out[-1]) == 154.0


def test_scaled_evaluation_artifacts_and_class_coverage(tmp_path: Path) -> None:
    out_dir = run_edge_poc_evaluation(
        out_dir=tmp_path / "eval",
        benchmark_reps=2,
        base_seed=42,
        lineages_per_class=3,
        steps_per_lineage=30,
        windows_per_lineage=12,
    )
    cnn_m = json.loads((out_dir / "cnn_metrics.json").read_text(encoding="utf-8"))
    th_m = json.loads((out_dir / "thermal_metrics.json").read_text(encoding="utf-8"))
    b_m = json.loads((out_dir / "benchmark_results.json").read_text(encoding="utf-8"))

    assert cnn_m["split_counts"]["test_windows"] > 0
    for split_name in ("train", "val", "test"):
        for cls_name, cnt in cnn_m["class_distribution_per_partition"][split_name].items():
            assert cnt > 0, f"Missing {cls_name} in {split_name}"

    assert th_m["valid_observations_after_feature_prep"]["test"] > 0
    assert "previous_temperature_persistence" in th_m["baselines_on_identical_test_set"]
    assert "training_mean_constant_predictor" in th_m["baselines_on_identical_test_set"]
    assert b_m["memory"]["measurement_scope"] == "traced_python_allocation_tracemalloc"
