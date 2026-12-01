"""Adapter mapping X-Plane 12 raw session recordings to CanonicalMeasurement contracts."""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any

from pistonsense.contracts import (
    CanonicalMeasurement,
    ProvenanceCategory,
    QualityStatus,
    ShaftReference,
    TimestampBundle,
)

DEFAULT_SOURCE_ID = "xplane12_web_api_raw"

INHG_TO_KPA = 3.3863886666667
PSI_TO_KPA = 6.894757293168361
KTS_TO_MPS = 0.5144444444444445

_SUPPORTED_PROVENANCE_MAP: dict[str, ProvenanceCategory] = {
    "NATIVE": ProvenanceCategory.NATIVE,
    "SIMULATED_NATIVE_XPLANE12": ProvenanceCategory.NATIVE,
    "EMULATED": ProvenanceCategory.EMULATED,
    "SYNTHETIC": ProvenanceCategory.EMULATED,
    "SYNTHETIC_DEVELOPMENT_FIXTURE": ProvenanceCategory.EMULATED,
    "DERIVED": ProvenanceCategory.DERIVED,
    "PREDICTED": ProvenanceCategory.PREDICTED,
}

# Maps raw CSV channel alias -> (canonical_signal_id, canonical_unit, raw_to_canonical_fn | None)
CHANNEL_SPECS: dict[str, tuple[str, str, Any]] = {
    "rpm_cockpit": ("engine_rpm", "rpm", None),
    "eng_rad_sec": ("angular_velocity_rad_s", "rad/s", None),
    "map_inhg": ("manifold_pressure_kpa", "kPa", lambda v: v * INHG_TO_KPA),
    "cht_cockpit": ("cht_deg_c", "deg_C", None),
    "egt_cockpit": ("egt_deg_c", "deg_C", None),
    "oil_temp_cockpit": ("oil_temperature_deg_c", "deg_C", None),
    "oil_press_psi": ("oil_pressure_kpa", "kPa", lambda v: v * PSI_TO_KPA),
    "fuel_flow_kg_sec": ("fuel_flow_kg_s", "kg/s", None),
    "oat_degc": ("oat_deg_c", "deg_C", None),
    "tas_mps": ("true_airspeed_m_s", "m/s", None),
    "ias_kts_pilot": ("indicated_airspeed_m_s", "m/s", lambda v: v * KTS_TO_MPS),
    "baro_pa": ("atmospheric_pressure_kpa", "kPa", lambda v: v / 1000.0),
}


def resolve_manifest_provenance(raw_prov: Any) -> ProvenanceCategory:
    """Resolve manifest provenance explicitly; reject unknown/unmapped provenance strings."""
    if not isinstance(raw_prov, str) or not raw_prov.strip():
        raise ValueError(f"Unsupported or missing provenance_category: {raw_prov!r}")
    key = raw_prov.strip().upper()
    if key not in _SUPPORTED_PROVENANCE_MAP:
        raise ValueError(f"Unsupported provenance_category '{raw_prov}'; cannot promote unknown value")
    return _SUPPORTED_PROVENANCE_MAP[key]


