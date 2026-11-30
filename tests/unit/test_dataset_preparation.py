"""Unit tests for B-06 offline dataset preparation, lineage grouping, and causal windowing."""

from pathlib import Path

import pytest

from pistonsense.contracts import (
    CanonicalMeasurement,
    ProvenanceCategory,
    QualityStatus,
    TimestampBundle,
)
from pistonsense.dataset import (
    SessionCandidate,
    build_causal_windows,
    partition_sessions_by_lineage,
    select_eligible_sessions,
)
from pistonsense.integrity import (
    ClockEvent,
    ClockEventType,
    SessionIntegrityReport,
    TimeInterval,
    assess_session_integrity,
    build_pilot_freeze_fixture_session,
)


def test_select_eligible_sessions_rejects_fixture_and_stalled_session(tmp_path: Path) -> None:
    sdir = build_pilot_freeze_fixture_session(tmp_path)
    rep = assess_session_integrity(sdir, stall_threshold_s=1.0)
    cand = SessionCandidate(session_id=rep.session_id, lineage_id="lin_fixture", report=rep)

    eligible, rejected = select_eligible_sessions([cand], task="thermal_baseline_training")
    assert eligible == []
    assert len(rejected) == 1
    assert rejected[0][0] == "xp12_freeze_fixture"

    false_elig_empty_reasons = SessionIntegrityReport(
        session_id="sess_bad",
        source_id="xp12",
        provenance_category="SIMULATED_NATIVE_XPLANE12",
        observational_only=True,
        physical_engine_validated=False,
        row_count=2,
        actual_host_duration_s=0.5,
        effective_cadence_hz=4.0,
        source_time_start_s=0.0,
        source_time_end_s=0.5,
        checksum_status={"raw_telemetry_csv": True},
        host_clock_issues=[],
        clock_events=[],
        channel_summaries={},
        intervals=[],
        task_eligibility={"thermal_baseline_training": False},
        rejection_reasons={"thermal_baseline_training": []},
    )
    elig2, rej2 = select_eligible_sessions(
        [SessionCandidate(session_id="sess_bad", lineage_id="lin_b", report=false_elig_empty_reasons)],
        task="thermal_baseline_training",
    )
    assert elig2 == []
    assert len(rej2) == 1


def test_lineage_grouping_keeps_same_lineage_together_and_windows_causal() -> None:
    good_rep_1 = SessionIntegrityReport(
        session_id="sess_a1",
        source_id="xp12",
        provenance_category="SIMULATED_NATIVE_XPLANE12",
        observational_only=True,
        physical_engine_validated=False,
        row_count=4,
        actual_host_duration_s=1.5,
        effective_cadence_hz=2.0,
        source_time_start_s=0.0,
        source_time_end_s=1.5,
        checksum_status={"raw_telemetry_csv": True},
        host_clock_issues=[],
        clock_events=[ClockEvent(0, ClockEventType.NORMAL, 0.0, 0.0)],
        channel_summaries={"engine_rpm [rpm]": {"signal_id": "engine_rpm", "valid": 4, "min": 2200.0, "max": 2400.0}},
        intervals=[TimeInterval(0.0, 1.5, True, "nominal_progression", 4)],
        task_eligibility={"thermal_baseline_training": True},
        configuration_id="xp12_rotax914f_surrogate_v1",
        rejection_reasons={"thermal_baseline_training": []},
    )
    good_rep_2 = SessionIntegrityReport(
        session_id="sess_a2",
        source_id="xp12",
        provenance_category="SIMULATED_NATIVE_XPLANE12",
        observational_only=True,
        physical_engine_validated=False,
        row_count=4,
        actual_host_duration_s=1.5,
        effective_cadence_hz=2.0,
        source_time_start_s=2.0,
        source_time_end_s=3.5,
        checksum_status={"raw_telemetry_csv": True},
        host_clock_issues=[],
        clock_events=[ClockEvent(0, ClockEventType.NORMAL, 0.0, 2.0)],
        channel_summaries={"engine_rpm [rpm]": {"signal_id": "engine_rpm", "valid": 4, "min": 2200.0, "max": 2400.0}},
        intervals=[TimeInterval(0.0, 1.5, True, "nominal_progression", 4)],
        task_eligibility={"thermal_baseline_training": True},
        configuration_id="xp12_rotax914f_surrogate_v1",
        rejection_reasons={"thermal_baseline_training": []},
    )

    c1 = SessionCandidate(session_id="sess_a1", lineage_id="shared_lineage", report=good_rep_1)
    c2 = SessionCandidate(session_id="sess_a2", lineage_id="shared_lineage", report=good_rep_2)
    elig, _ = select_eligible_sessions([c1, c2], task="thermal_baseline_training")
    assert len(elig) == 2

    part = partition_sessions_by_lineage(elig, seed=7)
    all_ids_in_splits = [
        {x.session_id for x in part.train},
        {x.session_id for x in part.validation},
        {x.session_id for x in part.test},
    ]
    assert sum(1 for s in all_ids_in_splits if len(s) > 0) == 1

    # Duplicate session under conflicting lineage must be rejected
    c1_conflict = SessionCandidate(session_id="sess_a1", lineage_id="other_lineage", report=good_rep_1)
    with pytest.raises(ValueError):
        partition_sessions_by_lineage([c1, c1_conflict], seed=7)

    obs = [
        CanonicalMeasurement(
            signal_id="cht_deg_c",
            value=185.0,
            unit="deg_C",
            provenance=ProvenanceCategory.NATIVE,
            quality=QualityStatus.VALID,
            timestamps=TimestampBundle(source_time_s=0.0, available_time_s=0.0),
            source_id="xp12",
            session_id="sess_a1",
        ),
        CanonicalMeasurement(
            signal_id="cht_deg_c",
            value=None,
            unit="deg_C",
            provenance=ProvenanceCategory.NATIVE,
            quality=QualityStatus.MISSING,
            timestamps=TimestampBundle(source_time_s=1.0, available_time_s=1.0),
            source_id="xp12",
            session_id="sess_a1",
        ),
    ]
    wins = build_causal_windows("sess_a1", obs, window_duration_s=1.0, step_s=1.0)
    assert len(wins) == 1
    assert wins[0].valid_count_by_signal.get("cht_deg_c") == 1
    assert wins[0].non_valid_count_by_signal.get("cht_deg_c") == 1
    assert wins[0].measurements[1].value is None