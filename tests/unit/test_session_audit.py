"""Unit tests for the read-only offline session audit orchestrator."""

from pathlib import Path

from pistonsense.contracts import CanonicalMeasurement, ProvenanceCategory, QualityStatus, TimestampBundle
from pistonsense.edge import EdgeHealthState
from pistonsense.integrity import build_pilot_freeze_fixture_session
from pistonsense.pipeline import run_offline_session_audit
from pistonsense.pipeline.session_audit import _select_context_observation
from collections import deque


def test_offline_session_audit_on_freeze_fixture(tmp_path: Path) -> None:
    sdir = build_pilot_freeze_fixture_session(tmp_path)
    bundle = run_offline_session_audit(sdir, replay_mode="causal", stall_threshold_s=1.0)

    assert bundle.report.session_id == "xp12_freeze_fixture"
    assert bundle.edge_summary.session_id == "xp12_freeze_fixture"
    assert bundle.gcs_digest.session_id == "xp12_freeze_fixture"
    assert bundle.gcs_digest.observational_only is True
    assert bundle.gcs_digest.physical_engine_validated is False
    assert bundle.edge_summary.state == EdgeHealthState.INSUFFICIENT_DATA
    assert "# GCS Observational Digest — `xp12_freeze_fixture`" in bundle.markdown_report


def test_context_selection_respects_availability_and_does_not_skip_invalid() -> None:
    hist: deque[CanonicalMeasurement] = deque(maxlen=10)
    hist.append(
        CanonicalMeasurement(
            signal_id="oat_deg_c",
            value=15.0,
            unit="deg_C",
            provenance=ProvenanceCategory.EMULATED,
            quality=QualityStatus.VALID,
            timestamps=TimestampBundle(source_time_s=10.0, available_time_s=10.0),
            source_id="emu",
            session_id="s1",
        )
    )
    # Newer observation at t=10.5 is INVALID; lookup at t=11.0 must return the latest observation (10.5), not jump back to 10.0
    hist.append(
        CanonicalMeasurement(
            signal_id="oat_deg_c",
            value=None,
            unit="deg_C",
            provenance=ProvenanceCategory.EMULATED,
            quality=QualityStatus.INVALID,
            timestamps=TimestampBundle(source_time_s=10.5, available_time_s=10.5),
            source_id="emu",
            session_id="s1",
        )
    )
    # Observation available only at t=12.0 must not be visible at t=11.0
    hist.append(
        CanonicalMeasurement(
            signal_id="oat_deg_c",
            value=20.0,
            unit="deg_C",
            provenance=ProvenanceCategory.EMULATED,
            quality=QualityStatus.VALID,
            timestamps=TimestampBundle(source_time_s=11.0, available_time_s=12.0),
            source_id="emu",
            session_id="s1",
        )
    )

    picked = _select_context_observation({}, set(), {"oat_deg_c": hist}, "oat_deg_c", 11.0)
    assert picked is not None
    assert picked.timestamps.source_time_s == 10.5
    assert picked.quality == QualityStatus.INVALID