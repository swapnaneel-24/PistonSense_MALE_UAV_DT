from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from l0_sim.cnn_model import CompactCNNConfig, CompactMechanicalCNN, build_sequence_samples
from l0_sim.waveform_generator import WaveformSynthConfig, synthesize_waveform_block
from l0_sim.xgb_thermal_model import (
    TemporalThermalRegressor,
    XGBThermalConfig,
    build_temporal_thermal_features,
)
from pistonsense.baselines.thermal import ThermalBaselinePoint
from pistonsense.contracts import QualityStatus
from pistonsense.edge import EdgeAdvisoryConfig, EdgeHealthState, evaluate_edge_health_window
from pistonsense.gcs.digest import build_gcs_session_digest, render_gcs_digest_markdown
from pistonsense.integrity.session_integrity import SessionIntegrityReport


@dataclass(frozen=True)
class EdgeFusionResult:
    """Deterministic Edge fusion output combining mechanical 1D-CNN, thermal residual, and window health."""

    session_id: str
    mechanical_predicted_classes: list[int]
    mechanical_max_confidence: float | None
    thermal_predictions_deg_c: list[float]
    thermal_residuals_deg_c: list[float]
    max_abs_thermal_residual_deg_c: float | None
    fused_advisory_level: str
    observational_only: bool
    physical_engine_validated: bool
    control_authority: str
    digest_markdown: str


