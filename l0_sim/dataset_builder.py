from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
from typing import Any

from l0_sim.generator import L0ScenarioConfig, run_l0_simulation
from l0_sim.l1_disturbances import L1DisturbanceConfig, apply_l1_disturbances_to_rows
from l0_sim.mechanical_dsp import extract_mechanical_features
from l0_sim.waveform_generator import WaveformSynthConfig, synthesize_waveform_block
from pistonsense.contracts import QualityStatus


@dataclass(frozen=True)
class DatasetBuildConfig:
    """Small initial dataset & lineage-partitioned split config for rapid Edge verification."""

    dataset_id: str = "edge_poc_ds_v0_1"
    base_seed: int = 42
    num_lineages: int = 3
    duration_sec: float = 4.0
    dt_sec: float = 0.25
    waveform_windows_per_lineage: int = 4
    waveform_sample_rate_hz: float = 1000.0
    waveform_duration_s: float = 0.20

    def __post_init__(self) -> None:
        if self.num_lineages < 3:
            raise ValueError("num_lineages must be >= 3 to populate train, val, and test lineage splits")
        if self.waveform_windows_per_lineage <= 0:
            raise ValueError("waveform_windows_per_lineage must be positive")


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def partition_lineages(lineage_ids: list[str]) -> dict[str, list[str]]:
    """Deterministic lineage-level partition (never splits windows from the same lineage)."""
    ordered = sorted(set(lineage_ids))
    n = len(ordered)
    if n < 3:
        raise ValueError("Need at least 3 distinct lineages for train/val/test split")
    train_cut = max(1, int(round(n * 0.6)))
    val_cut = max(train_cut + 1, int(round(n * 0.8))) if n - train_cut >= 2 else train_cut + 1
    if val_cut >= n:
        val_cut = n - 1
    return {
        "train": ordered[:train_cut],
        "val": ordered[train_cut:val_cut],
        "test": ordered[val_cut:],
    }


