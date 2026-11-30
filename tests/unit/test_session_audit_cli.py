"""Unit tests for the read-only offline session audit CLI."""

import json
from pathlib import Path

from pistonsense.integrity import build_pilot_freeze_fixture_session
from pistonsense.pipeline.cli import main as cli_main


def test_audit_cli_writes_digests_without_mutating_session(tmp_path: Path, capsys) -> None:
    sdir = build_pilot_freeze_fixture_session(tmp_path)
    before_files = {p.name: p.read_bytes() for p in sdir.iterdir()}
    out_dir = tmp_path / "audit_out"

    rc = cli_main([str(sdir), "--replay-mode", "causal", "--stall-threshold-s", "1.0", "--out-dir", str(out_dir)])
    assert rc == 0

    after_files = {p.name: p.read_bytes() for p in sdir.iterdir()}
    assert before_files == after_files

    captured = capsys.readouterr().out
    payload = json.loads(captured)
    assert len(payload["sessions"]) == 1
    sess_obj = payload["sessions"][0]
    assert sess_obj["session_id"] == "xp12_freeze_fixture"
    assert sess_obj["observational_only"] is True
    assert sess_obj["physical_engine_validated"] is False

    md_file = out_dir / "xp12_freeze_fixture" / "gcs_digest.md"
    json_file = out_dir / "xp12_freeze_fixture" / "gcs_digest.json"
    assert md_file.is_file()
    assert json_file.is_file()