"""Tests for B-04R session integrity, clock/quality checks, fixtures, and deterministic replay."""

import hashlib
import json
from pathlib import Path

import pytest

from pistonsense.adapters import load_and_map_session, map_telemetry_row_to_measurements
from pistonsense.contracts import ProvenanceCategory, QualityStatus
from pistonsense.integrity import (
    ClockEventType,
    SessionReplayEngine,
    assess_session_integrity,
    build_pilot_freeze_fixture_session,
)


def _write_custom_session(
    tmp_path: Path,
    name: str,
    csv_lines: list[str],
    *,
    include_checksum: bool = True,
) -> Path:
    sdir = tmp_path / name
    sdir.mkdir()
    csv_path = sdir / "raw_telemetry.csv"
    csv_path.write_text("\n".join(csv_lines) + "\n", encoding="utf-8")
    artifacts: dict[str, dict[str, str]] = {}
    if include_checksum:
        artifacts["raw_telemetry_csv"] = {
            "path": "raw_telemetry.csv",
            "sha256": hashlib.sha256(csv_path.read_bytes()).hexdigest(),
        }
    manifest = {
        "session_id": name,
        "source_id": "xp12_test_provider",
        "configuration_id": "xp12_rotax914f_surrogate_v1",
        "observational_only": True,
        "physical_engine_validated": False,
        "provenance_category": "SIMULATED_NATIVE_XPLANE12",
        "artifacts": artifacts,
    }
    (sdir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return sdir


def test_tas_and_ias_remain_distinct_signals_and_fixture_is_emulated(tmp_path: Path) -> None:
    row = {
        "sample_idx": "0",
        "recv_utc_iso": "2026-11-28T15:06:27Z",
        "mono_elapsed_s": "0.0",
        "sim_time_raw": "10.0",
        "tas_mps__val": "50.0",
        "tas_mps__status": "OK",
        "tas_mps__fetch_ms": "12.5",
        "ias_kts_pilot__val": "100.0",
        "ias_kts_pilot__status": "OK",
    }
    meas, _ = map_telemetry_row_to_measurements(
        row,
        session_id="s1",
        source_id="prov_a",
        configuration_id="cfg_v1",
    )
    by_sig = {m.signal_id: m for m in meas}
    assert by_sig["true_airspeed_m_s"].value == 50.0
    assert by_sig["true_airspeed_m_s"].source_id == "prov_a"
    assert by_sig["true_airspeed_m_s"].extra is not None
    assert by_sig["true_airspeed_m_s"].extra.get("request_duration_ms") == 12.5
    assert by_sig["true_airspeed_m_s"].extra.get("configuration_id") == "cfg_v1"
    assert by_sig["indicated_airspeed_m_s"].value is not None
    assert abs(by_sig["indicated_airspeed_m_s"].value - 51.44444444444445) < 1e-6

    sdir = build_pilot_freeze_fixture_session(tmp_path)
    mapped = load_and_map_session(sdir)
    assert mapped[0].provenance == ProvenanceCategory.EMULATED


def test_missing_checksum_and_inactive_engine_rejected_for_thermal_training(tmp_path: Path) -> None:
    lines = [
        "sample_idx,recv_utc_iso,mono_elapsed_s,sim_time_raw,rpm_cockpit__val,rpm_cockpit__status,cht_cockpit__val,cht_cockpit__status,oat_degc__val,oat_degc__status",
        "0,2026-11-28T15:00:00Z,0.0,10.0,0.0,OK,200.0,OK,15.0,OK",
        "1,2026-11-28T15:00:00Z,0.25,10.25,0.0,OK,200.0,OK,15.0,OK",
    ]
    sdir_no_sha = _write_custom_session(tmp_path, "no_sha", lines, include_checksum=False)
    rep_no_sha = assess_session_integrity(sdir_no_sha)
    assert rep_no_sha.checksum_status["raw_telemetry_csv"] is None
    assert rep_no_sha.task_eligibility["replay_testing"] is False
    assert rep_no_sha.task_eligibility["thermal_baseline_training"] is False


def test_quality_aware_replay_marks_stalled_rows_stale_with_value_none(tmp_path: Path) -> None:
    sdir = build_pilot_freeze_fixture_session(tmp_path)
    raw_frames = list(SessionReplayEngine(sdir, quality_aware=False).frames())
    assert raw_frames[-1].measurements[0].quality == QualityStatus.VALID

    qa_frames = list(SessionReplayEngine(sdir, quality_aware=True, stall_threshold_s=1.0).frames())
    stalled_meas = qa_frames[-1].measurements[0]
    assert stalled_meas.quality == QualityStatus.STALE
    assert stalled_meas.value is None


def test_clock_jump_and_nonmonotonic_host_clock_flagged(tmp_path: Path) -> None:
    lines = [
        "sample_idx,recv_utc_iso,mono_elapsed_s,sim_time_raw,rpm_cockpit__val,rpm_cockpit__status",
        "0,2026-11-28T15:00:00Z,0.0,10.0,2200.0,OK",
        "1,2026-11-28T15:00:01Z,0.5,15.0,2200.0,OK",
        "2,2026-11-28T15:00:01Z,0.2,15.25,2200.0,OK",
    ]
    sdir = _write_custom_session(tmp_path, "jump_and_host", lines)
    rep = assess_session_integrity(sdir, jump_threshold_s=1.0)
    assert rep.clock_events[1].event_type == ClockEventType.CLOCK_JUMP
    assert "nonmonotonic_host_elapsed_s" in rep.host_clock_issues
    assert rep.task_eligibility["thermal_baseline_training"] is False

    with pytest.raises(ValueError):
        assess_session_integrity(sdir, stall_threshold_s=0.0)