def build_initial_edge_dataset(cfg: DatasetBuildConfig, out_root: Path) -> Path:
    """
    Build a small initial thermal + mechanical dataset partitioned by lineage_id,
    keeping hidden reference truth isolated from feature/observation records.
    """
    ds_dir = out_root / cfg.dataset_id
    raw_l0_dir = ds_dir / "l0_runs"
    raw_l0_dir.mkdir(parents=True, exist_ok=True)

    modes = ("none", "noise", "bias", "dropout", "jitter", "combined")
    thermal_records: list[dict[str, Any]] = []
    mechanical_records: list[dict[str, Any]] = []
    truth_records: list[dict[str, Any]] = []
    lineage_ids: list[str] = []

    for l_idx in range(cfg.num_lineages):
        lineage_id = f"lineage_{l_idx:02d}"
        lineage_ids.append(lineage_id)
        l0_cfg = L0ScenarioConfig(
            scenario_id=f"{cfg.dataset_id}_{lineage_id}",
            scenario_family="edge_poc_initial",
            lineage_id=lineage_id,
            random_seed=cfg.base_seed + l_idx * 100,
            duration_sec=cfg.duration_sec,
            dt_sec=cfg.dt_sec,
        )
        run_dir = run_l0_simulation(l0_cfg, raw_l0_dir)
        obs_rows = json.loads((run_dir / "observations.json").read_text(encoding="utf-8"))
        truth_rows = json.loads((run_dir / "reference_truth.json").read_text(encoding="utf-8"))

        for t_row, tr_row in zip(obs_rows, truth_rows):
            truth_records.append({
                "lineage_id": lineage_id,
                "step": t_row["step"],
                "t_sec": t_row["t_sec"],
                "latent_degradation_state": tr_row["latent_degradation_state"],
                "rul_sim_cycles": tr_row["rul_sim_cycles"],
                "synthetic_reference_only": True,
            })

        mode = modes[l_idx % len(modes)]
        l1_cfg = L1DisturbanceConfig(
            mode=mode,
            random_seed=cfg.base_seed + l_idx * 100 + 7,
            rpm_noise_std=8.0,
            cht_noise_std=0.8,
            cht_bias_c=4.0,
            dropout_cht_steps=(2,) if len(obs_rows) > 2 else (),
            time_jitter_std_s=0.02,
        )
        meas_list, _ = apply_l1_disturbances_to_rows(
            obs_rows,
            l1_cfg,
            session_id=f"{cfg.dataset_id}_{lineage_id}_{mode}",
        )

        # Group measurements per source timestamp for clean tabular thermal rows
        by_step: dict[float, dict[str, Any]] = {}
        for m in meas_list:
            t_key = float(m.timestamps.source_time_s or 0.0)
            entry = by_step.setdefault(t_key, {"lineage_id": lineage_id, "l1_mode": mode, "t_sec": t_key})
            if m.signal_id == "cht_deg_c":
                entry["cht_quality"] = m.quality.value
                entry["cht_deg_c"] = m.value if m.quality == QualityStatus.VALID else None
            else:
                entry[m.signal_id] = m.value

        for t_key in sorted(by_step.keys()):
            thermal_records.append(by_step[t_key])

        # Build small initial mechanical windows per lineage
        for w_idx in range(cfg.waveform_windows_per_lineage):
            base_row = obs_rows[w_idx % len(obs_rows)]
            rpm_val = float(base_row["rpm"])
            w_cfg = WaveformSynthConfig(
                session_id=f"{cfg.dataset_id}_{lineage_id}_w{w_idx}",
                channel_id="vib_accel_main",
                random_seed=cfg.base_seed + l_idx * 100 + w_idx + 1,
                rpm=rpm_val,
                sample_rate_hz=cfg.waveform_sample_rate_hz,
                duration_s=cfg.waveform_duration_s,
                start_time_s=float(base_row["t_sec"]),
                impulse_amp=2.5 if w_idx == cfg.waveform_windows_per_lineage - 1 else 0.0,
            )
            block, _ = synthesize_waveform_block(w_cfg)
            feats = extract_mechanical_features(
                block.samples,
                sample_rate_hz=block.sample_rate_hz,
                rpm=rpm_val,
            )
            mechanical_records.append({
                "lineage_id": lineage_id,
                "window_index": w_idx,
                "start_time_s": block.start_source_time_s,
                "rpm": rpm_val,
                "rms": feats.rms,
                "crest_factor": feats.crest_factor,
                "kurtosis": feats.kurtosis,
                "dominant_freq_hz": feats.dominant_freq_hz,
                "order_0_5x_amp": feats.order_0_5x_amp,
                "order_1_0x_amp": feats.order_1_0x_amp,
                "order_2_0x_amp": feats.order_2_0x_amp,
            })

    splits = partition_lineages(lineage_ids)
    thermal_text = json.dumps(thermal_records, indent=2)
    mech_text = json.dumps(mechanical_records, indent=2)
    truth_text = json.dumps(truth_records, indent=2)
    splits_text = json.dumps(splits, indent=2)

    (ds_dir / "thermal_observations.json").write_text(thermal_text, encoding="utf-8")
    (ds_dir / "mechanical_windows.json").write_text(mech_text, encoding="utf-8")
    (ds_dir / "reference_truth.json").write_text(truth_text, encoding="utf-8")
    (ds_dir / "lineage_splits.json").write_text(splits_text, encoding="utf-8")

    manifest = {
        "schema_version": "pistonsense.edge_poc_dataset.v0.1",
        "dataset_id": cfg.dataset_id,
        "config": asdict(cfg),
        "lineage_splits": splits,
        "counts": {
            "lineages": len(lineage_ids),
            "thermal_rows": len(thermal_records),
            "mechanical_windows": len(mechanical_records),
            "reference_truth_rows": len(truth_records),
        },
        "governance_flags": {
            "observational_only": True,
            "physical_engine_validated": False,
            "control_authority": "NONE",
            "synthetic_reference_separated": True,
        },
        "sha256": {
            "thermal_observations.json": _sha256_text(thermal_text),
            "mechanical_windows.json": _sha256_text(mech_text),
            "reference_truth.json": _sha256_text(truth_text),
            "lineage_splits.json": _sha256_text(splits_text),
        },
    }
    (ds_dir / "dataset_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return ds_dir
