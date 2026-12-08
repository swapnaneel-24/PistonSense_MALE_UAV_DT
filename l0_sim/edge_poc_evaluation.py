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

from l0_sim.cnn_model import (
    CompactCNNConfig,
    CompactMechanicalCNN,
    FEATURE_KEYS,
    _label_mechanical_window,
    build_sequence_samples,
)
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


CLASS_LABELS: dict[int, str] = {
    0: "nominal_order",
    1: "elevated_1x_order",
    2: "impulsive_high_kurtosis",
}


def _count_cnn_params(cnn: CompactMechanicalCNN) -> int:
    return int(sum(arr.size for arr in (cnn.w1, cnn.b1, cnn.w2, cnn.b2, cnn.w_fc, cnn.b_fc)))


def _partition_70_15_15(lineage_ids: list[str]) -> dict[str, list[str]]:
    ordered = sorted(set(lineage_ids))
    n = len(ordered)
    if n < 3:
        raise ValueError("Need at least 3 lineages for train/val/test split")
    n_train = max(1, int(round(n * 0.70)))
    n_val = max(1, int(round(n * 0.15)))
    if n_train + n_val >= n:
        n_val = 1
        n_train = max(1, n - 2)
    train_ids = ordered[:n_train]
    val_ids = ordered[n_train : n_train + n_val]
    test_ids = ordered[n_train + n_val :]
    if not test_ids:
        test_ids = [train_ids.pop()]
    return {"train": train_ids, "val": val_ids, "test": test_ids}


