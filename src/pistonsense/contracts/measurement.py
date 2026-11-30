"""Canonical measurement contract definitions (Task B-02, v0.2.1-draft)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math
from typing import Any

CONTRACT_VERSION = "0.2.1-draft"


class ProvenanceCategory(str, Enum):
    """Explicit origin category for measurements and quantities (INV-04)."""

    NATIVE = "NATIVE"
    EMULATED = "EMULATED"
    DERIVED = "DERIVED"
    PREDICTED = "PREDICTED"


class QualityStatus(str, Enum):
    """Observation validity state (INV-09)."""

    VALID = "VALID"
    MISSING = "MISSING"
    INVALID = "INVALID"
    STALE = "STALE"


class ShaftReference(str, Enum):
    """Explicit shaft reference for rotational speed measurements."""

    CRANKSHAFT = "CRANKSHAFT"
    PROPELLER = "PROPELLER"
    CAMSHAFT = "CAMSHAFT"
    UNSPECIFIED = "UNSPECIFIED"


# Canonical units aligned with PistonSense Master Framework v1.1 Section 7.1 + registered derived signals
CANONICAL_UNITS_BY_SIGNAL: dict[str, str] = {
    "engine_rpm": "rpm",
    "manifold_pressure_kpa": "kPa",
    "cht_deg_c": "deg_C",
    "egt_deg_c": "deg_C",
    "oil_temperature_deg_c": "deg_C",
    "oil_pressure_kpa": "kPa",
    "fuel_flow_kg_s": "kg/s",
    "oat_deg_c": "deg_C",
    "atmospheric_pressure_kpa": "kPa",
    "air_density_kg_m3": "kg/m^3",
    "altitude_m": "m",
    "density_altitude_m": "m",
    "true_airspeed_m_s": "m/s",
    "indicated_airspeed_m_s": "m/s",
    "airspeed_m_s": "m/s",
    "tas_mass_flux_proxy_kg_m2_s": "kg/(m^2*s)",
    "cht_minus_oat_deg_c": "deg_C",
    "angle_rad": "rad",
    "angular_velocity_rad_s": "rad/s",
    "vibration_accel_m_s2": "m/s^2",
    "vibration_accel_arb": "arbitrary",
}


def _is_strict_finite_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _require_enum_member(val: Any, enum_cls: type[Enum], field_name: str) -> Enum:
    if not isinstance(val, enum_cls):
        raise ValueError(f"{field_name} must be a {enum_cls.__name__} instance, got {val!r}")
    return val


def normalize_enum_value(raw: Any, enum_cls: type[Enum], field_name: str) -> Enum:
    """Normalize a recognized enum member or exact canonical string at deserialization boundaries."""
    if isinstance(raw, enum_cls):
        return raw
    if isinstance(raw, str):
        for member in enum_cls:
            if raw == member.value or raw == member.name:
                return member
    raise ValueError(f"Unrecognized {field_name} value: {raw!r}")


@dataclass(frozen=True)
class TimestampBundle:
    """Explicit time references (source/sim time, host UTC, monotonic elapsed, domain/segment)."""

    source_time_s: float | None = None
    recv_utc_iso: str | None = None
    mono_elapsed_s: float | None = None
    staleness_s: float | None = None
    clock_domain: str | None = None
    continuity_segment_id: str | None = None
    observed_time_s: float | None = None
    available_time_s: float | None = None

    def __post_init__(self) -> None:
        for field_name in (
            "source_time_s",
            "mono_elapsed_s",
            "staleness_s",
            "observed_time_s",
            "available_time_s",
        ):
            val = getattr(self, field_name)
            if val is not None and not _is_strict_finite_number(val):
                raise ValueError(f"{field_name} must be a finite int/float or None, got {val!r}")
        if self.staleness_s is not None and float(self.staleness_s) < 0.0:
            raise ValueError(f"staleness_s cannot be negative, got {self.staleness_s}")
        for str_field in ("clock_domain", "continuity_segment_id"):
            sval = getattr(self, str_field)
            if sval is not None and (not isinstance(sval, str) or not sval.strip()):
                raise ValueError(f"{str_field} must be a non-empty string or None, got {sval!r}")


@dataclass(frozen=True)
class CanonicalMeasurement:
    """Single canonical macro measurement observation with provenance and quality."""

    signal_id: str
    value: float | None
    unit: str
    provenance: ProvenanceCategory
    quality: QualityStatus
    timestamps: TimestampBundle
    source_id: str
    session_id: str
    engine_id: str = "ENG01"
    shaft_reference: ShaftReference = ShaftReference.UNSPECIFIED
    contract_version: str = CONTRACT_VERSION
    extra: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.signal_id, str) or not self.signal_id.strip():
            raise ValueError("signal_id must be a non-empty string")
        if not isinstance(self.unit, str) or not self.unit.strip():
            raise ValueError("unit must be a non-empty string")
        if not isinstance(self.source_id, str) or not self.source_id.strip():
            raise ValueError("source_id must be a non-empty string")
        if not isinstance(self.session_id, str) or not self.session_id.strip():
            raise ValueError("session_id must be a non-empty string")
        if not isinstance(self.timestamps, TimestampBundle):
            raise ValueError("timestamps must be a TimestampBundle instance")

        _require_enum_member(self.provenance, ProvenanceCategory, "provenance")
        _require_enum_member(self.quality, QualityStatus, "quality")
        _require_enum_member(self.shaft_reference, ShaftReference, "shaft_reference")

        if self.extra is not None:
            if not isinstance(self.extra, dict):
                raise ValueError("extra must be a dict or None")
            object.__setattr__(self, "extra", dict(self.extra))

        expected_unit = CANONICAL_UNITS_BY_SIGNAL.get(self.signal_id)
        if expected_unit is not None and self.unit != expected_unit:
            raise ValueError(
                f"Unit mismatch for signal '{self.signal_id}': expected '{expected_unit}', got '{self.unit}'"
            )

        if self.quality != QualityStatus.VALID:
            # INV-09: Missing, invalid, or stale observations must never carry a numeric value.
            if self.value is not None:
                raise ValueError(
                    f"Measurement with quality={self.quality.value} must have value=None, got {self.value!r}"
                )
        else:
            if not _is_strict_finite_number(self.value):
                raise ValueError(
                    f"VALID measurement for '{self.signal_id}' requires a finite numeric value, got {self.value!r}"
                )


@dataclass(frozen=True)
class WaveformBlockContract:
    """Bounded high-rate waveform block contract (distinct from macro scalar samples)."""

    channel_id: str
    start_source_time_s: float
    sample_rate_hz: float
    samples: tuple[float, ...]
    unit: str
    provenance: ProvenanceCategory
    quality: QualityStatus
    source_id: str
    session_id: str
    engine_id: str = "ENG01"
    contract_version: str = CONTRACT_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.channel_id, str) or not self.channel_id.strip():
            raise ValueError("channel_id must be a non-empty string")
        if not isinstance(self.unit, str) or not self.unit.strip():
            raise ValueError("unit must be a non-empty string")
        if not isinstance(self.source_id, str) or not self.source_id.strip():
            raise ValueError("source_id must be a non-empty string")
        if not isinstance(self.session_id, str) or not self.session_id.strip():
            raise ValueError("session_id must be a non-empty string")
        if not _is_strict_finite_number(self.sample_rate_hz) or float(self.sample_rate_hz) <= 0.0:
            raise ValueError(f"sample_rate_hz must be positive and finite, got {self.sample_rate_hz!r}")
        if not _is_strict_finite_number(self.start_source_time_s):
            raise ValueError(f"start_source_time_s must be finite, got {self.start_source_time_s!r}")

        _require_enum_member(self.provenance, ProvenanceCategory, "provenance")
        _require_enum_member(self.quality, QualityStatus, "quality")

        if not isinstance(self.samples, tuple):
            raise ValueError(f"samples must be an immutable tuple, got {type(self.samples).__name__}")

        if self.quality == QualityStatus.VALID:
            if len(self.samples) == 0:
                raise ValueError("VALID WaveformBlockContract cannot be empty")
            for idx, s in enumerate(self.samples):
                if not _is_strict_finite_number(s):
                    raise ValueError(f"Non-finite or non-numeric sample at index {idx} in VALID waveform block")
        else:
            if len(self.samples) > 0:
                raise ValueError(
                    f"WaveformBlockContract with quality={self.quality.value} must have empty samples tuple"
                )