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
    assert payload["errors"] == []
    sess_obj = payload["sessions"][0]
    assert sess_obj["session_id"] == "xp12_freeze_fixture"
    assert sess_obj["observational_only"] is True
    assert sess_obj["physical_engine_validated"] is False

    md_file = out_dir / "xp12_freeze_fixture" / "gcs_digest.md"
    json_file = out_dir / "xp12_freeze_fixture" / "gcs_digest.json"
    assert md_file.is_file()
    assert json_file.is_file()

    # Refuses overwrite without --overwrite
    rc_dup = cli_main([str(sdir), "--replay-mode", "causal", "--stall-threshold-s", "1.0", "--out-dir", str(out_dir)])
    assert rc_dup == 2


def test_cli_rejects_output_inside_session_unsafe_id_nan_and_batch_error(tmp_path: Path, capsys) -> None:
    sdir = build_pilot_freeze_fixture_session(tmp_path)
    before_files = {p.name: p.read_bytes() for p in sdir.iterdir()}

    # Output inside source session rejected
    rc_inside = cli_main([str(sdir), "--out-dir", str(sdir / "nested_out")])
    assert rc_inside == 2
    assert {p.name: p.read_bytes() for p in sdir.iterdir()} == before_files

    # Non-finite threshold rejected
    rc_nan = cli_main([str(sdir), "--stall-threshold-s", "nan"])
    assert rc_nan == 2

    # Unsafe session_id in manifest rejected during output path validation
    bad_sdir = tmp_path / "bad_sid_sess"
    bad_sdir.mkdir()
    (bad_sdir / "manifest.json").write_text(
        json.dumps({"session_id": "../escape", "provenance_category": "SIMULATED_NATIVE_XPLANE12"}),
        encoding="utf-8",
    )
    (bad_sdir / "raw_telemetry.csv").write_text("sample_idx,mono_elapsed_s,sim_time_raw\n0,0.0,1.0\n", encoding="utf-8")
    rc_bad_sid = cli_main([str(bad_sdir), "--out-dir", str(tmp_path / "safe_out")])
    assert rc_bad_sid == 2

    # Batch continues past a missing session and returns exit code 1
    missing_sdir = tmp_path / "does_not_exist"
    capsys.readouterr()
    rc_batch = cli_main([str(missing_sdir), str(sdir)])
    assert rc_batch == 1
    out_batch = json.loads(capsys.readouterr().out)
    assert len(out_batch["sessions"]) == 1
    assert len(out_batch["errors"]) == 1