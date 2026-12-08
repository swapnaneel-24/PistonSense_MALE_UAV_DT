from __future__ import annotations

from l0_sim.waveform_generator import WaveformSynthConfig, synthesize_waveform_block
from pistonsense.contracts import ProvenanceCategory, QualityStatus


def test_waveform_determinism_and_contract() -> None:
    cfg = WaveformSynthConfig(
        session_id="wave_test_01",
        random_seed=77,
        rpm=2400.0,
        sample_rate_hz=1000.0,
        duration_s=0.25,
        impulse_amp=1.5,
    )
    b1, m1 = synthesize_waveform_block(cfg)
    b2, m2 = synthesize_waveform_block(cfg)

    assert b1.samples == b2.samples
    assert m1 == m2
    assert len(b1.samples) == 250
    assert b1.unit == "m/s^2"
    assert b1.provenance == ProvenanceCategory.EMULATED
    assert b1.quality == QualityStatus.VALID
