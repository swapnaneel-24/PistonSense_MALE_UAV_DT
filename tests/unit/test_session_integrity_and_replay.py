"""Tests for B-04 session integrity, clock/quality checks, fixtures, and deterministic replay."""

import hashlib
import json
from pathlib import Path

import pytest

from pistonsense.contracts import QualityStatus
from pistonsense.integrity import (
    ClockEventType,
    SessionReplayEngine,
    assess_session_integrity,
    build_pilot_freeze_fixture_session,
)


def _write_custom_session(tmp_path: Path, name: str, csv_lines: list[str]) -> Path:
    sdir = tmp_path / name
    sdir.mkdir()
    csv_path = sdir / "raw_telemetry.csv"
    csv_path.write_text("\n".join(csv_lines) + "\n", encoding="utf-8")
    manifest = {
        "session_id": name,
        "observational_only": True,
        "physical_engine_validated": False,
        "provenance_category": "SIMULATED_NATIVE_XPLANE12",
        "artifacts": {
            "raw_telemetry_csv": {
                "path": "raw_telemetry.csv",
                "sha256": hashlib.sha256(csv_path.read_bytes()).hexdigest(),
            }
        },
    }
    (sdir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return sdir


def test_pilot_freeze_fixture_detects_sustained_stall_and_eligibility(tmp_path: Path) -> None:
    sdir = build_pilot_freeze_fixture_session(tmp_path)
    report = assess_session_integrity(sdir, stall_threshold_s=1.0)

    assert report.checksum_status["raw_telemetry_csv"] is True
    assert report.task_eligibility["replay_testing"] is True
    assert report.task_eligibility["thermal_baseline_training"] is False
    assert report.task_eligibility["mechanical_dsp_training"] is False
    assert "sustained_source_clock_stall_detected" in report.rejection_reasons["thermal_baseline_training"]
    assert any(ev.event_type == ClockEventType.SUSTAINED_STALL for ev in report.clock_events)
    assert any(not iv.usable and iv.reason == "sustained_source_clock_stall" for iv in report.intervals)


def test_single_repeat_vs_recovery_vs_reset_and_missing_clock(tmp_path: Path) -> None:
    lines = [
        "sample_idx,recv_utc_iso,mono_elapsed_s,sim_time_raw,rpm_cockpit__val,rpm_cockpit__status",
        "0,2026-11-28T15:00:00Z,0.0,10.0,2200.0,OK",
        "1,2026-11-28T15:00:00Z,0.25,10.0,2210.0,OK",
        "2,2026-11-28T15:00:01Z,0.50,10.5,2220.0,OK",
        "3,2026-11-28T15:00:01Z,0.75,8.0,2220.0,OK",
        "4,2026-11-28T15:00:02Z,1.00,,2220.0,OK",
    ]
    sdir = _write_custom_session(tmp_path, "clock_cases", lines)
    report = assess_session_integrity(sdir, stall_threshold_s=1.5)

    assert report.clock_events[1].event_type == ClockEventType.SINGLE_REPEAT
    assert report.clock_events[2].event_type == ClockEventType.NORMAL
    assert report.clock_events[3].event_type == ClockEventType.CLOCK_RESET
    assert report.clock_events[4].event_type == ClockEventType.MISSING_SOURCE_CLOCK


def test_stall_then_recovery_and_checksum_failure(tmp_path: Path) -> None:
    lines = [
        "sample_idx,recv_utc_iso,mono_elapsed_s,sim_time_raw,rpm_cockpit__val,rpm_cockpit__status",
        "0,2026-11-28T15:00:00Z,0.0,50.0,1800.0,OK",
        "1,2026-11-28T15:00:01Z,1.0,50.0,1800.0,OK",
        "2,2026-11-28T15:00:02Z,2.6,50.0,1800.0,OK",
        "3,2026-11-28T15:00:02Z,2.85,50.25,1850.0,OK",
    ]
    sdir = _write_custom_session(tmp_path, "stall_recover", lines)
    rep_ok = assess_session_integrity(sdir, stall_threshold_s=1.5)
    assert rep_ok.clock_events[2].event_type == ClockEventType.SUSTAINED_STALL
    assert rep_ok.clock_events[3].event_type == ClockEventType.RECOVERY

    (sdir / "raw_telemetry.csv").write_text(
        (sdir / "raw_telemetry.csv").read_text(encoding="utf-8") + "# tampered\n",
        encoding="utf-8",
    )
    rep_bad = assess_session_integrity(sdir, stall_threshold_s=1.5)
    assert rep_bad.checksum_status["raw_telemetry_csv"] is False
    assert rep_bad.task_eligibility["replay_testing"] is False


def test_deterministic_replay_preserves_missing_and_order(tmp_path: Path) -> None:
    lines = [
        "sample_idx,recv_utc_iso,mono_elapsed_s,sim_time_raw,oil_press_psi__val,oil_press_psi__status,oat_degc__val,oat_degc__status",
        "0,2026-11-28T15:00:00Z,0.0,1.0,,NULL_VALUE,15.0,OK",
        "1,2026-11-28T15:00:00Z,0.25,1.25,40.0,OK,15.0,OK",
    ]
    sdir = _write_custom_session(tmp_path, "replay_order", lines)
    engine = SessionReplayEngine(sdir)
    frames_a = list(engine.frames())
    frames_b = list(engine.frames())

    assert [f.frame_index for f in frames_a] == [0, 1]
    assert [f.frame_index for f in frames_b] == [0, 1]

    oil_m = [m for m in frames_a[0].measurements if m.signal_id == "oil_pressure_kpa"][0]
    assert oil_m.quality == QualityStatus.MISSING
    assert oil_m.value is None

    with pytest.raises(ValueError):
        assess_session_integrity(sdir, stall_threshold_s=0.0)