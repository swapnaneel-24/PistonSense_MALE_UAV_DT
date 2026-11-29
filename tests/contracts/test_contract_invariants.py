"""Contract invariant tests for PistonSense measurement contracts (INV-04, INV-09)."""

import pytest

from pistonsense.contracts import (
    CanonicalMeasurement,
    ProvenanceCategory,
    QualityStatus,
    TimestampBundle,
)


@pytest.mark.parametrize(
    "bad_quality",
    [QualityStatus.MISSING, QualityStatus.INVALID, QualityStatus.STALE],
)
def test_non_valid_quality_cannot_carry_numeric_value(bad_quality: QualityStatus) -> None:
    ts = TimestampBundle(source_time_s=10.0, staleness_s=2.5 if bad_quality == QualityStatus.STALE else None)
    with pytest.raises(ValueError, match="must have value=None"):
        CanonicalMeasurement(
            signal_id="oil_pressure_kpa",
            value=0.0,
            unit="kPa",
            provenance=ProvenanceCategory.NATIVE,
            quality=bad_quality,
            timestamps=ts,
            source_id="xplane12_web_api",
            session_id="sess_001",
        )


@pytest.mark.parametrize(
    "bad_quality",
    [QualityStatus.MISSING, QualityStatus.INVALID, QualityStatus.STALE],
)
def test_missing_invalid_stale_permitted_with_value_none(bad_quality: QualityStatus) -> None:
    ts = TimestampBundle(source_time_s=10.0)
    m = CanonicalMeasurement(
        signal_id="egt_deg_c",
        value=None,
        unit="deg_C",
        provenance=ProvenanceCategory.DERIVED,
        quality=bad_quality,
        timestamps=ts,
        source_id="edge_preprocessor",
        session_id="sess_001",
    )
    assert m.value is None
    assert m.quality == bad_quality