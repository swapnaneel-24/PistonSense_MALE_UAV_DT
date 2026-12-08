from __future__ import annotations

from pathlib import Path
import json

from l0_sim.cnn_model import CompactCNNConfig, CompactMechanicalCNN, build_sequence_samples
from l0_sim.dataset_builder import DatasetBuildConfig, build_initial_edge_dataset


def test_compact_1d_cnn_train_predict_and_save_load(tmp_path: Path) -> None:
    ds_cfg = DatasetBuildConfig(
        dataset_id="ds_e6_cnn",
        base_seed=55,
        num_lineages=4,
        duration_sec=2.0,
        dt_sec=0.5,
        waveform_windows_per_lineage=4,
        waveform_sample_rate_hz=500.0,
        waveform_duration_s=0.1,
    )
    ds_dir = build_initial_edge_dataset(ds_cfg, tmp_path)
    mech_rows = json.loads((ds_dir / "mechanical_windows.json").read_text(encoding="utf-8"))
    splits = json.loads((ds_dir / "lineage_splits.json").read_text(encoding="utf-8"))

    all_lineages = set(splits["train"]) | set(splits["val"]) | set(splits["test"])
    x_all, y_all = build_sequence_samples(mech_rows, all_lineages, seq_len=4)
    assert x_all.shape[0] > 0
    assert x_all.shape[2] == 4

    cnn_cfg = CompactCNNConfig(seq_len=4, epochs=30, batch_size=2, random_seed=42)
    model = CompactMechanicalCNN(cnn_cfg, in_channels=x_all.shape[1])
    metrics = model.train(x_all, y_all)
    assert metrics["final_loss"] is not None

    probs = model.predict_proba(x_all)
    assert probs.shape == (x_all.shape[0], cnn_cfg.num_classes)

    saved_path = model.save(tmp_path / "cnn_ckpt")
    reloaded = CompactMechanicalCNN.load(saved_path)
    assert list(reloaded.predict(x_all)) == list(model.predict(x_all))
