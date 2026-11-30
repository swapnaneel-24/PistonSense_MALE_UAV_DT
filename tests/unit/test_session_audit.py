"""Unit tests for the read-only offline session audit orchestrator."""

from pathlib import Path

from pistonsense.integrity import build_pilot_freeze_fixture_session
from pistonsense.pipeline import run_offline_session_audit


def test_offline_session_audit_on_freeze_fixture(tmp_path: Path) -> None:
    sdir = build_pilot_freeze_fixture_session(tmp_path)
    bundle = run_offline_session_audit(sdir, replay_mode="causal", stall_threshold_s=1.0)

    assert bundle.report.session_id == "xp12_freeze_fixture"
    assert bundle.edge_summary.session_id == "xp12_freeze_fixture"
    assert bundle.gcs_digest.session_id == "xp12_freeze_fixture"
    assert bundle.gcs_digest.observational_only is True
    assert bundle.gcs_digest.physical_engine_validated is False
    assert "# GCS Observational Digest — `xp12_freeze_fixture`" in bundle.markdown_report