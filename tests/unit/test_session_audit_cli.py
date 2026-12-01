"""Unit tests for the read-only offline session audit CLI."""

import hashlib
import json
import os
from pathlib import Path

from pistonsense.integrity import build_pilot_freeze_fixture_session
from pistonsense.pipeline.cli import main as cli_main


def _session_hashes(sdir: Path) -> dict[str, str]:
    return {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(sdir.iterdir())
        if p.is_file()
    }


def _make_valid_session(base: Path, folder_name: str, session_id: str) -> Path:
    sdir = base / folder_name
    sdir.mkdir(parents=True, exist_ok=True)
    csv_path = sdir / "raw_telemetry.csv"
    csv_text = (
        "sample_idx,mono_elapsed_s,sim_time_raw,oat_degc__val,map_inhg__val,rpm_cockpit__val,cht_cockpit__val\n"
        "0,0.0,10.0,15.0,28.0,2200.0,105.0\n"
        "1,0.5,10.5,15.0,28.0,2200.0,106.0\n"
    )
    csv_path.write_text(csv_text, encoding="utf-8")
    manifest = {
        "session_id": session_id,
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


def test_audit_cli_writes_digests_without_mutating_session(tmp_path: Path, capsys) -> None:
    sdir = build_pilot_freeze_fixture_session(tmp_path)
    before_hashes = _session_hashes(sdir)
    out_dir = tmp_path / "audit_out"

    rc = cli_main([str(sdir), "--replay-mode", "causal", "--stall-threshold-s", "1.0", "--out-dir", str(out_dir)])
    assert rc == 0
    assert _session_hashes(sdir) == before_hashes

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

    # Allows overwrite when --overwrite is specified
    rc_ow = cli_main(
        [str(sdir), "--replay-mode", "causal", "--stall-threshold-s", "1.0", "--out-dir", str(out_dir), "--overwrite"]
    )
    assert rc_ow == 0
    assert _session_hashes(sdir) == before_hashes


def test_cli_protects_failed_session_and_rejects_collisions_and_reserved_names(tmp_path: Path) -> None:
    # Failed session with malformed manifest JSON
    failed_sdir = tmp_path / "malformed_sess"
    failed_sdir.mkdir()
    (failed_sdir / "manifest.json").write_text("{not valid json", encoding="utf-8")
    before_failed = _session_hashes(failed_sdir)

    # Output inside failed session must be rejected even though auditing failed_sdir failed
    rc_failed_inside = cli_main([str(failed_sdir), "--out-dir", str(failed_sdir / "out_inside")])
    assert rc_failed_inside == 2
    assert _session_hashes(failed_sdir) == before_failed

    # Duplicate session_id across two different directories rejected even with --overwrite
    s_a = _make_valid_session(tmp_path, "dir_a", "dup_sess")
    s_b = _make_valid_session(tmp_path, "dir_b", "dup_sess")
    rc_dup_id = cli_main([str(s_a), str(s_b), "--out-dir", str(tmp_path / "out_dup"), "--overwrite"])
    assert rc_dup_id == 2

    # Case-insensitive destination collision rejected
    s_lower = _make_valid_session(tmp_path, "dir_low", "flight_01")
    s_upper = _make_valid_session(tmp_path, "dir_up", "FLIGHT_01")
    rc_case = cli_main([str(s_lower), str(s_upper), "--out-dir", str(tmp_path / "out_case")])
    assert rc_case == 2

    # Windows reserved device name rejected
    s_nul = _make_valid_session(tmp_path, "dir_nul", "NUL")
    rc_nul = cli_main([str(s_nul), "--out-dir", str(tmp_path / "out_nul")])
    assert rc_nul == 2


def test_cli_rejects_output_inside_session_unsafe_id_nan_and_batch_error(tmp_path: Path, capsys) -> None:
    sdir = build_pilot_freeze_fixture_session(tmp_path)
    before_hashes = _session_hashes(sdir)

    rc_inside = cli_main([str(sdir), "--out-dir", str(sdir / "nested_out")])
    assert rc_inside == 2
    assert _session_hashes(sdir) == before_hashes

    rc_nan = cli_main([str(sdir), "--stall-threshold-s", "nan"])
    assert rc_nan == 2

    bad_sdir = tmp_path / "bad_sid_sess"
    bad_sdir.mkdir()
    (bad_sdir / "manifest.json").write_text(
        json.dumps({"session_id": "../escape", "provenance_category": "SIMULATED_NATIVE_XPLANE12"}),
        encoding="utf-8",
    )
    (bad_sdir / "raw_telemetry.csv").write_text("sample_idx,mono_elapsed_s,sim_time_raw\n0,0.0,1.0\n", encoding="utf-8")
    rc_bad_sid = cli_main([str(bad_sdir), "--out-dir", str(tmp_path / "safe_out")])
    assert rc_bad_sid == 2

    missing_sdir = tmp_path / "does_not_exist"
    capsys.readouterr()
    rc_batch = cli_main([str(missing_sdir), str(sdir)])
    assert rc_batch == 1
    out_batch = json.loads(capsys.readouterr().out)
    assert len(out_batch["sessions"]) == 1
    assert len(out_batch["errors"]) == 1


def test_cli_symlink_destination_rejected_when_supported(tmp_path: Path) -> None:
    sdir = _make_valid_session(tmp_path, "sym_src", "sym_sess_01")
    before_hashes = _session_hashes(sdir)
    out_dir = tmp_path / "sym_out"
    target_dir = out_dir / "sym_sess_01"
    target_dir.mkdir(parents=True, exist_ok=True)
    link_target = target_dir / "gcs_digest.json"
    decoy = sdir / "raw_telemetry.csv"

    try:
        os.symlink(decoy, link_target)
    except (OSError, NotImplementedError) as exc:
        # On Windows without symlink privilege, verify behavior gracefully or skip explicitly
        assert isinstance(exc, (OSError, NotImplementedError))
        return

    rc = cli_main([str(sdir), "--out-dir", str(out_dir), "--overwrite"])
    assert rc == 2
    assert _session_hashes(sdir) == before_hashes