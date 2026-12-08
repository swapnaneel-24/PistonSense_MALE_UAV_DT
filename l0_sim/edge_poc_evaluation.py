from __future__ import annotations

from dataclasses import asdict, dataclass
import csv
import json
import math
from pathlib import Path
import sys
import time
import tracemalloc
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import numpy as np

from l0_sim.cnn_model import CompactCNNConfig, CompactMechanicalCNN, build_sequence_samples
from l0_sim.dataset_builder import DatasetBuildConfig, build_initial_edge_dataset
from l0_sim.edge_pipeline import run_edge_model_fusion_pipeline
from l0_sim.generator import L0ScenarioConfig, run_l0_simulation
from l0_sim.l1_disturbances import L1DisturbanceConfig, apply_l1_disturbances_to_rows
from l0_sim.mechanical_dsp import extract_mechanical_features
from l0_sim.transport import LoopbackCanBus, LoopbackMqttBroker, publish_edge_fusion_over_transport
from l0_sim.waveform_generator import WaveformSynthConfig, synthesize_waveform_block
from l0_sim.xgb_thermal_model import (
    TemporalThermalRegressor,
    XGBThermalConfig,
    build_temporal_thermal_features,
)


def _count_cnn_params(cnn: CompactMechanicalCNN) -> int:
    total = 0
    for arr in (cnn.w1, cnn.b1, cnn.w2, cnn.b2, cnn.w_fc, cnn.b_fc):
        total += int(arr.size)
    return total


def _classification_metrics(y_true: np.ndarray, y_pred: np.ndarray, num_classes: int) -> tuple[dict[str, Any], np.ndarray]:
    cm = np.zeros((num_classes, num_classes), dtype=int)
    for yt, yp in zip(y_true.tolist(), y_pred.tolist()):
        if 0 <= int(yt) < num_classes and 0 <= int(yp) < num_classes:
            cm[int(yt), int(yp)] += 1

    total = max(1, int(np.sum(cm)))
    accuracy = float(np.trace(cm)) / float(total)

    precisions: list[float] = []
    recalls: list[float] = []
    f1s: list[float] = []

    for c in range(num_classes):
        tp = float(cm[c, c])
        fp = float(np.sum(cm[:, c]) - cm[c, c])
        fn = float(np.sum(cm[c, :]) - cm[c, c])
        prec = tp / (tp + fp) if (tp + fp) > 0.0 else 0.0
        rec = tp / (tp + fn) if (tp + fn) > 0.0 else 0.0
        f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0.0 else 0.0
        precisions.append(prec)
        recalls.append(rec)
        f1s.append(f1)

    metrics = {
        "test_samples": int(len(y_true)),
        "num_classes": int(num_classes),
        "accuracy": round(accuracy, 4),
        "macro_precision": round(float(np.mean(precisions)), 4),
        "macro_recall": round(float(np.mean(recalls)), 4),
        "macro_f1": round(float(np.mean(f1s)), 4),
        "observational_only": True,
        "physical_engine_validated": False,
        "control_authority": "NONE",
    }
    return metrics, cm


def _regression_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, Any]:
    if len(y_true) == 0:
        return {
            "test_samples": 0,
            "mae": None,
            "rmse": None,
            "r2": None,
            "mean_residual": None,
            "max_abs_residual": None,
            "observational_only": True,
            "physical_engine_validated": False,
            "control_authority": "NONE",
        }

    residuals = y_true - y_pred
    mae = float(np.mean(np.abs(residuals)))
    rmse = float(np.sqrt(np.mean(residuals ** 2)))
    mean_res = float(np.mean(residuals))
    max_abs_res = float(np.max(np.abs(residuals)))

    ss_res = float(np.sum(residuals ** 2))
    ss_tot = float(np.sum((y_true - np.mean(y_true)) ** 2))
    r2 = float(1.0 - (ss_res / ss_tot)) if ss_tot > 1e-12 else 0.0

    return {
        "test_samples": int(len(y_true)),
        "mae": round(mae, 4),
        "rmse": round(rmse, 4),
        "r2": round(r2, 4),
        "mean_residual": round(mean_res, 4),
        "max_abs_residual": round(max_abs_res, 4),
        "observational_only": True,
        "physical_engine_validated": False,
        "control_authority": "NONE",
    }