def _build_scaled_evaluation_dataset(
    work_dir: Path,
    *,
    base_seed: int = 42,
    lineages_per_class: int = 8,  # 24 lineages total
    steps_per_lineage: int = 420,  # ~10,080 thermal rows before feature exclusion
    windows_per_lineage: int = 128,  # 24 * 128 = 3,072 mechanical windows
) -> tuple[Path, dict[str, list[str]]]:
    """
    Build a ~3,000-window mechanical dataset and ~10,000-observation thermal dataset
    with independent lineages per class and a ~70/15/15 lineage-level split.
    """
    ds_dir = work_dir / "scaled_eval_ds"
    l0_root = ds_dir / "l0_runs"
    l0_root.mkdir(parents=True, exist_ok=True)

    dt_sec = 0.25
    duration_sec = round((steps_per_lineage - 1) * dt_sec, 6)

    thermal_rows: list[dict[str, Any]] = []
    mech_rows: list[dict[str, Any]] = []
    truth_rows: list[dict[str, Any]] = []
    lineage_ids: list[str] = []

    l1_modes = ("none", "noise", "bias", "dropout", "jitter", "combined")

    for cls_idx in (0, 1, 2):
        for k in range(lineages_per_class):
            lid = f"lin_c{cls_idx}_{k:02d}"
            lineage_ids.append(lid)
            seed = base_seed + cls_idx * 1000 + k * 17

            l0_cfg = L0ScenarioConfig(
                scenario_id=f"eval_{lid}",
                scenario_family="edge_eval_scaled",
                lineage_id=lid,
                random_seed=seed,
                duration_sec=duration_sec,
                dt_sec=dt_sec,
            )
            run_dir = run_l0_simulation(l0_cfg, l0_root)
            obs_rows = json.loads((run_dir / "observations.json").read_text(encoding="utf-8"))
            t_rows = json.loads((run_dir / "reference_truth.json").read_text(encoding="utf-8"))

            for o_r, tr_r in zip(obs_rows, t_rows):
                truth_rows.append({
                    "lineage_id": lid,
                    "step": o_r["step"],
                    "t_sec": o_r["t_sec"],
                    "latent_degradation_state": tr_r["latent_degradation_state"],
                    "rul_sim_cycles": tr_r["rul_sim_cycles"],
                    "synthetic_reference_only": True,
                })

            mode = l1_modes[(cls_idx + k) % len(l1_modes)]
            # Vary operating envelope across lineages within supported domain
            base_oat = 5.0 + ((cls_idx * 7 + k * 3) % 25)
            base_map = 82.0 + ((cls_idx * 5 + k * 4) % 22)
            l1_cfg = L1DisturbanceConfig(
                mode=mode,
                random_seed=seed + 3,
                rpm_noise_std=12.0,
                cht_noise_std=1.2,
                oat_noise_std=0.8,
                map_noise_std=1.0,
                cht_bias_c=6.0,
                oat_bias_c=3.0,
                map_bias_kpa=2.0,
                dropout_cht_steps=(5, 17) if len(obs_rows) > 17 else (),
                time_jitter_std_s=0.02,
            )
            meas_list, _ = apply_l1_disturbances_to_rows(
                obs_rows,
                l1_cfg,
                session_id=f"sess_{lid}",
                base_oat_deg_c=base_oat,
                base_map_kpa=base_map,
            )

            by_t: dict[float, dict[str, Any]] = {}
            for m in meas_list:
                tk = float(m.timestamps.source_time_s or 0.0)
                rec = by_t.setdefault(tk, {"lineage_id": lid, "l1_mode": mode, "t_sec": tk})
                if m.signal_id == "cht_deg_c":
                    rec["cht_quality"] = m.quality.value
                    rec["cht_deg_c"] = m.value if m.quality.value == "VALID" else None
                else:
                    rec[m.signal_id] = m.value
            for tk in sorted(by_t.keys()):
                thermal_rows.append(by_t[tk])

            # Mechanical windows for target class cls_idx
            for w_idx in range(windows_per_lineage):
                src_obs = obs_rows[w_idx % len(obs_rows)]
                rpm_val = float(src_obs["rpm"]) + (k - 3.5) * 35.0
                rpm_val = max(1200.0, min(3200.0, rpm_val))

                if cls_idx == 0:
                    amp_05, amp_10, amp_20, imp_amp = 0.25, 0.15, 0.20, 0.0
                elif cls_idx == 1:
                    amp_05, amp_10, amp_20, imp_amp = 0.15, 1.40, 0.30, 0.0
                else:
                    amp_05, amp_10, amp_20, imp_amp = 0.15, 0.20, 0.15, 6.5

                w_block, _ = synthesize_waveform_block(
                    WaveformSynthConfig(
                        session_id=f"{lid}_w{w_idx}",
                        random_seed=seed + w_idx + 11,
                        rpm=rpm_val,
                        sample_rate_hz=1000.0,
                        duration_s=0.1,
                        start_time_s=float(src_obs["t_sec"]),
                        amp_0_5x=amp_05,
                        amp_1_0x=amp_10,
                        amp_2_0x=amp_20,
                        broadband_noise_std=0.04,
                        impulse_amp=imp_amp,
                    )
                )
                feats = extract_mechanical_features(
                    w_block.samples,
                    sample_rate_hz=w_block.sample_rate_hz,
                    rpm=rpm_val,
                )
                mech_rows.append({
                    "lineage_id": lid,
                    "window_index": w_idx,
                    "start_time_s": w_block.start_source_time_s,
                    "rpm": rpm_val,
                    "rms": feats.rms,
                    "crest_factor": feats.crest_factor,
                    "kurtosis": feats.kurtosis,
                    "dominant_freq_hz": feats.dominant_freq_hz,
                    "order_0_5x_amp": feats.order_0_5x_amp,
                    "order_1_0x_amp": feats.order_1_0x_amp,
                    "order_2_0x_amp": feats.order_2_0x_amp,
                })

    splits = {"train": [], "val": [], "test": []}
    for cls_idx in (0, 1, 2):
        cls_lids = [lid for lid in lineage_ids if lid.startswith(f"lin_c{cls_idx}_")]
        cls_split = _partition_70_15_15(cls_lids)
        splits["train"].extend(cls_split["train"])
        splits["val"].extend(cls_split["val"])
        splits["test"].extend(cls_split["test"])
    splits = {k: sorted(v) for k, v in splits.items()}
    (ds_dir / "thermal_observations.json").write_text(json.dumps(thermal_rows), encoding="utf-8")
    (ds_dir / "mechanical_windows.json").write_text(json.dumps(mech_rows), encoding="utf-8")
    (ds_dir / "reference_truth.json").write_text(json.dumps(truth_rows), encoding="utf-8")
    (ds_dir / "lineage_splits.json").write_text(json.dumps(splits, indent=2), encoding="utf-8")
    return ds_dir, splits


