from __future__ import annotations

import json
from pathlib import Path

from l0_sim.dataset_builder import DatasetBuildConfig, build_initial_edge_dataset, partition_lineages


def test_lineage_partition_no_overlap() -> None:
    splits = partition_lineages(["lin_c", "lin_a", "lin_b", "lin_d"])
    train_s = set(splits["train"])
    val_s = set(splits["val"])
    test_s = set(splits["test"])

    assert train_s and val_s and test_s
    assert train_s.isdisjoint(val_s)
    assert train_s.isdisjoint(test_s)
    assert val_s.isdisjoint(test_s)
    assert train_s | val_s | test_s == {"lin_a", "lin_b", "lin_c", "lin_d"}


def test_build_initial_edge_dataset_and_truth_isolation(tmp_path: Path) -> None:
    cfg = DatasetBuildConfig(
        dataset_id="ds_e5_smoke",
        base_seed=100,
        num_lineages=3,
        duration_sec=1.0,
        dt_sec=0.5,
        waveform_windows_per_lineage=2,
        waveform_sample_rate_hz=500.0,
        waveform_duration_s=0.1,
    )
    ds_dir = build_initial_edge_dataset(cfg, tmp_path)

    thermal_rows = json.loads((ds_dir / "thermal_observations.json").read_text(encoding="utf-8"))
    mech_rows = json.loads((ds_dir / "mechanical_windows.json").read_text(encoding="utf-8"))
    truth_rows = json.loads((ds_dir / "reference_truth.json").read_text(encoding="utf-8"))
    manifest = json.loads((ds_dir / "dataset_manifest.json").read_text(encoding="utf-8"))

    assert len(thermal_rows) == 3 * 3  # 3 lineages * 3 timestamps (0.0, 0.5, 1.0)
    assert len(mech_rows) == 3 * 2     # 3 lineages * 2 windows
    assert len(truth_rows) == 3 * 3
    assert all("rul_sim_cycles" not in r for r in thermal_rows)
    assert all("rul_sim_cycles" not in r for r in mech_rows)
    assert manifest["governance_flags"]["physical_engine_validated"] is False
    assert manifest["governance_flags"]["control_authority"] == "NONE"