def _run_100_repetition_benchmark(dataset_dir: Path, reps: int = 100) -> dict[str, Any]:
    latencies_ms: list[float] = []
    cpu_times_ms: list[float] = []
    peak_traced_bytes = 0

    for idx in range(reps):
        tracemalloc.start()
        t0_perf = time.perf_counter()
        t0_cpu = time.process_time()

        fusion = run_edge_model_fusion_pipeline(
            dataset_dir=dataset_dir,
            session_id=f"bench_100_r{idx}",
        )
        publish_edge_fusion_over_transport(
            fusion=fusion,
            can_bus=LoopbackCanBus(channel="vcan0"),
            mqtt_broker=LoopbackMqttBroker(),
            timestamp_s=float(idx) * 0.25,
        )

        dt_cpu_ms = (time.process_time() - t0_cpu) * 1000.0
        dt_perf_ms = (time.perf_counter() - t0_perf) * 1000.0
        _, run_peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        latencies_ms.append(dt_perf_ms)
        cpu_times_ms.append(dt_cpu_ms)
        peak_traced_bytes = max(peak_traced_bytes, int(run_peak))

    arr_lat = np.asarray(latencies_ms, dtype=np.float64)
    arr_cpu = np.asarray(cpu_times_ms, dtype=np.float64)

    return {
        "repetitions": int(reps),
        "latency_ms": {
            "mean": round(float(np.mean(arr_lat)), 3),
            "median": round(float(np.median(arr_lat)), 3),
            "p95": round(float(np.percentile(arr_lat, 95)), 3),
            "max": round(float(np.max(arr_lat)), 3),
        },
        "cpu_time_ms": {
            "mean": round(float(np.mean(arr_cpu)), 3),
            "max": round(float(np.max(arr_cpu)), 3),
        },
        "memory": {
            "measurement_scope": "traced_python_allocation_tracemalloc",
            "peak_traced_kib": round(peak_traced_bytes / 1024.0, 2),
        },
        "observational_only": True,
        "physical_engine_validated": False,
        "control_authority": "NONE",
    }


def _build_controlled_scenarios(work_root: Path, base_seed: int = 42) -> list[dict[str, Any]]:
    l0_dir = run_l0_simulation(
        L0ScenarioConfig(
            scenario_id="eval_l0_base",
            scenario_family="edge_eval_controlled",
            lineage_id="eval_lin_00",
            random_seed=base_seed,
            duration_sec=3.0,
            dt_sec=0.25,
        ),
        work_root / "l0_base",
    )
    obs_rows = json.loads((l0_dir / "observations.json").read_text(encoding="utf-8"))

    scenario_specs = [
        ("nominal_reference", L1DisturbanceConfig(mode="none", random_seed=base_seed + 1), 1.0, 0.0, 2200.0),
        ("l1_noise", L1DisturbanceConfig(mode="noise", random_seed=base_seed + 2, rpm_noise_std=25.0, cht_noise_std=2.5, oat_noise_std=1.5, map_noise_std=2.0), 1.0, 0.0, 2200.0),
        ("l1_bias", L1DisturbanceConfig(mode="bias", random_seed=base_seed + 3, cht_bias_c=18.0, oat_bias_c=6.0), 1.0, 0.0, 2200.0),
        ("l1_dropout", L1DisturbanceConfig(mode="dropout", random_seed=base_seed + 4, dropout_cht_steps=(2, 3, 6)), 1.0, 0.0, 2200.0),
        ("l1_jitter", L1DisturbanceConfig(mode="jitter", random_seed=base_seed + 5, time_jitter_std_s=0.06), 1.0, 0.0, 2200.0),
        ("l1_combined", L1DisturbanceConfig(mode="combined", random_seed=base_seed + 6, rpm_noise_std=15.0, cht_noise_std=1.5, cht_bias_c=10.0, dropout_cht_steps=(4,), time_jitter_std_s=0.03), 1.0, 0.0, 2200.0),
        ("mech_high_amp", L1DisturbanceConfig(mode="none", random_seed=base_seed + 7), 3.2, 0.0, 2400.0),
        ("mech_impulsive", L1DisturbanceConfig(mode="none", random_seed=base_seed + 8), 1.0, 6.5, 2400.0),
    ]

    rows_out: list[dict[str, Any]] = []
    for name, l1_cfg, amp_scale, impulse_amp, rpm_val in scenario_specs:
        meas_list, effect_log = apply_l1_disturbances_to_rows(
            obs_rows,
            l1_cfg,
            session_id=f"scen_{name}",
            base_oat_deg_c=15.0,
            base_map_kpa=95.0,
        )
        valid_cht = [float(m.value) for m in meas_list if m.signal_id == "cht_deg_c" and m.value is not None]
        dropped_cnt = sum(1 for e in effect_log if e.get("cht_dropped_missing"))
        max_abs_jitter_s = max((abs(float(e.get("time_jitter_delta_s", 0.0))) for e in effect_log), default=0.0)

        w_block, _ = synthesize_waveform_block(
            WaveformSynthConfig(
                session_id=f"wave_{name}",
                random_seed=base_seed + 50,
                rpm=rpm_val,
                sample_rate_hz=1000.0,
                duration_s=0.2,
                amp_0_5x=0.25 * amp_scale,
                amp_1_0x=1.00 * amp_scale,
                amp_2_0x=0.45 * amp_scale,
                broadband_noise_std=0.05 * amp_scale,
                impulse_amp=impulse_amp,
            )
        )
        feats = extract_mechanical_features(w_block.samples, sample_rate_hz=w_block.sample_rate_hz, rpm=rpm_val)

        # Note: measurement-level disturbances are recorded without forcing physical fault labels
        rows_out.append({
            "scenario": name,
            "l1_mode": l1_cfg.mode,
            "valid_cht_count": len(valid_cht),
            "dropped_cht_count": dropped_cnt,
            "cht_mean_deg_c": round(float(np.mean(valid_cht)), 4) if valid_cht else None,
            "cht_std_deg_c": round(float(np.std(valid_cht)), 4) if len(valid_cht) > 1 else 0.0,
            "max_abs_jitter_s": round(max_abs_jitter_s, 6),
            "wave_rms": feats.rms,
            "wave_crest_factor": feats.crest_factor,
            "wave_kurtosis": feats.kurtosis,
            "wave_order_1x_amp": feats.order_1_0x_amp,
            "measurement_disturbance_not_physical_fault": True,
            "observational_only": True,
            "physical_engine_validated": False,
        })
    return rows_out


