from __future__ import annotations

from pathlib import Path

from l0_sim.edge_poc_evaluation import run_edge_poc_evaluation


def test_edge_poc_evaluation_outputs(tmp_path: Path) -> None:
    out_dir = run_edge_poc_evaluation(out_dir=tmp_path / "eval_out", benchmark_reps=5, base_seed=42)
    expected_files = [
        "scenario_results.csv",
        "cnn_metrics.json",
        "cnn_confusion_matrix.csv",
        "thermal_metrics.json",
        "benchmark_results.json",
        "nominal_digest.md",
        "elevated_digest.md",
        "evaluation_summary.md",
    ]
    for fname in expected_files:
        assert (out_dir / fname).exists(), f"Missing {fname}"
