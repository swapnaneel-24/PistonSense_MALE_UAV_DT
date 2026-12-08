from __future__ import annotations

from l0_sim.mechanical_dsp import compute_kurtosis, extract_mechanical_features
from l0_sim.waveform_generator import WaveformSynthConfig, synthesize_waveform_block


def test_mechanical_dsp_orders_and_zero_rpm_guard() -> None:
    cfg = WaveformSynthConfig(
        session_id="dsp_test_01",
        random_seed=42,
        rpm=2400.0,  # 40 Hz shaft speed -> 0.5x=20 Hz, 1.0x=40 Hz, 2.0x=80 Hz
        sample_rate_hz=2000.0,
        duration_s=1.0,
        amp_0_5x=0.5,
        amp_1_0x=1.2,
        amp_2_0x=0.8,
        broadband_noise_std=0.0,
        impulse_amp=0.0,
    )
    block, _ = synthesize_waveform_block(cfg)
    feats = extract_mechanical_features(block.samples, sample_rate_hz=block.sample_rate_hz, rpm=2400.0)

    assert feats.sample_count == 2000
    assert feats.rms is not None and feats.rms > 0.0
    assert feats.crest_factor is not None and feats.crest_factor > 1.0
    assert feats.kurtosis is not None and feats.kurtosis > 1.0
    assert feats.order_1_0x_amp is not None and feats.order_1_0x_amp > feats.order_0_5x_amp

    # Zero RPM guard returns None order amplitudes without raising
    zero_rpm_feats = extract_mechanical_features(block.samples, sample_rate_hz=block.sample_rate_hz, rpm=0.0)
    assert zero_rpm_feats.order_0_5x_amp is None
    assert zero_rpm_feats.order_1_0x_amp is None
    assert zero_rpm_feats.order_2_0x_amp is None


def test_kurtosis_impulse_sensitivity() -> None:
    smooth_cfg = WaveformSynthConfig(
        session_id="dsp_smooth",
        random_seed=5,
        rpm=1800.0,
        sample_rate_hz=1000.0,
        duration_s=0.5,
        amp_0_5x=0.0,
        amp_1_0x=1.0,
        amp_2_0x=0.0,
        broadband_noise_std=0.0,
        impulse_amp=0.0,
    )
    impulse_cfg = WaveformSynthConfig(
        session_id="dsp_impulse",
        random_seed=5,
        rpm=1800.0,
        sample_rate_hz=1000.0,
        duration_s=0.5,
        amp_0_5x=0.0,
        amp_1_0x=1.0,
        amp_2_0x=0.0,
        broadband_noise_std=0.0,
        impulse_amp=6.0,
    )
    b_smooth, _ = synthesize_waveform_block(smooth_cfg)
    b_imp, _ = synthesize_waveform_block(impulse_cfg)

    k_smooth = compute_kurtosis(b_smooth.samples)
    k_imp = compute_kurtosis(b_imp.samples)
    assert k_smooth is not None and k_imp is not None
    assert k_imp > k_smooth
