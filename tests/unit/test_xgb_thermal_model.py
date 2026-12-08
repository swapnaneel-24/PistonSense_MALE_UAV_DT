from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from l0_sim.dataset_builder import DatasetBuildConfig, build_initial_edge_dataset
from l0_sim.xgb_thermal_model import (
    TemporalThermalRegressor,
    XGBThermalConfig,
    build_temporal_thermal_features,
)


def test_xgb_temporal_thermal_train_predict_residuals_and_save_load(tmp_path: Path) -> None:
    ds_cfg = DatasetBuildConfig(
        dataset_id="ds_e7_xgb",
        base_seed=88,
        num_lineages=4,
        duration_sec=3.0,
        dt_sec=0.5,
        waveform_windows_per_lineage=2,
        waveform_sample_rate_hz=500.0,
        waveform_duration_s=0.1,
    )
    ds_dir = build_initial_edge_dataset(ds_cfg, tmp_path)
    thermal_rows = json.loads((ds_dir / "thermal_observations.json").read_text(encoding="utf-8"))
    splits = json.loads((ds_dir / "lineage_splits.json").read_text(encoding="utf-8"))

    train_lineages = set(splits["train"]) | set(splits["val"])
    test_lineages = set(splits["test"])

    x_train, y_train, feat_names = build_temporal_thermal_features(thermal_rows, train_lineages)
    x_test, y_test, _ = build_temporal_thermal_features(thermal_rows, test_lineages)

    assert x_train.shape[0] > 0
    assert x_train.shape[1] == len(feat_names)
    assert x_test.shape[0] > 0

    reg = TemporalThermalRegressor(
        XGBThermalConfig(lag_steps=2, rolling_window=3, n_estimators=25, max_depth=3, random_seed=42),
        feature_names=feat_names,
    )
    metrics = reg.train(x_train, y_train)
    assert metrics["train_rmse"] is not None

    preds_test = reg.predict(x_test)
    residuals = reg.compute_residuals(x_test, y_test)
    assert preds_test.shape == y_test.shape
    assert residuals.shape == y_test.shape
    assert np.all(np.isfinite(residuals))

    ckpt_path = reg.save(tmp_path / "xgb_ckpt")
    reloaded = TemporalThermalRegressor.load(ckpt_path)
    np.testing.assert_allclose(reloaded.predict(x_test), preds_test, rtol=1e-5, atol=1e-5)