def _class_counts(mech_rows: list[dict[str, Any]], lineage_set: set[str], num_classes: int = 3) -> dict[str, int]:
    counts = {CLASS_LABELS[i]: 0 for i in range(num_classes)}
    for r in mech_rows:
        if str(r.get("lineage_id", "")) in lineage_set:
            lbl = _label_mechanical_window(r)
            counts[CLASS_LABELS[lbl]] = counts.get(CLASS_LABELS[lbl], 0) + 1
    return counts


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
    per_class: dict[str, dict[str, Any]] = {}

    for c in range(num_classes):
        tp = float(cm[c, c])
        fp = float(np.sum(cm[:, c]) - cm[c, c])
        fn = float(np.sum(cm[c, :]) - cm[c, c])
        support = int(np.sum(cm[c, :]))
        prec = tp / (tp + fp) if (tp + fp) > 0.0 else 0.0
        rec = tp / (tp + fn) if (tp + fn) > 0.0 else 0.0
        f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0.0 else 0.0
        precisions.append(prec)
        recalls.append(rec)
        f1s.append(f1)
        per_class[CLASS_LABELS[c]] = {
            "precision": round(prec, 4),
            "recall": round(rec, 4),
            "f1": round(f1, 4),
            "support": support,
        }

    return (
        {
            "accuracy": round(accuracy, 4),
            "macro_precision": round(float(np.mean(precisions)), 4),
            "macro_recall": round(float(np.mean(recalls)), 4),
            "macro_f1": round(float(np.mean(f1s)), 4),
            "per_class": per_class,
        },
        cm,
    )


def _regression_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, Any]:
    if len(y_true) == 0:
        return {
            "mae": None,
            "rmse": None,
            "r2": None,
            "mean_residual": None,
            "max_abs_residual": None,
        }
    residuals = y_true - y_pred
    ss_res = float(np.sum(residuals ** 2))
    ss_tot = float(np.sum((y_true - np.mean(y_true)) ** 2))
    r2 = float(1.0 - (ss_res / ss_tot)) if ss_tot > 1e-12 else 0.0
    return {
        "mae": round(float(np.mean(np.abs(residuals))), 4),
        "rmse": round(float(np.sqrt(np.mean(residuals ** 2))), 4),
        "r2": round(r2, 4),
        "mean_residual": round(float(np.mean(residuals)), 4),
        "max_abs_residual": round(float(np.max(np.abs(residuals))), 4),
    }


