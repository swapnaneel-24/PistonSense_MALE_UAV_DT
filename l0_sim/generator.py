from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List


@dataclass(frozen=True)
class L0ScenarioConfig:
    scenario_id: str
    scenario_family: str
    lineage_id: str
    random_seed: int = 42
    dt_sec: float = 0.25
    duration_sec: float = 60.0
    rpm_base: float = 2200.0
    rpm_amp: float = 250.0
    tau_fast_sec: float = 4.0
    tau_slow_sec: float = 18.0
    endpoint_cycles: int = 500
    generator_version: str = "l0_sim_v0.1.0"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def run_l0_simulation(cfg: L0ScenarioConfig, out_root: Path) -> Path:
    """
    Deterministic L0 reference generator:
    - Produces noise-free reduced-order observations and separate hidden reference truth.
    - Does NOT claim physical Rotax/MALE engine validation.
    """
    steps = int(cfg.duration_sec / cfg.dt_sec) + 1
    run_dir = out_root / f"{cfg.scenario_id}_seed{cfg.random_seed}"
    run_dir.mkdir(parents=True, exist_ok=True)

    # Seeded deterministic phase offset (kept reproducible per seed)
    _ = cfg.random_seed  # Deterministic L0 trajectory is fully determined by config + seed
    phase_rad = ((cfg.random_seed * 137) % 360) * (math.pi / 180.0)

    t_fast = 380.0
    t_slow = 150.0
    theta_deg = 0.0
    degradation_d = 0.0

    observations: List[Dict[str, object]] = []
    reference_truth: List[Dict[str, object]] = []

    for step_idx in range(steps):
        t = round(step_idx * cfg.dt_sec, 6)
        # Smooth deterministic operating profile
        regime = "climb_cruise_sweep"
        rpm = cfg.rpm_base + cfg.rpm_amp * math.sin(2.0 * math.pi * t / max(cfg.duration_sec, 1.0))
        omega_deg_per_sec = 6.0 * rpm
        theta_deg = (theta_deg + omega_deg_per_sec * cfg.dt_sec) % 720.0

        # Coupled reduced-order thermal states (distinct lag constants)
        target_fast = 420.0 + 0.08 * (rpm - 2000.0)
        target_slow = 165.0 + 0.03 * (rpm - 2000.0)
        t_fast += (cfg.dt_sec / cfg.tau_fast_sec) * (target_fast - t_fast)
        t_slow += (cfg.dt_sec / cfg.tau_slow_sec) * (target_slow - t_slow)

        # Deterministic multi-order synthetic waveform sample at crank phase
        vib_amp = (
            0.40 * math.sin(0.5 * math.radians(theta_deg) + phase_rad)
            + 1.00 * math.sin(1.0 * math.radians(theta_deg))
            + 0.35 * math.sin(2.0 * math.radians(theta_deg))
        )

        # Discrete synthetic degradation trajectory toward declared simulation endpoint
        delta_d = 0.001 * (rpm / max(cfg.rpm_base, 1.0))
        degradation_d += delta_d
        cycle_idx = min(step_idx, cfg.endpoint_cycles)
        rul_sim_cycles = max(0, cfg.endpoint_cycles - cycle_idx)

        observations.append({
            "step": step_idx,
            "t_sec": t,
            "regime": regime,
            "rpm": round(rpm, 4),
            "crank_angle_deg": round(theta_deg, 4),
            "temp_fast_c": round(t_fast, 4),
            "temp_slow_c": round(t_slow, 4),
            "vib_order_composite": round(vib_amp, 6),
        })

        reference_truth.append({
            "step": step_idx,
            "t_sec": t,
            "latent_degradation_state": round(degradation_d, 6),
            "synthetic_endpoint_cycles": cfg.endpoint_cycles,
            "rul_sim_cycles": rul_sim_cycles,
            "rul_semantics": "synthetic_endpoint_cycles_only_not_physical_engine_life",
        })

    obs_path = run_dir / "observations.json"
    truth_path = run_dir / "reference_truth.json"
    manifest_path = run_dir / "manifest.json"

    obs_path.write_text(json.dumps(observations, indent=2), encoding="utf-8")
    truth_path.write_text(json.dumps(reference_truth, indent=2), encoding="utf-8")

    manifest = {
        "schema_version": "pistonsense.l0_manifest.v0.1",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "source_kind": "synthetic_numerical",
        "complexity_level": "L0_deterministic_reference",
        "generator_version": cfg.generator_version,
        "random_seed": cfg.random_seed,
        "scenario": asdict(cfg),
        "governance_flags": {
            "observational_only": True,
            "physical_engine_validated": False,
            "control_authority": "NONE",
        },
        "artifacts": {
            "observations.json": {
                "sha256": _sha256_file(obs_path),
                "rows": len(observations),
            },
            "reference_truth.json": {
                "sha256": _sha256_file(truth_path),
                "rows": len(reference_truth),
            },
        },
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return run_dir


if __name__ == "__main__":
    config = L0ScenarioConfig(
        scenario_id="l0_baseline_001",
        scenario_family="reduced_order_reference",
        lineage_id="lineage_l0_ref",
        random_seed=42,
        duration_sec=10.0,
        dt_sec=0.5,
    )
    out_dir = run_l0_simulation(config, Path("outputs/l0_runs"))
    print(f"Generated L0 bundle: {out_dir}")
