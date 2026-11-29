"""Unit tests for canonical measurement contracts (Task B-02)."""

import pytest

from pistonsense.contracts import (
    CONTRACT_VERSION,
    CanonicalMeasurement,
    ProvenanceCategory,
    QualityStatus,
    ShaftReference,
    TimestampBundle,
    WaveformBlockContract,
)


def test_valid_native_measurement_and_canonical_unit() -> None:
    ts = TimestampBundle(source_time_s=12.5, recv_utc_iso="2026-11-27T00:00:00Z", mono_elapsed_s=12.51)
    m = CanonicalMeasurement(
        signal_id="engine_rpm",
        value=2350.0,
        unit="rpm",
        provenance=ProvenanceCategory.NATIVE,
        quality=QualityStatus.VALID,
        timestamps=ts,
        source_id="xplane12_web_api",
        session_id="sess_001",
        shaft_reference=ShaftReference.CRANKSHAFT,
    )
    assert m.value == 2350.0
    assert m.unit == "rpm"
    assert m.provenance == ProvenanceCategory.NATIVE
    assert m.quality == QualityStatus.VALID
    assert m.shaft_reference == ShaftReference.CRANKSHAFT
    assert m.contract_version == CONTRACT_VERSION


def test_unit_mismatch_rejected_for_known_signal() -> None:
    ts = TimestampBundle(source_time_s=1.0)
    with pytest.raises(ValueError, match="Unit mismatch"):
        CanonicalMeasurement(
            signal_id="cht_deg_c",
            value=350.0,
            unit="deg_F",
            provenance=ProvenanceCategory.NATIVE,
            quality=QualityStatus.VALID,
            timestamps=ts,
            source_id="xplane12_web_api",
            session_id="sess_001",
        )


def test_non_finite_valid_value_rejected() -> None:
    ts = TimestampBundle(source_time_s=1.0)
    with pytest.raises(ValueError, match="finite numeric value"):
        CanonicalMeasurement(
            signal_id="manifold_pressure_kpa",
            value=float("nan"),
            unit="kPa",
            provenance=ProvenanceCategory.NATIVE,
            quality=QualityStatus.VALID,
            timestamps=ts,
            source_id="xplane12_web_api",
            session_id="sess_001",
        )


def test_waveform_block_valid_and_invalid_states() -> None:
    blk = WaveformBlockContract(
        channel_id="vib_x",
        start_source_time_s=5.0,
        sample_rate_hz=1000.0,
        samples=(0.12, -0.08, 0.04),
        unit="arbitrary",
        provenance=ProvenanceCategory.EMULATED,
        quality=QualityStatus.VALID,
        source_id="emulator_v0",
        session_id="sess_001",
    )
    assert len(blk.samples) == 3

    with pytest.raises(ValueError, match="empty samples tuple"):
        WaveformBlockContract(
            channel_id="vib_x",
            start_source_time_s=5.0,
            sample_rate_hz=1000.0,
            samples=(0.12,),
            unit="arbitrary",
            provenance=ProvenanceCategory.EMULATED,
            quality=QualityStatus.STALE,
            source_id="emulator_v0",
            session_id="sess_001",
        )