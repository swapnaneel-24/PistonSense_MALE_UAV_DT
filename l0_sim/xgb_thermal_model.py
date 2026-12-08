from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

try:
    import xgboost as xgb  # type: ignore
except ImportError:  # pragma: no cover
    xgb = None  # type: ignore


@dataclass(frozen=True)
class XGBThermalConfig:
    """Temporal regression config for thermal baseline/prediction (lags, rolling stats, deltas)."""

    lag_steps: int = 2
    rolling_window: int = 3
    n_estimators: int = 40
    max_depth: int = 3
    learning_rate: float = 0.08
    ridge_alpha: float = 1.0
    random_seed: int = 42


def _safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or isinstance(val, bool):
        return default
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def build_temporal_thermal_features(
    thermal_rows: list[dict[str, Any]],
    allowed_lineages: set[str],
    *,
    lag_steps: int = 2,
    rolling_window: int = 3,
) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """
    Build causal temporal feature matrix X and target vector y (next/current valid CHT)
    from thermal_observations.json for specified lineages, without leaking future steps.
    """
    feature_names = [
        "rpm",
        "oat_deg_c",
        "manifold_pressure_kpa",
        "rpm_diff_1",
        "cht_rolling_mean",
        "cht_rolling_std",
        "cht_diff_1",
    ] + [f"cht_lag_{k}" for k in range(1, lag_steps + 1)]

    by_lineage: dict[str, list[dict[str, Any]]] = {}
    for r in thermal_rows:
        lid = str(r.get("lineage_id", ""))
        if lid in allowed_lineages:
            by_lineage.setdefault(lid, []).append(r)

    x_rows: list[list[float]] = []
    y_vals: list[float] = []

    for lid in sorted(by_lineage.keys()):
        rows = sorted(by_lineage[lid], key=lambda item: _safe_float(item.get("t_sec"), 0.0))
        valid_cht_hist: list[float] = []
        prev_rpm: float | None = None

        for r in rows:
            rpm = _safe_float(r.get("rpm"), 2200.0)
            oat = _safe_float(r.get("oat_deg_c"), 15.0)
            map_kpa = _safe_float(r.get("manifold_pressure_kpa"), 95.0)
            rpm_diff = (rpm - prev_rpm) if prev_rpm is not None else 0.0
            prev_rpm = rpm

            # Only use strictly prior valid CHT observations so target/missing values never leak
            roll_slice = valid_cht_hist[-rolling_window:] if valid_cht_hist else []
            roll_mean = float(np.mean(roll_slice)) if roll_slice else 160.0
            roll_std = float(np.std(roll_slice)) if len(roll_slice) > 1 else 0.0

            if len(valid_cht_hist) >= 2:
                cht_diff = valid_cht_hist[-1] - valid_cht_hist[-2]
            else:
                cht_diff = 0.0

            lags: list[float] = []
            for k in range(1, lag_steps + 1):
                if len(valid_cht_hist) >= k:
                    lags.append(valid_cht_hist[-k])
                else:
                    lags.append(roll_mean)

            cht_val_raw = r.get("cht_deg_c")
            cht_qual = str(r.get("cht_quality", "VALID"))
            has_valid_cht = (
                cht_qual == "VALID"
                and cht_val_raw is not None
                and not isinstance(cht_val_raw, bool)
                and math.isfinite(float(cht_val_raw))
            )

            if has_valid_cht:
                y_target = float(cht_val_raw)
                feat_vec = [rpm, oat, map_kpa, rpm_diff, roll_mean, roll_std, cht_diff] + lags
                x_rows.append(feat_vec)
                y_vals.append(y_target)
                valid_cht_hist.append(y_target)

    if not x_rows:
        return (
            np.zeros((0, len(feature_names)), dtype=np.float64),
            np.zeros((0,), dtype=np.float64),
            feature_names,
        )

    return np.asarray(x_rows, dtype=np.float64), np.asarray(y_vals, dtype=np.float64), feature_names


