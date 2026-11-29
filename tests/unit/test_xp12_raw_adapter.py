"""Unit tests for raw-to-canonical X-Plane 12 adapter."""

import json
from pathlib import Path

from pistonsense.adapters import (
    load_and_map_session,
    map_telemetry_row_to_measurements,
    summarize_measurements,
)
from pistonsense.contracts import ProvenanceCategory, QualityStatus


def test_row_mapping_converts_units_and_preserves_null_as_missing() -> None:
    row = {
        "sample_idx": "0",
        "recv_utc_iso": "2026-11-28T15:06:27.456196+00:00",
        "mono_elapsed_s": "0.000345",
        "sim_time_raw": "111.13483",
        "rpm_cockpit__val": "2400.0",
        "rpm_cockpit__status": "OK",
        "rpm_cockpit__dims": "list_len_16",
        "map_inhg__val": "29.92",
        "map_inhg__status": "OK",
        "map_inhg__dims": "list_len_16",
        "oil_press_psi__val": "",
        "oil_press_psi__status": "NULL_VALUE",
        "oil_press_psi__dims": "null",
        "baro_pa__val": "101325.0",
        "baro_pa__status": "OK",
        "baro_pa__dims": "scalar",
    }

    meas_list, next_t = map_telemetry_row_to_measurements(row, session_id="xp12_test")
    assert next_t == 111.13483

    by_sig = {m.signal_id: m for m in meas_list}
    assert by_sig["engine_rpm"].value == 2400.0
    assert by_sig["engine_rpm"].unit == "rpm"
    assert by_sig["engine_rpm"].provenance == ProvenanceCategory.NATIVE
    assert by_sig["engine_rpm"].quality == QualityStatus.VALID

    assert by_sig["manifold_pressure_kpa"].unit == "kPa"
    assert by_sig["manifold_pressure_kpa"].value is not None
    assert abs(by_sig["manifold_pressure_kpa"].value - (29.92 * 3.3863886666667)) < 1e-6

    assert by_sig["atmospheric_pressure_kpa"].unit == "kPa"
    assert by_sig["atmospheric_pressure_kpa"].value == 101.325

    assert by_sig["oil_pressure_kpa"].quality == QualityStatus.MISSING
    assert by_sig["oil_pressure_kpa"].value is None


def test_load_and_map_session_flags_stalled_sim_clock_and_summarizes(tmp_path: Path) -> None:
    session_dir = tmp_path / "xp12_sample"
    session_dir.mkdir()
    (session_dir / "manifest.json").write_text(
        json.dumps({"session_id": "xp12_sample", "provenance_category": "SIMULATED_NATIVE_XPLANE12"}),
        encoding="utf-8",
    )
    csv_text = (
        "sample_idx,recv_utc_iso,mono_elapsed_s,sim_time_raw,oat_degc__val,oat_degc__status,oat_degc__dims\n"
        "0,2026-11-28T15:06:27Z,0.0,121.72138,15.0,OK,scalar\n"
        "1,2026-11-28T15:06:28Z,0.25,121.72138,,NULL_VALUE,null\n"
    )
    (session_dir / "raw_telemetry.csv").write_text(csv_text, encoding="utf-8")

    mapped = load_and_map_session(session_dir)
    assert len(mapped) == 2
    assert mapped[0].extra is not None
    assert "sim_clock_unchanged_from_prev_row" not in mapped[0].extra
    assert mapped[1].extra is not None
    assert mapped[1].extra.get("sim_clock_unchanged_from_prev_row") is True

    summary = summarize_measurements(mapped)
    oat_stats = summary["oat_deg_c [deg_C]"]
    assert oat_stats["total"] == 2
    assert oat_stats["valid"] == 1
    assert oat_stats["missing"] == 1
    assert oat_stats["min"] == 15.0
    assert oat_stats["max"] == 15.0
    assert oat_stats["stalled_sim_clock_count"] == 1