def _parse_optional_float(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    text = str(raw).strip()
    if text == "":
        return None
    try:
        val = float(text)
    except ValueError:
        return None
    return val if math.isfinite(val) else None


def map_telemetry_row_to_measurements(
    row: dict[str, Any],
    *,
    session_id: str,
    source_id: str = DEFAULT_SOURCE_ID,
    provenance: ProvenanceCategory = ProvenanceCategory.NATIVE,
    configuration_id: str | None = None,
    prev_sim_time_s: float | None = None,
) -> tuple[list[CanonicalMeasurement], float | None]:
    """Convert one raw_telemetry.csv row into CanonicalMeasurement records.

    Never silently zero-fills missing, null, timed-out, or non-finite values.
    """
    sim_raw_val = _parse_optional_float(row.get("sim_time_raw"))
    sim_total_val = _parse_optional_float(row.get("sim_time_total_sec__val"))
    source_time_s = sim_raw_val if sim_raw_val is not None else sim_total_val

    recv_utc = str(row.get("recv_utc_iso") or "").strip() or None
    mono_elapsed = _parse_optional_float(row.get("mono_elapsed_s"))

    sim_clock_stalled = False
    if source_time_s is not None and prev_sim_time_s is not None and source_time_s == prev_sim_time_s:
        sim_clock_stalled = True

    avail_domain = (
        "mono_elapsed_s"
        if mono_elapsed is not None
        else ("source_time_s" if source_time_s is not None else None)
    )
    ts = TimestampBundle(
        source_time_s=source_time_s,
        recv_utc_iso=recv_utc,
        mono_elapsed_s=mono_elapsed,
        clock_domain="xplane_source_and_host_mono",
        availability_clock_domain=avail_domain,
        observed_time_s=source_time_s,
        available_time_s=mono_elapsed if mono_elapsed is not None else source_time_s,
    )

    measurements: list[CanonicalMeasurement] = []
    sample_idx_raw = str(row.get("sample_idx") or "").strip()

    for alias, (signal_id, unit, converter) in CHANNEL_SPECS.items():
        val_col = f"{alias}__val"
        st_col = f"{alias}__status"
        if val_col not in row and st_col not in row:
            continue

        raw_status = str(row.get(st_col) or "").strip()
        parsed_num = _parse_optional_float(row.get(val_col))

        if raw_status == "OK" and parsed_num is not None:
            canon_val = float(converter(parsed_num)) if converter is not None else float(parsed_num)
            if not math.isfinite(canon_val):
                quality = QualityStatus.INVALID
                final_val = None
            else:
                quality = QualityStatus.VALID
                final_val = canon_val
        elif raw_status in {"NULL_VALUE", "UNREGISTERED"}:
            quality = QualityStatus.MISSING
            final_val = None
        else:
            quality = QualityStatus.INVALID
            final_val = None

        extra: dict[str, Any] = {
            "raw_alias": alias,
            "raw_status": raw_status or "UNKNOWN",
            "timing_basis": "row_sim_clock_and_host_poll_approx",
            "transport_valid_only": quality == QualityStatus.VALID,
        }
        if configuration_id:
            extra["configuration_id"] = configuration_id
        if sample_idx_raw:
            extra["sample_idx"] = sample_idx_raw
        if row.get(f"{alias}__dims"):
            extra["raw_dims"] = str(row[f"{alias}__dims"])
        fetch_ms = _parse_optional_float(row.get(f"{alias}__fetch_ms"))
        if fetch_ms is not None:
            extra["request_duration_ms"] = fetch_ms
        if sim_clock_stalled:
            extra["sim_clock_unchanged_from_prev_row"] = True

        measurements.append(
            CanonicalMeasurement(
                signal_id=signal_id,
                value=final_val,
                unit=unit,
                provenance=provenance,
                quality=quality,
                timestamps=ts,
                source_id=source_id,
                session_id=session_id,
                shaft_reference=ShaftReference.UNSPECIFIED,
                extra=extra,
            )
        )

    next_sim_time = source_time_s if source_time_s is not None else prev_sim_time_s
    return measurements, next_sim_time


def load_and_map_session(session_dir: Path) -> list[CanonicalMeasurement]:
    """Load manifest.json and raw_telemetry.csv from a session folder and map all rows."""
    manifest_path = session_dir / "manifest.json"
    csv_path = session_dir / "raw_telemetry.csv"

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    session_id = str(manifest.get("session_id") or session_dir.name)
    raw_source_id = manifest.get("source_id")
    source_id = str(raw_source_id).strip() if raw_source_id else DEFAULT_SOURCE_ID
    cfg_raw = manifest.get("configuration_id")
    configuration_id = str(cfg_raw).strip() if cfg_raw else None

    provenance = resolve_manifest_provenance(manifest.get("provenance_category"))

    all_measurements: list[CanonicalMeasurement] = []
    prev_sim_time: float | None = None

    with csv_path.open("r", newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            row_meas, prev_sim_time = map_telemetry_row_to_measurements(
                row,
                session_id=session_id,
                source_id=source_id,
                provenance=provenance,
                configuration_id=configuration_id,
                prev_sim_time_s=prev_sim_time,
            )
            all_measurements.extend(row_meas)

    return all_measurements


def summarize_measurements(measurements: list[CanonicalMeasurement]) -> dict[str, dict[str, Any]]:
    """Summarize canonical measurements per (signal_id, unit) without zero-filling missing values."""
    summary: dict[str, dict[str, Any]] = {}
    for m in measurements:
        key = f"{m.signal_id} [{m.unit}]"
        entry = summary.setdefault(
            key,
            {
                "signal_id": m.signal_id,
                "unit": m.unit,
                "total": 0,
                "valid": 0,
                "missing": 0,
                "invalid": 0,
                "stale": 0,
                "stalled_sim_clock_count": 0,
                "min": None,
                "max": None,
            },
        )
        entry["total"] += 1
        if m.quality == QualityStatus.VALID and m.value is not None:
            entry["valid"] += 1
            entry["min"] = m.value if entry["min"] is None else min(entry["min"], m.value)
            entry["max"] = m.value if entry["max"] is None else max(entry["max"], m.value)
        elif m.quality == QualityStatus.MISSING:
            entry["missing"] += 1
        elif m.quality == QualityStatus.INVALID:
            entry["invalid"] += 1
        elif m.quality == QualityStatus.STALE:
            entry["stale"] += 1

        if m.extra and m.extra.get("sim_clock_unchanged_from_prev_row") is True:
            entry["stalled_sim_clock_count"] += 1

    return summary