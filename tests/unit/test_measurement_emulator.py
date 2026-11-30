"""Unit tests for deterministic measurement emulator and runtime isolation."""

import pytest

from pistonsense.contracts import (
    CONTRACT_VERSION,
    CANONICAL_UNITS_BY_SIGNAL,
    CanonicalMeasurement,
    ProvenanceCategory,
    QualityStatus,
    TimestampBundle,
    WaveformBlockContract,
)
from pistonsense.emulation import (
    EmulatorConfig,
    RuntimeEmulatedStream,
    generate_emulated_stream,
    iter_runtime_measurements,
)


def test_emulator_is_deterministic_and_preserves_missing_stale_none() -> None:
    cfg = EmulatorConfig(
        seed=123,
        num_steps=6,
        missing_step_indices=(2,),
        stale_step_indices=(4,),
    )
    run_a = generate_emulated_stream(cfg)
    run_b = generate_emulated_stream(cfg)

    assert len(run_a) == 6
    vals_a = [m.value for st in run_a for m in st.measurements if m.signal_id == "engine_rpm"]
    vals_b = [m.value for st in run_b for m in st.measurements if m.signal_id == "engine_rpm"]
    assert vals_a == vals_b

    for st in run_a:
        for m in st.measurements:
            assert m.provenance == ProvenanceCategory.EMULATED

    cht_step_2 = [m for m in run_a[2].measurements if m.signal_id == "cht_deg_c"][0]
    assert cht_step_2.quality == QualityStatus.MISSING
    assert cht_step_2.value is None

    cht_step_4 = [m for m in run_a[4].measurements if m.signal_id == "cht_deg_c"][0]
    assert cht_step_4.quality == QualityStatus.STALE
    assert cht_step_4.value is None


def test_runtime_stream_isolates_offline_reference_and_enforces_contracts() -> None:
    assert CONTRACT_VERSION == "0.2.1-draft"
    assert "tas_mass_flux_proxy_kg_m2_s" in CANONICAL_UNITS_BY_SIGNAL
    assert "cht_minus_oat_deg_c" in CANONICAL_UNITS_BY_SIGNAL

    cfg = EmulatorConfig(seed=77, num_steps=3)
    items = list(iter_runtime_measurements(cfg))
    assert len(items) == 15
    for m in items:
        assert not hasattr(m, "offline_reference")
        assert not hasattr(m, "ideal_cht_c")

    stream = RuntimeEmulatedStream(cfg)
    assert len(stream.measurements()) == 15

    with pytest.raises(ValueError):
        WaveformBlockContract(
            channel_id="vib_x",
            start_source_time_s=0.0,
            sample_rate_hz=100.0,
            samples=[1.0, 2.0],  # type: ignore[arg-type]
            unit="m/s^2",
            provenance=ProvenanceCategory.EMULATED,
            quality=QualityStatus.VALID,
            source_id="emu",
            session_id="s1",
        )

    with pytest.raises(ValueError):
        CanonicalMeasurement(
            signal_id="engine_rpm",
            value=2200.0,
            unit="rpm",
            provenance=ProvenanceCategory.EMULATED,
            quality="VALID",  # type: ignore[arg-type]
            timestamps=TimestampBundle(source_time_s=0.0),
            source_id="emu",
            session_id="s1",
        )