def _build_persistence_and_constant_baselines(
    thermal_rows: list[dict[str, Any]],
    train_lineages: set[str],
    test_lineages: set[str],
    lag_steps: int,
    rolling_window: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (y_test_aligned, persistence_pred, constant_mean_pred) on identical test observations."""
    x_tr, y_tr, _ = build_temporal_thermal_features(
        thermal_rows, train_lineages, lag_steps=lag_steps, rolling_window=rolling_window
    )
    x_te, y_te, feat_names = build_temporal_thermal_features(
        thermal_rows, test_lineages, lag_steps=lag_steps, rolling_window=rolling_window
    )
    lag1_idx = feat_names.index("cht_lag_1") if "cht_lag_1" in feat_names else 0
    persist_pred = x_te[:, lag1_idx].copy() if len(x_te) > 0 else np.zeros((0,), dtype=np.float64)
    const_val = float(np.mean(y_tr)) if len(y_tr) > 0 else 0.0
    const_pred = np.full(shape=y_te.shape, fill_value=const_val, dtype=np.float64)
    return y_te, persist_pred, const_pred


def _latency_stats(samples_ms: list[float]) -> dict[str, float]:
    arr = np.asarray(samples_ms, dtype=np.float64)
    return {
        "mean": round(float(np.mean(arr)), 4),
        "median": round(float(np.median(arr)), 4),
        "p95": round(float(np.percentile(arr, 95)), 4),
        "max": round(float(np.max(arr)), 4),
    }


def _run_separated_benchmarks(
    *,
    cnn: CompactMechanicalCNN,
    x_single_window: np.ndarray,
    th_reg: TemporalThermalRegressor,
    x_single_thermal: np.ndarray,
    dataset_dir: Path,
    reps: int = 100,
    warmup_reps: int = 10,
) -> dict[str, Any]:
    # 1. Initialization & warm-up (uninstrumented)
    t_init_start = time.perf_counter()
    _ = CompactMechanicalCNN(cnn.cfg, in_channels=cnn.in_channels)
    init_ms = (time.perf_counter() - t_init_start) * 1000.0

    for _ in range(warmup_reps):
        if len(x_single_window) > 0:
            _ = cnn.predict(x_single_window[:1])
        if len(x_single_thermal) > 0:
            _ = th_reg.predict(x_single_thermal[:1])

    # 2. Warmed-up latency measurements (separate from tracemalloc overhead)
    dsp_ms: list[float] = []
    cnn_single_ms: list[float] = []
    th_single_ms: list[float] = []
    pipeline_ms: list[float] = []
    cpu_pipeline_ms: list[float] = []

    sample_block, _ = synthesize_waveform_block(
        WaveformSynthConfig(session_id="bench_wave", random_seed=42, rpm=2400.0, sample_rate_hz=1000.0, duration_s=0.1)
    )

    for idx in range(reps):
        t0 = time.perf_counter()
        _ = extract_mechanical_features(sample_block.samples, sample_rate_hz=sample_block.sample_rate_hz, rpm=2400.0)
        dsp_ms.append((time.perf_counter() - t0) * 1000.0)

        t0 = time.perf_counter()
        if len(x_single_window) > 0:
            _ = cnn.predict(x_single_window[:1])
        cnn_single_ms.append((time.perf_counter() - t0) * 1000.0)

        t0 = time.perf_counter()
        if len(x_single_thermal) > 0:
            _ = th_reg.predict(x_single_thermal[:1])
        th_single_ms.append((time.perf_counter() - t0) * 1000.0)

        t0_p = time.perf_counter()
        t0_c = time.process_time()
        fusion = run_edge_model_fusion_pipeline(
            dataset_dir=dataset_dir,
            session_id=f"bench_r{idx}",
            cnn_cfg=CompactCNNConfig(seq_len=4, num_classes=3, epochs=5, batch_size=8, random_seed=42),
            xgb_cfg=XGBThermalConfig(lag_steps=2, rolling_window=3, n_estimators=10, max_depth=3, random_seed=42),
        )
        publish_edge_fusion_over_transport(
            fusion=fusion,
            can_bus=LoopbackCanBus(channel="vcan0"),
            mqtt_broker=LoopbackMqttBroker(),
            timestamp_s=float(idx) * 0.25,
        )
        cpu_pipeline_ms.append((time.process_time() - t0_c) * 1000.0)
        pipeline_ms.append((time.perf_counter() - t0_p) * 1000.0)

    # 3. Separate traced Python memory measurement via tracemalloc
    tracemalloc.start()
    f_mem = run_edge_model_fusion_pipeline(
        dataset_dir=dataset_dir,
        session_id="mem_probe",
        cnn_cfg=CompactCNNConfig(seq_len=4, num_classes=3, epochs=5, batch_size=8, random_seed=42),
        xgb_cfg=XGBThermalConfig(lag_steps=2, rolling_window=3, n_estimators=10, max_depth=3, random_seed=42),
    )
    publish_edge_fusion_over_transport(fusion=f_mem, can_bus=LoopbackCanBus(), mqtt_broker=LoopbackMqttBroker())
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    return {
        "repetitions": int(reps),
        "warmup_repetitions": int(warmup_reps),
        "model_init_ms": round(init_ms, 4),
        "dsp_single_window_latency_ms": _latency_stats(dsp_ms),
        "cnn_warmed_single_window_latency_ms": _latency_stats(cnn_single_ms),
        "thermal_warmed_single_row_latency_ms": _latency_stats(th_single_ms),
        "complete_edge_pipeline_latency_ms": _latency_stats(pipeline_ms),
        "complete_edge_pipeline_cpu_time_ms": {
            "mean": round(float(np.mean(cpu_pipeline_ms)), 4),
            "max": round(float(np.max(cpu_pipeline_ms)), 4),
        },
        "memory": {
            "measurement_scope": "traced_python_allocation_tracemalloc",
            "note": "Measures traced Python heap allocations only, not total OS process RSS.",
            "peak_traced_kib": round(peak_bytes / 1024.0, 2),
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
    lineages_per_class: int = 8,
    steps_per_lineage: int = 420,
    windows_per_lineage: int = 128,
) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir = out_dir / "_work"

    ds_dir, splits = _build_scaled_evaluation_dataset(
        work_dir,
        base_seed=base_seed,
        lineages_per_class=lineages_per_class,
        steps_per_lineage=steps_per_lineage,
        windows_per_lineage=windows_per_lineage,
    )
    thermal_rows = json.loads((ds_dir / "thermal_observations.json").read_text(encoding="utf-8"))
    mech_rows = json.loads((ds_dir / "mechanical_windows.json").read_text(encoding="utf-8"))

    train_set = set(splits["train"])
    val_set = set(splits["val"])
    test_set = set(splits["test"])
    train_val_set = train_set | val_set

    # 1. Scenario CSV
    scenario_rows = _build_controlled_scenarios(work_dir, base_seed=base_seed)
    with (out_dir / "scenario_results.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(scenario_rows[0].keys()))
        writer.writeheader()
        writer.writerows(scenario_rows)

    # 2. CNN evaluation + majority baseline
    cnn_cfg = CompactCNNConfig(seq_len=4, num_classes=3, epochs=25, batch_size=16, random_seed=base_seed)
    x_m_tr, y_m_tr = build_sequence_samples(mech_rows, train_set, seq_len=cnn_cfg.seq_len)
    x_m_va, y_m_va = build_sequence_samples(mech_rows, val_set, seq_len=cnn_cfg.seq_len)
    x_m_te, y_m_te = build_sequence_samples(mech_rows, test_set, seq_len=cnn_cfg.seq_len)
    x_m_tv, y_m_tv = build_sequence_samples(mech_rows, train_val_set, seq_len=cnn_cfg.seq_len)

    cnn = CompactMechanicalCNN(cnn_cfg, in_channels=x_m_tv.shape[1])
    cnn.train(x_m_tv, y_m_tv)
    y_m_pred = cnn.predict(x_m_te)

    maj_class = int(np.bincount(y_m_tr).argmax()) if len(y_m_tr) > 0 else 0
    y_m_maj = np.full(shape=y_m_te.shape, fill_value=maj_class, dtype=np.int64)
    maj_metrics, _ = _classification_metrics(y_m_te, y_m_maj, cnn_cfg.num_classes)

    cls_metrics, cm = _classification_metrics(y_m_te, y_m_pred, cnn_cfg.num_classes)
    cnn_metrics = {
        "total_dataset_windows": int(len(mech_rows)),
        "independent_lineages": int(len(train_set) + len(val_set) + len(test_set)),
        "split_counts": {
            "train_lineages": len(train_set),
            "val_lineages": len(val_set),
            "test_lineages": len(test_set),
            "train_windows": int(len(y_m_tr)),
            "val_windows": int(len(y_m_va)),
            "test_windows": int(len(y_m_te)),
        },
        "class_labels": CLASS_LABELS,
        "class_distribution_per_partition": {
            "train": _class_counts(mech_rows, train_set, cnn_cfg.num_classes),
            "val": _class_counts(mech_rows, val_set, cnn_cfg.num_classes),
            "test": _class_counts(mech_rows, test_set, cnn_cfg.num_classes),
        },
        "trainable_parameters": _count_cnn_params(cnn),
        "hyperparameters": asdict(cnn_cfg),
        "majority_baseline_test": {
            "majority_class_index": maj_class,
            "majority_class_label": CLASS_LABELS.get(maj_class, str(maj_class)),
            "accuracy": maj_metrics["accuracy"],
            "macro_f1": maj_metrics["macro_f1"],
        },
        **cls_metrics,
        "observational_only": True,
        "physical_engine_validated": False,
        "control_authority": "NONE",
    }
    (out_dir / "cnn_metrics.json").write_text(json.dumps(cnn_metrics, indent=2), encoding="utf-8")

    with (out_dir / "cnn_confusion_matrix.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["true_class\\pred_class"] + [CLASS_LABELS[i] for i in range(cnn_cfg.num_classes)])
        for r_idx in range(cnn_cfg.num_classes):
            writer.writerow([CLASS_LABELS[r_idx]] + [int(v) for v in cm[r_idx].tolist()])

    # 3. Thermal regression + baselines
    xgb_cfg = XGBThermalConfig(lag_steps=2, rolling_window=3, n_estimators=30, max_depth=3, random_seed=base_seed)
    x_t_tr, y_t_tr, feat_names = build_temporal_thermal_features(
        thermal_rows, train_set, lag_steps=xgb_cfg.lag_steps, rolling_window=xgb_cfg.rolling_window
    )
    x_t_va, y_t_va, _ = build_temporal_thermal_features(
        thermal_rows, val_set, lag_steps=xgb_cfg.lag_steps, rolling_window=xgb_cfg.rolling_window
    )
    x_t_te, y_t_te, _ = build_temporal_thermal_features(
        thermal_rows, test_set, lag_steps=xgb_cfg.lag_steps, rolling_window=xgb_cfg.rolling_window
    )
    x_t_tv, y_t_tv, _ = build_temporal_thermal_features(
        thermal_rows, train_val_set, lag_steps=xgb_cfg.lag_steps, rolling_window=xgb_cfg.rolling_window
    )

    th_reg = TemporalThermalRegressor(xgb_cfg, feature_names=feat_names)
    train_info = th_reg.train(x_t_tv, y_t_tv)
    y_t_pred = th_reg.predict(x_t_te)

    y_base_te, y_persist, y_const = _build_persistence_and_constant_baselines(
        thermal_rows, train_val_set, test_set, xgb_cfg.lag_steps, xgb_cfg.rolling_window
    )
    reg_metrics = _regression_metrics(y_t_te, y_t_pred)
    thermal_metrics = {
        "total_observations_before_filtering": int(len(thermal_rows)),
        "valid_observations_after_feature_prep": {
            "train": int(len(y_t_tr)),
            "val": int(len(y_t_va)),
            "test": int(len(y_t_te)),
            "total_valid": int(len(y_t_tr) + len(y_t_va) + len(y_t_te)),
        },
        "independent_trajectories": int(len(train_set) + len(val_set) + len(test_set)),
        "model_backend_used": train_info.get("backend", "unknown"),
        "hyperparameters": asdict(xgb_cfg),
        "feature_names": feat_names,
        **reg_metrics,
        "baselines_on_identical_test_set": {
            "previous_temperature_persistence": _regression_metrics(y_base_te, y_persist),
            "training_mean_constant_predictor": _regression_metrics(y_base_te, y_const),
        },
        "observational_only": True,
        "physical_engine_validated": False,
        "control_authority": "NONE",
    }
    (out_dir / "thermal_metrics.json").write_text(json.dumps(thermal_metrics, indent=2), encoding="utf-8")

    # 4. Separated 100-run benchmark
    bench_data = _run_separated_benchmarks(
        cnn=cnn,
        x_single_window=x_m_te,
        th_reg=th_reg,
        x_single_thermal=x_t_te,
        dataset_dir=ds_dir,
        reps=benchmark_reps,
        warmup_reps=10,
    )
    (out_dir / "benchmark_results.json").write_text(json.dumps(bench_data, indent=2), encoding="utf-8")

    # 5. Nominal & elevated digests (unchanged thresholds)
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

    # 6. Evaluation summary
    summary_md = "\n".join([
        "# Edge PoC Evaluation Summary (SIH PS ID 26054)",
        "",
        f"- **Random Seed:** `{base_seed}`",
        "- **Observational Only:** `True`",
        "- **Physical Engine Validated:** `False`",
        "- **Control Authority:** `NONE`",
        "",
        "## CNN Mechanical Classification",
        f"- Total Windows: `{cnn_metrics['total_dataset_windows']}` across `{cnn_metrics['independent_lineages']}` lineages | Split (train/val/test windows): `{cnn_metrics['split_counts']['train_windows']}` / `{cnn_metrics['split_counts']['val_windows']}` / `{cnn_metrics['split_counts']['test_windows']}`",
        f"- Trainable Parameters: `{cnn_metrics['trainable_parameters']}` | Hyperparameters: `{json.dumps(cnn_metrics['hyperparameters'])}`",
        f"- Accuracy: `{cnn_metrics['accuracy']}` | Macro Precision: `{cnn_metrics['macro_precision']}` | Macro Recall: `{cnn_metrics['macro_recall']}` | Macro F1: `{cnn_metrics['macro_f1']}`",
        f"- Majority Baseline (Accuracy / Macro F1): `{cnn_metrics['majority_baseline_test']['accuracy']}` / `{cnn_metrics['majority_baseline_test']['macro_f1']}`",
        "",
        "## Thermal Regression",
        f"- Total Rows: `{thermal_metrics['total_observations_before_filtering']}` across `{thermal_metrics['independent_trajectories']}` trajectories | Valid (train/val/test): `{thermal_metrics['valid_observations_after_feature_prep']['train']}` / `{thermal_metrics['valid_observations_after_feature_prep']['val']}` / `{thermal_metrics['valid_observations_after_feature_prep']['test']}`",
        f"- Backend: `{thermal_metrics['model_backend_used']}` | Hyperparameters: `{json.dumps(thermal_metrics['hyperparameters'])}`",
        f"- MAE: `{thermal_metrics['mae']}` | RMSE: `{thermal_metrics['rmse']}` | R2: `{thermal_metrics['r2']}` | Mean Residual: `{thermal_metrics['mean_residual']}` | Max |Residual|: `{thermal_metrics['max_abs_residual']}`",
        f"- Persistence Baseline (MAE / RMSE / R2): `{thermal_metrics['baselines_on_identical_test_set']['previous_temperature_persistence']['mae']}` / `{thermal_metrics['baselines_on_identical_test_set']['previous_temperature_persistence']['rmse']}` / `{thermal_metrics['baselines_on_identical_test_set']['previous_temperature_persistence']['r2']}`",
        f"- Constant Mean Baseline (MAE / RMSE / R2): `{thermal_metrics['baselines_on_identical_test_set']['training_mean_constant_predictor']['mae']}` / `{thermal_metrics['baselines_on_identical_test_set']['training_mean_constant_predictor']['rmse']}` / `{thermal_metrics['baselines_on_identical_test_set']['training_mean_constant_predictor']['r2']}`",
        "",
        "## Separated Latency & Memory Benchmark",
        f"- Repetitions: `{bench_data['repetitions']}` (warm-up: `{bench_data['warmup_repetitions']}`) | Model Init: `{bench_data['model_init_ms']} ms`",
        f"- DSP Window Mean/Median/P95/Max (ms): `{bench_data['dsp_single_window_latency_ms']['mean']}` / `{bench_data['dsp_single_window_latency_ms']['median']}` / `{bench_data['dsp_single_window_latency_ms']['p95']}` / `{bench_data['dsp_single_window_latency_ms']['max']}`",
        f"- CNN Warmed Single-Window Mean/Median/P95/Max (ms): `{bench_data['cnn_warmed_single_window_latency_ms']['mean']}` / `{bench_data['cnn_warmed_single_window_latency_ms']['median']}` / `{bench_data['cnn_warmed_single_window_latency_ms']['p95']}` / `{bench_data['cnn_warmed_single_window_latency_ms']['max']}`",
        f"- Thermal Warmed Single-Row Mean/Median/P95/Max (ms): `{bench_data['thermal_warmed_single_row_latency_ms']['mean']}` / `{bench_data['thermal_warmed_single_row_latency_ms']['median']}` / `{bench_data['thermal_warmed_single_row_latency_ms']['p95']}` / `{bench_data['thermal_warmed_single_row_latency_ms']['max']}`",
        f"- Full Edge Pipeline Mean/Median/P95/Max (ms): `{bench_data['complete_edge_pipeline_latency_ms']['mean']}` / `{bench_data['complete_edge_pipeline_latency_ms']['median']}` / `{bench_data['complete_edge_pipeline_latency_ms']['p95']}` / `{bench_data['complete_edge_pipeline_latency_ms']['max']}`",
        f"- Peak Traced Python Memory (`tracemalloc`): `{bench_data['memory']['peak_traced_kib']} KiB`",
        "",
        "## Advisory Shift Check",
        f"- Nominal Session State: `{nominal_fusion.fused_advisory_level}` | Elevated Check State: `{elevated_fusion.fused_advisory_level}`",
    ]) + "\n"
    (out_dir / "evaluation_summary.md").write_text(summary_md, encoding="utf-8")
    return out_dir


if __name__ == "__main__":
    result_dir = run_edge_poc_evaluation(benchmark_reps=100)
    print(f"Evaluation artifacts written to: {result_dir}")

