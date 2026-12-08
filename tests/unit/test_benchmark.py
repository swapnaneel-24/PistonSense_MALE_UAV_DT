from __future__ import annotations

from pathlib import Path

from l0_sim.benchmark import benchmark_edge_pipeline, save_benchmark_report
from l0_sim.dataset_builder import DatasetBuildConfig, build_initial_edge_dataset


def test_edge_pipeline_benchmark_and_report(tmp_path: Path) -> None:
    ds_cfg = DatasetBuildConfig(
        dataset_id="ds_e10_bench",
        base_seed=105,
        num_lineages=4,
        duration_sec=2.0,
        dt_sec=0.5,
        waveform_windows_per_lineage=4,
        waveform_sample_rate_hz=500.0,
        waveform_duration_s=0.1,
    )
    ds_dir = build_initial_edge_dataset(ds_cfg, tmp_path)
    report = benchmark_edge_pipeline(dataset_dir=ds_dir, runs=2)

    assert report.runs == 2
    assert report.mean_latency_ms >= 0.0
    assert report.max_latency_ms >= report.mean_latency_ms
    assert report.mean_cpu_time_ms >= 0.0
    assert report.peak_memory_kib > 0.0
    assert report.observational_only is True
    assert report.physical_engine_validated is False
    assert report.control_authority == "NONE"

    out_file = save_benchmark_report(report, tmp_path / "bench_report.json")
    assert out_file.exists()
