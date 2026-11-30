"""Unit tests for Domain D GCS observational digest builder."""

import pytest

from pistonsense.edge import (
    EdgeAdvisoryEvidence,
    EdgeAssessmentApplicability,
    EdgeDataQuality,
    EdgeHealthState,
    EdgeHealthSummary,
    EdgeMechanicalStatus,
)
from pistonsense.gcs import build_gcs_session_digest, render_gcs_digest_markdown
from pistonsense.integrity import SessionIntegrityReport


def test_gcs_digest_rollup_and_markdown_rendering() -> None:
    rep = SessionIntegrityReport(
        session_id="gcs_sess_01",
        source_id="xp12",
        provenance_category="SIMULATED_NATIVE_XPLANE12",
        observational_only=True,
        physical_engine_validated=False,
        row_count=20,
        actual_host_duration_s=5.0,
        effective_cadence_hz=4.0,
        source_time_start_s=10.0,
        source_time_end_s=15.0,
        checksum_status={"raw_telemetry_csv": True},
        host_clock_issues=[],
        clock_events=[],
        channel_summaries={},
        intervals=[],
        task_eligibility={"replay_testing": True, "thermal_baseline_training": False},
        configuration_id="xp12_rotax914f_surrogate_v1",
        rejection_reasons={"thermal_baseline_training": ["insufficient_active_engine_rpm_evidence"]},
    )
    w1 = EdgeHealthSummary(
        session_id="gcs_sess_01",
        state=EdgeHealthState.NOMINAL,
        data_quality=EdgeDataQuality.NOMINAL,
        advisory_evidence=EdgeAdvisoryEvidence.NONE,
        assessment_applicability=EdgeAssessmentApplicability.LIMITED_EXPERIMENTAL,
        mechanical_status=EdgeMechanicalStatus.VALID_OBSERVED,
        observational_only=True,
        physical_engine_validated=False,
        valid_residual_count=3,
        non_valid_residual_count=0,
        max_abs_residual_deg_c=4.2,
        consecutive_residual_exceedances=0,
        rms_value=1.5,
        crest_factor_value=2.1,
        reasons=("within_advisory_thresholds_uncalibrated",),
    )
    w2 = EdgeHealthSummary(
        session_id="gcs_sess_01",
        state=EdgeHealthState.DEGRADED_QUALITY,
        data_quality=EdgeDataQuality.DEGRADED,
        advisory_evidence=EdgeAdvisoryEvidence.NONE,
        assessment_applicability=EdgeAssessmentApplicability.INSUFFICIENT,
        mechanical_status=EdgeMechanicalStatus.NOT_PROVIDED,
        observational_only=True,
        physical_engine_validated=False,
        valid_residual_count=1,
        non_valid_residual_count=2,
        max_abs_residual_deg_c=6.0,
        consecutive_residual_exceedances=0,
        rms_value=None,
        crest_factor_value=None,
        reasons=("non_valid_thermal_fraction_exceeded:0.667",),
    )

    digest = build_gcs_session_digest(report=rep, edge_summaries=[w1, w2])
    assert digest.window_count == 2
    assert digest.total_valid_residuals == 4
    assert digest.total_non_valid_residuals == 2
    assert digest.peak_abs_residual_deg_c == 6.0
    assert digest.peak_crest_factor == 2.1
    assert digest.observational_only is True
    assert digest.physical_engine_validated is False

    md = render_gcs_digest_markdown(digest)
    assert "# GCS Observational Digest — `gcs_sess_01`" in md
    assert "- **Physical Engine Validated:** `False`" in md

    mismatch_w = EdgeHealthSummary(
        session_id="other_sess",
        state=EdgeHealthState.NOMINAL,
        data_quality=EdgeDataQuality.NOMINAL,
        advisory_evidence=EdgeAdvisoryEvidence.NONE,
        assessment_applicability=EdgeAssessmentApplicability.LIMITED_EXPERIMENTAL,
        mechanical_status=EdgeMechanicalStatus.NOT_PROVIDED,
        observational_only=True,
        physical_engine_validated=False,
        valid_residual_count=1,
        non_valid_residual_count=0,
        max_abs_residual_deg_c=1.0,
        consecutive_residual_exceedances=0,
        rms_value=None,
        crest_factor_value=None,
        reasons=(),
    )
    with pytest.raises(ValueError):
        build_gcs_session_digest(report=rep, edge_summaries=[mismatch_w])