def run_edge_poc_evaluation(
    *,
    out_dir: Path = Path("outputs/edge_evaluation"),
    benchmark_reps: int = 100,
    base_seed: int = 42,
) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir = out_dir / "_work"

    ds_cfg = DatasetBuildConfig(
        dataset_id="edge_eval_ds_v0_1",
        base_seed=base_seed,
        num_lineages=5,
        duration_sec=3.0,
        dt_sec=0.25,
        waveform_windows_per_lineage=5,
        waveform_sample_rate_hz=1000.0,
        waveform_duration_s=0.1,
    )
    ds_dir = build_initial_edge_dataset(ds_cfg, work_dir)
    thermal_rows = json.loads((ds_dir / "thermal_observations.json").read_text(encoding="utf-8"))
    mech_rows = json.loads((ds_dir / "mechanical_windows.json").read_text(encoding="utf-8"))
    splits = json.loads((ds_dir / "lineage_splits.json").read_text(encoding="utf-8"))

    train_val = set(splits["train"]) | set(splits["val"])
    test_lins = set(splits["test"])

    # 1. Scenario results CSV
    scenario_rows = _build_controlled_scenarios(work_dir, base_seed=base_seed)
    scenario_csv = out_dir / "scenario_results.csv"
    with scenario_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(scenario_rows[0].keys()))
        writer.writeheader()
        writer.writerows(scenario_rows)

    # 2. Aggregate CNN evaluation
    cnn_cfg = CompactCNNConfig(seq_len=4, num_classes=3, epochs=30, batch_size=2, random_seed=base_seed)
    x_m_tr, y_m_tr = build_sequence_samples(mech_rows, train_val, seq_len=cnn_cfg.seq_len)
    x_m_te, y_m_te = build_sequence_samples(mech_rows, test_lins, seq_len=cnn_cfg.seq_len)

    t0 = time.perf_counter()
    cnn = CompactMechanicalCNN(cnn_cfg, in_channels=x_m_tr.shape[1])
    cnn.train(x_m_tr, y_m_tr)
    y_m_pred = cnn.predict(x_m_te)
    cnn_inf_ms = (time.perf_counter() - t0) * 1000.0

    cnn_metrics, cm = _classification_metrics(y_m_te, y_m_pred, cnn_cfg.num_classes)
    cnn_metrics["trainable_parameters"] = _count_cnn_params(cnn)
    cnn_metrics["hyperparameters"] = asdict(cnn_cfg)
    cnn_metrics["inference_latency_ms"] = round(cnn_inf_ms, 4)
    (out_dir / "cnn_metrics.json").write_text(json.dumps(cnn_metrics, indent=2), encoding="utf-8")

    cm_csv = out_dir / "cnn_confusion_matrix.csv"
    with cm_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["true_class\\pred_class"] + [f"class_{i}" for i in range(cnn_cfg.num_classes)])
        for r_idx in range(cnn_cfg.num_classes):
            writer.writerow([f"class_{r_idx}"] + [int(v) for v in cm[r_idx].tolist()])

    # 3. Aggregate Thermal regression evaluation
    xgb_cfg = XGBThermalConfig(lag_steps=2, rolling_window=3, n_estimators=30, max_depth=3, random_seed=base_seed)
    x_t_tr, y_t_tr, feat_names = build_temporal_thermal_features(
        thermal_rows, train_val, lag_steps=xgb_cfg.lag_steps, rolling_window=xgb_cfg.rolling_window
    )
    x_t_te, y_t_te, _ = build_temporal_thermal_features(
        thermal_rows, test_lins, lag_steps=xgb_cfg.lag_steps, rolling_window=xgb_cfg.rolling_window
    )

    t0 = time.perf_counter()
    th_reg = TemporalThermalRegressor(xgb_cfg, feature_names=feat_names)
    th_reg.train(x_t_tr, y_t_tr)
    y_t_pred = th_reg.predict(x_t_te)
    th_inf_ms = (time.perf_counter() - t0) * 1000.0

    th_metrics = _regression_metrics(y_t_te, y_t_pred)
    th_metrics["hyperparameters"] = asdict(xgb_cfg)
    th_metrics["feature_count"] = len(feat_names)
    th_metrics["inference_latency_ms"] = round(th_inf_ms, 4)
    (out_dir / "thermal_metrics.json").write_text(json.dumps(th_metrics, indent=2), encoding="utf-8")

    # 4. 100-run benchmark
    bench_data = _run_100_repetition_benchmark(ds_dir, reps=benchmark_reps)
    (out_dir / "benchmark_results.json").write_text(json.dumps(bench_data, indent=2), encoding="utf-8")

    # 5. Nominal & elevated digests
    nominal_fusion = run_edge_model_fusion_pipeline(
        dataset_dir=ds_dir,
        session_id="eval_nominal_session",
        residual_warn_deg_c=1000.0,
    )
    elevated_fusion = run_edge_model_fusion_pipeline(
        dataset_dir=ds_dir,
        session_id="eval_elevated_session",
        residual_warn_deg_c=0.01,
    )
    (out_dir / "nominal_digest.md").write_text(nominal_fusion.digest_markdown, encoding="utf-8")
    (out_dir / "elevated_digest.md").write_text(elevated_fusion.digest_markdown, encoding="utf-8")

    # 6. Summary report
    summary_md = "\n".join([
        "# Edge PoC Evaluation Summary (SIH PS ID 26054)",
        "",
        "- **Observational Only:** `True`",
        "- **Physical Engine Validated:** `False`",
        "- **Control Authority:** `NONE`",
        "",
        "## CNN Mechanical Classification Metrics",
        f"- Test Samples: `{cnn_metrics['test_samples']}` | Trainable Parameters: `{cnn_metrics['trainable_parameters']}` | Inference Latency: `{cnn_metrics['inference_latency_ms']} ms`",
        f"- Accuracy: `{cnn_metrics['accuracy']}` | Macro Precision: `{cnn_metrics['macro_precision']}` | Macro Recall: `{cnn_metrics['macro_recall']}` | Macro F1: `{cnn_metrics['macro_f1']}`",
        "",
        "## Thermal Regression Metrics",
        f"- Test Samples: `{th_metrics['test_samples']}` | Inference Latency: `{th_metrics['inference_latency_ms']} ms`",
        f"- MAE: `{th_metrics['mae']}` | RMSE: `{th_metrics['rmse']}` | R2: `{th_metrics['r2']}` | Mean Residual: `{th_metrics['mean_residual']}` | Max |Residual|: `{th_metrics['max_abs_residual']}`",
        "",
        "## Benchmark Results (Traced Python Memory)",
        f"- Repetitions: `{bench_data['repetitions']}` | Latency Mean/Median/P95/Max (ms): `{bench_data['latency_ms']['mean']}` / `{bench_data['latency_ms']['median']}` / `{bench_data['latency_ms']['p95']}` / `{bench_data['latency_ms']['max']}`",
        f"- Mean CPU Time (ms): `{bench_data['cpu_time_ms']['mean']}` | Peak Traced Python Memory (KiB): `{bench_data['memory']['peak_traced_kib']}`",
        "",
        "## Advisory Shift Check",
        f"- Nominal Session State: `{nominal_fusion.fused_advisory_level}` | Elevated Check State: `{elevated_fusion.fused_advisory_level}`",
    ]) + "\n"
    (out_dir / "evaluation_summary.md").write_text(summary_md, encoding="utf-8")
    return out_dir


if __name__ == "__main__":
    result_dir = run_edge_poc_evaluation(benchmark_reps=100)
    print(f"Evaluation artifacts written to: {result_dir}")
