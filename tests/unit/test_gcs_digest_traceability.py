"""Slice 4 regression tests for Edge evidence separation and GCS digest traceability."""

from pathlib import Path

from pistonsense.edge import (
    EdgeAdvisoryConfig,
    EdgeAdvisoryEvidence,
    EdgeAssessmentApplicability,
    EdgeDataQuality,
    EdgeHealthState,
    evaluate_edge_health_window,
)
from pistonsense.gcs import build_gcs_session_digest, render_gcs_digest_markdown
from pistonsense.integrity import assess_session_integrity, build_pilot_freeze_fixture_session
from pistonsense.pipeline import run_offline_session_audit


def test_edge_evidence_separation_and_gcs_digest_traceability(tmp_path: Path) -> None:
    sdir = build_pilot_freeze_fixture_session(tmp_path)
    report = assess_session_integrity(sdir, stall_threshold_s=1.0)

    empty_edge = evaluate_edge_health_window(session_id=report.session_id, thermal_points=[])
    assert empty_edge.state == EdgeHealthState.INSUFFICIENT_DATA
    assert empty_edge.assessment_applicability == EdgeAssessmentApplicability.INSUFFICIENT

    mech_edge = evaluate_edge_health_window(
        session_id=report.session_id,
        thermal_points=[],
        waveform_samples=[10.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        config=EdgeAdvisoryConfig(crest_factor_warn_threshold=2.0),
    )
    assert mech_edge.advisory_evidence == EdgeAdvisoryEvidence.ELEVATED
    assert mech_edge.data_quality == EdgeDataQuality.INSUFFICIENT

    digest = build_gcs_session_digest(report=report, edge_summaries=[empty_edge, mech_edge])
    assert digest.observational_only is True
    assert digest.physical_engine_validated is False
    assert digest.window_count == 2
    assert len(digest.window_statuses) == 2
    assert digest.advisory_evidence_counts[EdgeAdvisoryEvidence.ELEVATED.value] == 1
    assert digest.data_quality_counts[EdgeDataQuality.INSUFFICIENT.value] == 2
    assert len(digest.integrity_event_counts) > 0

    md = render_gcs_digest_markdown(digest)
    assert digest.session_id in md
    assert "Physical Engine Validated:** `False`" in md
    assert "Advisory Evidence" in md

    bundle = run_offline_session_audit(sdir, replay_mode="causal", stall_threshold_s=1.0)
    assert bundle.gcs_digest.observational_only is True
    assert bundle.gcs_digest.physical_engine_validated is False