def run_edge_model_fusion_pipeline(
    *,
    dataset_dir: Path,
    session_id: str = "edge_poc_e8_session",
    cnn_cfg: CompactCNNConfig = CompactCNNConfig(seq_len=4, epochs=25, batch_size=2, random_seed=42),
    xgb_cfg: XGBThermalConfig = XGBThermalConfig(lag_steps=2, rolling_window=3, n_estimators=25, random_seed=42),
    residual_warn_deg_c: float = 20.0,
) -> EdgeFusionResult:
    """
    Train/run compact 1D-CNN on train+val mechanical lineages and temporal thermal regressor
    on train+val thermal lineages, evaluate on test lineages, fuse evidence deterministically,
    and render an observational GCS digest Markdown report.
    """
    thermal_rows = json.loads((dataset_dir / "thermal_observations.json").read_text(encoding="utf-8"))
    mech_rows = json.loads((dataset_dir / "mechanical_windows.json").read_text(encoding="utf-8"))
    splits = json.loads((dataset_dir / "lineage_splits.json").read_text(encoding="utf-8"))

    train_val_lineages = set(splits["train"]) | set(splits["val"])
    test_lineages = set(splits["test"])

    # 1. Mechanical branch (1D-CNN)
    x_mech_tr, y_mech_tr = build_sequence_samples(mech_rows, train_val_lineages, seq_len=cnn_cfg.seq_len)
    x_mech_te, _ = build_sequence_samples(mech_rows, test_lineages, seq_len=cnn_cfg.seq_len)

    cnn = CompactMechanicalCNN(cnn_cfg, in_channels=x_mech_tr.shape[1])
    cnn.train(x_mech_tr, y_mech_tr)

    if x_mech_te.shape[0] > 0:
        mech_probs = cnn.predict_proba(x_mech_te)
        mech_classes = [int(c) for c in np.argmax(mech_probs, axis=1).tolist()]
        mech_max_conf: float | None = round(float(np.max(mech_probs)), 6)
    else:
        mech_classes = []
        mech_max_conf = None

    # Build a deterministic representative waveform window from test mechanical rows if present
    test_mech_rows = [r for r in mech_rows if str(r.get("lineage_id", "")) in test_lineages]
    waveform_samples: tuple[float, ...] = ()
    if test_mech_rows:
        sample_rpm = float(test_mech_rows[0].get("rpm") or 2200.0)
        has_impulsive = any(int(c) >= 2 for c in mech_classes)
        w_block, _ = synthesize_waveform_block(
            WaveformSynthConfig(
                session_id=f"{session_id}_wave",
                random_seed=cnn_cfg.random_seed,
                rpm=sample_rpm,
                sample_rate_hz=1000.0,
                duration_s=0.1,
                impulse_amp=4.5 if has_impulsive else 0.0,
            )
        )
        waveform_samples = w_block.samples

    # 2. Thermal branch (XGBoost / Ridge temporal regression)
    x_th_tr, y_th_tr, feat_names = build_temporal_thermal_features(
        thermal_rows,
        train_val_lineages,
        lag_steps=xgb_cfg.lag_steps,
        rolling_window=xgb_cfg.rolling_window,
    )
    x_th_te, y_th_te, _ = build_temporal_thermal_features(
        thermal_rows,
        test_lineages,
        lag_steps=xgb_cfg.lag_steps,
        rolling_window=xgb_cfg.rolling_window,
    )

    thermal_reg = TemporalThermalRegressor(xgb_cfg, feature_names=feat_names)
    thermal_reg.train(x_th_tr, y_th_tr)

    preds_te = thermal_reg.predict(x_th_te)
    res_te = thermal_reg.compute_residuals(x_th_te, y_th_te)

    thermal_points: list[ThermalBaselinePoint] = []
    for idx in range(len(res_te)):
        pred_v = float(preds_te[idx])
        obs_v = float(y_th_te[idx])
        res_v = float(res_te[idx])
        t_s = float(idx) * 0.25
        thermal_points.append(
            ThermalBaselinePoint(
                time_s=t_s,
                expected_cht_deg_c=round(pred_v, 4),
                observed_cht_deg_c=round(obs_v, 4),
                residual_deg_c=round(res_v, 4),
                prediction_quality=QualityStatus.VALID,
                observed_quality=QualityStatus.VALID,
                residual_quality=QualityStatus.VALID,
                quality=QualityStatus.VALID,
                note="e8_temporal_thermal_model",
            )
        )

    edge_cfg = EdgeAdvisoryConfig(
        thermal_residual_warn_deg_c=residual_warn_deg_c,
        consecutive_thermal_exceedances=2,
    )
    edge_summary = evaluate_edge_health_window(
        session_id=session_id,
        thermal_points=thermal_points,
        waveform_samples=waveform_samples,
        config=edge_cfg,
        operating_context="steady_state",
    )

    # 3. Deterministic evidence fusion
    max_res: float | None = (
        round(float(np.max(np.abs(res_te))), 4) if len(res_te) > 0 and np.all(np.isfinite(res_te)) else None
    )
    mech_alert = any(c >= 2 for c in mech_classes)
    if edge_summary.state == EdgeHealthState.DEGRADED_QUALITY:
        fused_state = EdgeHealthState.DEGRADED_QUALITY.value
    elif edge_summary.state == EdgeHealthState.INSUFFICIENT_DATA and not mech_alert:
        fused_state = EdgeHealthState.INSUFFICIENT_DATA.value
    elif mech_alert or edge_summary.state == EdgeHealthState.ADVISORY_ELEVATED:
        fused_state = EdgeHealthState.ADVISORY_ELEVATED.value
    else:
        fused_state = EdgeHealthState.NOMINAL.value

    report = SessionIntegrityReport(
        session_id=session_id,
        source_id="edge_poc_e8_pipeline",
        provenance_category="SYNTHETIC_NUMERICAL_L0_L1",
        observational_only=True,
        physical_engine_validated=False,
        row_count=max(1, len(thermal_points)),
        actual_host_duration_s=round(max(0.0, (len(thermal_points) - 1) * 0.25), 6),
        effective_cadence_hz=4.0,
        source_time_start_s=0.0,
        source_time_end_s=round(max(0.0, (len(thermal_points) - 1) * 0.25), 6),
        checksum_status={"dataset_manifest": True},
        host_clock_issues=[],
        clock_events=[],
        channel_summaries={},
        intervals=[],
        task_eligibility={
            "replay_testing": False,
            "thermal_baseline_training": False,
            "mechanical_dsp_training": False,
        },
        configuration_id=None,
    )
    digest = build_gcs_session_digest(report=report, edge_summaries=[edge_summary])
    digest_md = render_gcs_digest_markdown(digest)

    return EdgeFusionResult(
        session_id=session_id,
        mechanical_predicted_classes=mech_classes,
        mechanical_max_confidence=mech_max_conf,
        thermal_predictions_deg_c=[round(float(v), 4) for v in preds_te.tolist()],
        thermal_residuals_deg_c=[round(float(v), 4) for v in res_te.tolist()],
        max_abs_thermal_residual_deg_c=max_res,
        fused_advisory_level=fused_state,
        observational_only=True,
        physical_engine_validated=False,
        control_authority="NONE",
        digest_markdown=digest_md,
    )
