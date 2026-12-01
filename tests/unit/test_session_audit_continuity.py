"""Slice 2 regression tests for continuity segments, causal replay, history, and coverage accounting."""

import csv
import hashlib
import json
from pathlib import Path

import pytest

from pistonsense.contracts import CanonicalMeasurement, ProvenanceCategory, QualityStatus, TimestampBundle
from pistonsense.integrity import ClockEventType, SessionReplayEngine, build_pilot_freeze_fixture_session
from pistonsense.pipeline import run_offline_session_audit
from pistonsense.pipeline.session_audit import _select_context_observation
from collections import deque


def _write_session(tmp_path: Path, name: str, csv_text: str, *, session_id: str | None = None) -> Path:
    sdir = tmp_path / name
    sdir.mkdir(parents=True, exist_ok=True)
    csv_path = sdir / "raw_telemetry.csv"
    csv_path.write_text(csv_text, encoding="utf-8")
    manifest = {
        "session_id": session_id or name,
        "provenance_category": "SIMULATED_NATIVE_XPLANE12",
        "observational_only": True,
        "physical_engine_validated": False,
        "artifacts": {
            "raw_telemetry_csv": {
                "path": "raw_telemetry.csv",
                "sha256": hashlib.sha256(csv_path.read_bytes()).hexdigest(),
            }
        },
    }
    (sdir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return sdir


def test_causal_replay_stall_detection_and_prefix_invariance(tmp_path: Path) -> None:
    sdir = build_pilot_freeze_fixture_session(tmp_path)
    frames = list(SessionReplayEngine(sdir, replay_mode="causal", stall_threshold_s=1.0).frames())
    # Before 1.0s elapsed stall threshold is reached, repeat is SINGLE_REPEAT rather than SUSTAINED_STALL
    assert frames[6].clock_event == ClockEventType.SINGLE_REPEAT
    assert any(f.clock_event == ClockEventType.SUSTAINED_STALL for f in frames)

    # Prefix invariance: auditing a prefix of rows matches evaluating those same rows before extra rows are appended
    prefix_rows = (
        "sample_idx,mono_elapsed_s,sim_time_raw,oat_degc__val,map_inhg__val,rpm_cockpit__val,cht_cockpit__val\n"
        "0,0.0,10.0,15.0,28.0,2200.0,105.0\n"
        "1,0.5,10.5,15.0,28.0,2200.0,106.0\n"
    )
    extended_rows = prefix_rows + (
        "2,1.0,11.0,15.0,28.0,2200.0,107.0\n"
        "3,1.5,11.5,15.0,28.0,2200.0,108.0\n"
    )
    s_prefix = _write_session(tmp_path, "sess_prefix", prefix_rows, session_id="inv_test")
    s_ext = _write_session(tmp_path, "sess_ext", extended_rows, session_id="inv_test")

    b_prefix = run_offline_session_audit(s_prefix)
    b_ext = run_offline_session_audit(s_ext)
    assert b_prefix.coverage is not None and b_ext.coverage is not None
    assert b_prefix.coverage.input_frame_count == 2
    assert b_ext.coverage.input_frame_count >= b_prefix.coverage.input_frame_count
    assert b_ext.coverage.valid_residual_count >= b_prefix.coverage.valid_residual_count


def test_history_validation_discontinuities_and_coverage_accounting(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        run_offline_session_audit(tmp_path, max_history_horizon_s=-1.0)
    with pytest.raises(ValueError):
        run_offline_session_audit(tmp_path, max_history_items=True)  # type: ignore[arg-type]

    # Newer INVALID observation must not be skipped over in favor of older VALID
    q: deque[CanonicalMeasurement] = deque(maxlen=5)
    q.append(
        CanonicalMeasurement(
            signal_id="engine_rpm",
            value=2100.0,
            unit="rpm",
            provenance=ProvenanceCategory.EMULATED,
            quality=QualityStatus.VALID,
            timestamps=TimestampBundle(source_time_s=1.0),
            source_id="emu",
            session_id="s1",
        )
    )
    q.append(
        CanonicalMeasurement(
            signal_id="engine_rpm",
            value=None,
            unit="rpm",
            provenance=ProvenanceCategory.EMULATED,
            quality=QualityStatus.INVALID,
            timestamps=TimestampBundle(source_time_s=2.0),
            source_id="emu",
            session_id="s1",
        )
    )
    picked = _select_context_observation({}, set(), {"engine_rpm": q}, "engine_rpm", 2.5)
    assert picked is not None and picked.quality == QualityStatus.INVALID

    # Clock jump + missing source clock accounted in skipped_frame_count
    csv_text = (
        "sample_idx,mono_elapsed_s,sim_time_raw,oat_degc__val,map_inhg__val,rpm_cockpit__val,cht_cockpit__val\n"
        "0,0.0,10.0,15.0,28.0,2200.0,105.0\n"
        "1,0.5,25.0,15.0,28.0,2200.0,105.0\n"
        "2,1.0,,15.0,28.0,2200.0,105.0\n"
    )
    sdir = _write_session(tmp_path, "disc_sess", csv_text)
    bundle = run_offline_session_audit(sdir, jump_threshold_s=1.0)
    cov = bundle.coverage
    assert cov is not None
    assert cov.input_frame_count == 3
    assert cov.evaluated_frame_count + cov.skipped_frame_count == cov.input_frame_count
    assert cov.skipped_frame_count >= 1