from __future__ import annotations

from dataclasses import dataclass
import math
import random
from typing import Any

from pistonsense.contracts import ProvenanceCategory, QualityStatus, WaveformBlockContract


@dataclass(frozen=True)
class WaveformSynthConfig:
    """Deterministic multi-order mechanical waveform synthesis config (research/verification)."""

    session_id: str = "l0_wave_01"
    source_id: str = "l0_waveform_synth_v0.1.0"
    channel_id: str = "vib_accel_main"
    random_seed: int = 42
    rpm: float = 2400.0
    sample_rate_hz: float = 2000.0
    duration_s: float = 0.5
    start_time_s: float = 0.0
    amp_0_5x: float = 0.25
    amp_1_0x: float = 1.00
    amp_2_0x: float = 0.45
    broadband_noise_std: float = 0.05
    impulse_amp: float = 0.0
    impulse_phase_deg: float = 90.0

    def __post_init__(self) -> None:
        if self.rpm <= 0.0 or not math.isfinite(self.rpm):
            raise ValueError("rpm must be positive and finite")
        if self.sample_rate_hz <= 0.0 or not math.isfinite(self.sample_rate_hz):
            raise ValueError("sample_rate_hz must be positive and finite")
        if self.duration_s <= 0.0 or not math.isfinite(self.duration_s):
            raise ValueError("duration_s must be positive and finite")
        if self.broadband_noise_std < 0.0 or not math.isfinite(self.broadband_noise_std):
            raise ValueError("broadband_noise_std must be non-negative and finite")


def synthesize_waveform_block(
    cfg: WaveformSynthConfig,
) -> tuple[WaveformBlockContract, dict[str, Any]]:
    """
    Generate a deterministic synthetic vibration waveform block and a separate
    reference metadata dict (never mixed into model inputs).
    """
    rng = random.Random(cfg.random_seed)
    n_samples = max(1, int(round(cfg.sample_rate_hz * cfg.duration_s)))
    dt = 1.0 / cfg.sample_rate_hz

    # Shaft rotational frequency in Hz: RPM / 60
    f_shaft_hz = cfg.rpm / 60.0
    phase_0_5x = rng.uniform(0.0, 2.0 * math.pi)
    phase_1_0x = rng.uniform(0.0, 2.0 * math.pi)
    phase_2_0x = rng.uniform(0.0, 2.0 * math.pi)

    samples: list[float] = []
    for i in range(n_samples):
        t_local = i * dt
        # Accumulated shaft angle in radians (2*pi per revolution)
        theta_rad = 2.0 * math.pi * f_shaft_hz * t_local
        theta_deg_mod720 = math.degrees(theta_rad) % 720.0

        sig = (
            cfg.amp_0_5x * math.sin(0.5 * theta_rad + phase_0_5x)
            + cfg.amp_1_0x * math.sin(1.0 * theta_rad + phase_1_0x)
            + cfg.amp_2_0x * math.sin(2.0 * theta_rad + phase_2_0x)
        )

        if cfg.impulse_amp > 0.0:
            # Localized angular impulse around impulse_phase_deg (mod 720)
            diff_deg = abs(((theta_deg_mod720 - cfg.impulse_phase_deg + 360.0) % 720.0) - 360.0)
            sig += cfg.impulse_amp * math.exp(-((diff_deg / 12.0) ** 2))

        if cfg.broadband_noise_std > 0.0:
            sig += rng.gauss(0.0, cfg.broadband_noise_std)

        samples.append(round(sig, 6))

    block = WaveformBlockContract(
        channel_id=cfg.channel_id,
        start_source_time_s=float(cfg.start_time_s),
        sample_rate_hz=float(cfg.sample_rate_hz),
        samples=tuple(samples),
        unit="m/s^2",
        provenance=ProvenanceCategory.EMULATED,
        quality=QualityStatus.VALID,
        source_id=cfg.source_id,
        session_id=cfg.session_id,
    )

    ref_meta: dict[str, Any] = {
        "random_seed": cfg.random_seed,
        "rpm": cfg.rpm,
        "shaft_freq_hz": f_shaft_hz,
        "sample_count": n_samples,
        "orders_present": ["0.5x", "1.0x", "2.0x"],
        "synthetic_reference_only": True,
        "physical_engine_validated": False,
    }
    return block, ref_meta