class TemporalThermalRegressor:
    """XGBoost temporal regressor with deterministic Ridge fallback and persistence."""

    def __init__(self, cfg: XGBThermalConfig, feature_names: list[str] | None = None) -> None:
        self.cfg = cfg
        self.feature_names = list(feature_names) if feature_names is not None else []
        self._xgb_model: Any = None
        self._ridge_w: np.ndarray | None = None
        self._ridge_b: float = 0.0
        self._x_mean: np.ndarray | None = None
        self._x_std: np.ndarray | None = None

    def _fit_scaler(self, x: np.ndarray) -> np.ndarray:
        self._x_mean = np.mean(x, axis=0)
        std = np.std(x, axis=0)
        self._x_std = np.where(std > 1e-8, std, 1.0)
        return (x - self._x_mean) / self._x_std

    def _apply_scaler(self, x: np.ndarray) -> np.ndarray:
        if self._x_mean is None or self._x_std is None:
            return x
        return (x - self._x_mean) / self._x_std

    def train(self, x_train: np.ndarray, y_train: np.ndarray) -> dict[str, Any]:
        if x_train.shape[0] == 0:
            return {"samples": 0, "backend": "none", "rmse": None}

        x_scaled = self._fit_scaler(x_train)
        backend = "ridge_fallback"

        if xgb is not None and x_train.shape[0] >= 4:
            model = xgb.XGBRegressor(
                n_estimators=self.cfg.n_estimators,
                max_depth=self.cfg.max_depth,
                learning_rate=self.cfg.learning_rate,
                subsample=1.0,
                colsample_bytree=1.0,
                random_state=self.cfg.random_seed,
                objective="reg:squarederror",
                verbosity=0,
            )
            model.fit(x_scaled, y_train)
            self._xgb_model = model
            backend = "xgboost"
        else:
            # Closed-form L2-regularized linear regression fallback
            n_feat = x_scaled.shape[1]
            eye = np.eye(n_feat, dtype=np.float64)
            eye[0, 0] = 0.0
            x_aug = np.column_stack([x_scaled, np.ones((x_scaled.shape[0], 1), dtype=np.float64)])
            reg_mat = np.eye(n_feat + 1, dtype=np.float64) * self.cfg.ridge_alpha
            reg_mat[-1, -1] = 0.0
            theta = np.linalg.solve(x_aug.T @ x_aug + reg_mat, x_aug.T @ y_train)
            self._ridge_w = theta[:-1]
            self._ridge_b = float(theta[-1])

        preds = self.predict(x_train)
        rmse = float(np.sqrt(np.mean((preds - y_train) ** 2)))
        return {
            "samples": int(x_train.shape[0]),
            "backend": backend,
            "train_rmse": round(rmse, 6),
            "observational_only": True,
            "physical_engine_validated": False,
        }

    def predict(self, x_raw: np.ndarray) -> np.ndarray:
        if x_raw.shape[0] == 0:
            return np.zeros((0,), dtype=np.float64)
        x_scaled = self._apply_scaler(x_raw)
        if self._xgb_model is not None:
            return np.asarray(self._xgb_model.predict(x_scaled), dtype=np.float64)
        if self._ridge_w is None:
            raise RuntimeError("TemporalThermalRegressor must be trained before calling predict()")
        return np.asarray(x_scaled @ self._ridge_w + self._ridge_b, dtype=np.float64)

    def compute_residuals(self, x_raw: np.ndarray, actual_y: np.ndarray) -> np.ndarray:
        """Return actual - predicted thermal residual array."""
        preds = self.predict(x_raw)
        return np.asarray(actual_y, dtype=np.float64) - preds

    def save(self, out_dir: Path) -> Path:
        out_dir.mkdir(parents=True, exist_ok=True)
        model_path = out_dir / "xgb_thermal_model.json"
        xgb_json: str | None = None
        if self._xgb_model is not None:
            tmp_xgb = out_dir / "_xgb_tmp.json"
            self._xgb_model.save_model(str(tmp_xgb))
            xgb_json = tmp_xgb.read_text(encoding="utf-8")
            tmp_xgb.unlink(missing_ok=True)

        payload = {
            "model_type": "temporal_thermal_regressor",
            "config": {
                "lag_steps": self.cfg.lag_steps,
                "rolling_window": self.cfg.rolling_window,
                "n_estimators": self.cfg.n_estimators,
                "max_depth": self.cfg.max_depth,
                "learning_rate": self.cfg.learning_rate,
                "ridge_alpha": self.cfg.ridge_alpha,
                "random_seed": self.cfg.random_seed,
            },
            "feature_names": self.feature_names,
            "x_mean": self._x_mean.tolist() if self._x_mean is not None else None,
            "x_std": self._x_std.tolist() if self._x_std is not None else None,
            "ridge_w": self._ridge_w.tolist() if self._ridge_w is not None else None,
            "ridge_b": self._ridge_b,
            "xgb_booster_json": xgb_json,
            "governance_flags": {
                "observational_only": True,
                "physical_engine_validated": False,
                "control_authority": "NONE",
            },
        }
        model_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return model_path

    @classmethod
    def load(cls, model_path: Path) -> TemporalThermalRegressor:
        data = json.loads(model_path.read_text(encoding="utf-8"))
        cfg = XGBThermalConfig(**data["config"])
        inst = cls(cfg, feature_names=data.get("feature_names"))
        if data.get("x_mean") is not None:
            inst._x_mean = np.asarray(data["x_mean"], dtype=np.float64)
        if data.get("x_std") is not None:
            inst._x_std = np.asarray(data["x_std"], dtype=np.float64)
        if data.get("ridge_w") is not None:
            inst._ridge_w = np.asarray(data["ridge_w"], dtype=np.float64)
        inst._ridge_b = float(data.get("ridge_b", 0.0))

        xgb_json = data.get("xgb_booster_json")
        if xgb_json and xgb is not None:
            tmp_xgb = model_path.parent / "_xgb_reload_tmp.json"
            tmp_xgb.write_text(xgb_json, encoding="utf-8")
            booster = xgb.XGBRegressor()
            booster.load_model(str(tmp_xgb))
            tmp_xgb.unlink(missing_ok=True)
            inst._xgb_model = booster
        return inst
