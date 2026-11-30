"""Deterministic, seeded synthetic measurement stream generator (standard library only)."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

from pistonsense.contracts import (
    CanonicalMeasurement,
    ProvenanceCategory,
    QualityStatus,
    ShaftReference,
    TimestampBundle,
)


@dataclass(frozen=True)
class EmulatorConfig:
    """Configuration for a deterministic emulated session."""

    session_id: str = "emul_session_01"
    source_id: str = "deterministic_emulator_v1"
    seed: int = 42
    num_steps: int = 20
    dt_s: float = 0.25
    base_rpm: float = 2400.0
    rpm_amplitude: float = 150.0
    base_cht_c: float = 185.0
    base_oat_c: float = 12.0
    base_map_kpa: float = 95.0
    base_tas_m_s: float = 42.0
    noise_std_rpm: float = 5.0
    noise_std_cht_c: float = 0.5
    missing_step_indices: tuple[int, ...] = ()
    stale_step_indices: tuple[int, ...] = ()


@dataclass(frozen=True)
class EmulatedStep:
    """One emulated time step: runtime canonical measurements + offline-only reference tags."""

    step_index: int
    time_s: float
    measurements: list[CanonicalMeasurement]
    offline_reference: dict[str, object]


def generate_emulated_stream(config: EmulatorConfig) -> list[EmulatedStep]:
    """Generate a deterministic sequence of EmulatedStep records without hidden leak into runtime items."""
    if config.num_steps <= 0:
        raise ValueError("num_steps must be positive")
    if config.dt_s <= 0.0 or not math.isfinite(config.dt_s):
        raise ValueError("dt_s must be positive and finite")

    rng = random.Random(config.seed)
    missing_set = set(config.missing_step_indices)
    stale_set = set(config.stale_step_indices)

    steps: list[EmulatedStep] = []
    for idx in range(config.num_steps):
        t_s = round(idx * config.dt_s, 6)
        ts = TimestampBundle(source_time_s=t_s, mono_elapsed_s=t_s)

        phase = 2.0 * math.pi * idx / max(1, config.num_steps)
        ideal_rpm = config.base_rpm + config.rpm_amplitude * math.sin(phase)
        ideal_cht = config.base_cht_c + 8.0 * (1.0 - math.cos(phase))
        ideal_oat = config.base_oat_c
        ideal_map = config.base_map_kpa
        ideal_tas = config.base_tas_m_s

        rpm_val = ideal_rpm + rng.gauss(0.0, config.noise_std_rpm)
        cht_val = ideal_cht + rng.gauss(0.0, config.noise_std_cht_c)

        if idx in missing_set:
            cht_m = CanonicalMeasurement(
                signal_id="cht_deg_c",
                value=None,
                unit="deg_C",
                provenance=ProvenanceCategory.EMULATED,
                quality=QualityStatus.MISSING,
                timestamps=ts,
                source_id=config.source_id,
                session_id=config.session_id,
            )
            obs_quality = "MISSING"
        elif idx in stale_set:
            cht_m = CanonicalMeasurement(
                signal_id="cht_deg_c",
                value=None,
                unit="deg_C",
                provenance=ProvenanceCategory.EMULATED,
                quality=QualityStatus.STALE,
                timestamps=ts,
                source_id=config.source_id,
                session_id=config.session_id,
            )
            obs_quality = "STALE"
        else:
            cht_m = CanonicalMeasurement(
                signal_id="cht_deg_c",
                value=round(cht_val, 4),
                unit="deg_C",
                provenance=ProvenanceCategory.EMULATED,
                quality=QualityStatus.VALID,
                timestamps=ts,
                source_id=config.source_id,
                session_id=config.session_id,
            )
            obs_quality = "VALID"

        rpm_m = CanonicalMeasurement(
            signal_id="engine_rpm",
            value=round(rpm_val, 3),
            unit="rpm",
            provenance=ProvenanceCategory.EMULATED,
            quality=QualityStatus.VALID,
            timestamps=ts,
            source_id=config.source_id,
            session_id=config.session_id,
            shaft_reference=ShaftReference.CRANKSHAFT,
        )
        oat_m = CanonicalMeasurement(
            signal_id="oat_deg_c",
            value=round(ideal_oat, 3),
            unit="deg_C",
            provenance=ProvenanceCategory.EMULATED,
            quality=QualityStatus.VALID,
            timestamps=ts,
            source_id=config.source_id,
            session_id=config.session_id,
        )
        map_m = CanonicalMeasurement(
            signal_id="manifold_pressure_kpa",
            value=round(ideal_map, 3),
            unit="kPa",
            provenance=ProvenanceCategory.EMULATED,
            quality=QualityStatus.VALID,
            timestamps=ts,
            source_id=config.source_id,
            session_id=config.session_id,
        )
        tas_m = CanonicalMeasurement(
            signal_id="true_airspeed_m_s",
            value=round(ideal_tas, 3),
            unit="m/s",
            provenance=ProvenanceCategory.EMULATED,
            quality=QualityStatus.VALID,
            timestamps=ts,
            source_id=config.source_id,
            session_id=config.session_id,
        )

        steps.append(
            EmulatedStep(
                step_index=idx,
                time_s=t_s,
                measurements=[rpm_m, cht_m, oat_m, map_m, tas_m],
                offline_reference={
                    "seed": config.seed,
                    "ideal_rpm": round(ideal_rpm, 4),
                    "ideal_cht_c": round(ideal_cht, 4),
                    "cht_quality": obs_quality,
                },
            )
        )

    return steps