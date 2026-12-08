from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import random
from typing import Any

from pistonsense.contracts import (
    CanonicalMeasurement,
    ProvenanceCategory,
    QualityStatus,
    ShaftReference,
    TimestampBundle,
)


@dataclass(frozen=True)
class L1DisturbanceConfig:
    """Controlled L1 measurement/timing disturbances applied one mode at a time or combined."""

    mode: str = "none"  # none | noise | bias | dropout | jitter | combined
    random_seed: int = 42
    # Noise std devs
    rpm_noise_std: float = 0.0
    cht_noise_std: float = 0.0
    oat_noise_std: float = 0.0
    map_noise_std: float = 0.0
    # Additive sensor biases
    rpm_bias: float = 0.0
    cht_bias_c: float = 0.0
    oat_bias_c: float = 0.0
    map_bias_kpa: float = 0.0
    # Step indices where cht_deg_c is dropped (MISSING -> value=None per INV-09)
    dropout_cht_steps: tuple[int, ...] = ()
    # Timestamp jitter std dev (seconds) applied to observed/available time
    time_jitter_std_s: float = 0.0

    def __post_init__(self) -> None:
        valid_modes = {"none", "noise", "bias", "dropout", "jitter", "combined"}
        if self.mode not in valid_modes:
            raise ValueError(f"Unsupported L1 mode {self.mode!r}; expected one of {sorted(valid_modes)}")
        for fname in (
            "rpm_noise_std",
            "cht_noise_std",
            "oat_noise_std",
            "map_noise_std",
            "time_jitter_std_s",
        ):
            val = getattr(self, fname)
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)) or float(val) < 0.0:
                raise ValueError(f"{fname} must be a non-negative finite number, got {val!r}")


def _effective_params(cfg: L1DisturbanceConfig) -> dict[str, Any]:
    """Enable only the selected disturbance unless mode == 'combined' or 'none'."""
    use_noise = cfg.mode in {"noise", "combined"}
    use_bias = cfg.mode in {"bias", "combined"}
    use_dropout = cfg.mode in {"dropout", "combined"}
    use_jitter = cfg.mode in {"jitter", "combined"}
    return {
        "rpm_noise_std": cfg.rpm_noise_std if use_noise else 0.0,
        "cht_noise_std": cfg.cht_noise_std if use_noise else 0.0,
        "oat_noise_std": cfg.oat_noise_std if use_noise else 0.0,
        "map_noise_std": cfg.map_noise_std if use_noise else 0.0,
        "rpm_bias": cfg.rpm_bias if use_bias else 0.0,
        "cht_bias_c": cfg.cht_bias_c if use_bias else 0.0,
        "oat_bias_c": cfg.oat_bias_c if use_bias else 0.0,
        "map_bias_kpa": cfg.map_bias_kpa if use_bias else 0.0,
        "dropout_cht_steps": set(cfg.dropout_cht_steps) if use_dropout else set(),
        "time_jitter_std_s": cfg.time_jitter_std_s if use_jitter else 0.0,
    }


def apply_l1_disturbances_to_rows(
    rows: list[dict[str, Any]],
    cfg: L1DisturbanceConfig,
    *,
    session_id: str,
    source_id: str = "l1_measurement_emulator_v0.1.0",
    base_oat_deg_c: float = 15.0,
    base_map_kpa: float = 95.0,
) -> tuple[list[CanonicalMeasurement], list[dict[str, Any]]]:
    """
    Transform L0 observation rows into L1 CanonicalMeasurements plus separate non-leaked
    disturbance effect logs (never mixed into model input features).
    """
    rng = random.Random(cfg.random_seed)
    eff = _effective_params(cfg)
    measurements: list[CanonicalMeasurement] = []
    effect_log: list[dict[str, Any]] = []

    for row in rows:
        step_idx = int(row["step"])
        t_src = float(row["t_sec"])

        jitter_s = rng.gauss(0.0, eff["time_jitter_std_s"]) if eff["time_jitter_std_s"] > 0.0 else 0.0
        obs_t = round(max(0.0, t_src + jitter_s), 6)
        avail_t = round(max(obs_t, t_src + abs(jitter_s)), 6)

        ts = TimestampBundle(
            source_time_s=t_src,
            mono_elapsed_s=t_src,
            clock_domain="source_time_s",
            continuity_segment_id=f"{session_id}:seg0",
            observed_time_s=obs_t,
            available_time_s=avail_t,
        )

        rpm_val = float(row["rpm"]) + eff["rpm_bias"] + (
            rng.gauss(0.0, eff["rpm_noise_std"]) if eff["rpm_noise_std"] > 0.0 else 0.0
        )
        cht_raw = float(row["temp_slow_c"]) + eff["cht_bias_c"] + (
            rng.gauss(0.0, eff["cht_noise_std"]) if eff["cht_noise_std"] > 0.0 else 0.0
        )
        oat_val = float(base_oat_deg_c) + eff["oat_bias_c"] + (
            rng.gauss(0.0, eff["oat_noise_std"]) if eff["oat_noise_std"] > 0.0 else 0.0
        )
        map_val = float(base_map_kpa) + eff["map_bias_kpa"] + (
            rng.gauss(0.0, eff["map_noise_std"]) if eff["map_noise_std"] > 0.0 else 0.0
        )

        dropped_cht = step_idx in eff["dropout_cht_steps"]
        cht_quality = QualityStatus.MISSING if dropped_cht else QualityStatus.VALID
        cht_value: float | None = None if dropped_cht else round(cht_raw, 4)

        common = dict(
            provenance=ProvenanceCategory.EMULATED,
            timestamps=ts,
            source_id=source_id,
            session_id=session_id,
        )

        measurements.extend([
            CanonicalMeasurement(
                signal_id="engine_rpm",
                value=round(rpm_val, 3),
                unit="rpm",
                quality=QualityStatus.VALID,
                shaft_reference=ShaftReference.CRANKSHAFT,
                **common,
            ),
            CanonicalMeasurement(
                signal_id="cht_deg_c",
                value=cht_value,
                unit="deg_C",
                quality=cht_quality,
                **common,
            ),
            CanonicalMeasurement(
                signal_id="oat_deg_c",
                value=round(oat_val, 3),
                unit="deg_C",
                quality=QualityStatus.VALID,
                **common,
            ),
            CanonicalMeasurement(
                signal_id="manifold_pressure_kpa",
                value=round(map_val, 3),
                unit="kPa",
                quality=QualityStatus.VALID,
                **common,
            ),
        ])

        effect_log.append({
            "step": step_idx,
            "mode": cfg.mode,
            "source_time_s": t_src,
            "observed_time_s": obs_t,
            "available_time_s": avail_t,
            "time_jitter_delta_s": round(obs_t - t_src, 6),
            "cht_dropped_missing": dropped_cht,
            "disturbance_kind": "measurement_level_not_physical_fault",
        })

    return measurements, effect_log


def load_l0_with_l1_disturbance(
    run_dir: Path,
    cfg: L1DisturbanceConfig,
    *,
    session_id: str | None = None,
) -> tuple[list[CanonicalMeasurement], list[dict[str, Any]]]:
    """Load L0 observations.json and apply L1 disturbances (reference_truth.json untouched)."""
    rows = json.loads((run_dir / "observations.json").read_text(encoding="utf-8"))
    sid = session_id or f"{run_dir.name}_{cfg.mode}"
    return apply_l1_disturbances_to_rows(rows, cfg, session_id=sid)
