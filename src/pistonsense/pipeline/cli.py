"""Read-only CLI for running offline session audits across one or more session folders."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Sequence

from pistonsense.edge import EdgeAdvisoryConfig
from pistonsense.pipeline.session_audit import SessionAuditBundle, run_offline_session_audit

_SAFE_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


def _validate_positive_finite(name: str, val: float) -> float:
    if (
        isinstance(val, bool)
        or not isinstance(val, (int, float))
        or not math.isfinite(float(val))
        or float(val) <= 0.0
    ):
        raise ValueError(f"{name} must be a positive finite number, got {val!r}")
    return float(val)


def _validate_safe_session_id(session_id: str) -> str:
    if not isinstance(session_id, str) or not session_id:
        raise ValueError(f"Unsafe or invalid session_id for output directory: {session_id!r}")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in session_id):
        raise ValueError(f"Control characters not permitted in session_id: {session_id!r}")
    if "/" in session_id or "\\" in session_id or session_id in {".", ".."} or session_id.endswith("."):
        raise ValueError(f"Unsafe path component in session_id: {session_id!r}")
    if not _SAFE_SESSION_ID_RE.fullmatch(session_id):
        raise ValueError(f"Unsafe or invalid session_id for output directory: {session_id!r}")
    stem = session_id.split(".", 1)[0].upper()
    if stem in _WINDOWS_RESERVED_NAMES:
        raise ValueError(f"Windows reserved device name not permitted as session_id: {session_id!r}")
    return session_id


def _is_reparse_or_symlink(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        st = os.lstat(path)
        reparse_attr = getattr(stat_mod := __import__("stat"), "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
        return bool(getattr(st, "st_file_attributes", 0) & reparse_attr)
    except OSError:
        return False


def _is_same_or_descendant(candidate: Path, ancestor: Path) -> bool:
    cand_r = candidate.resolve(strict=False)
    anc_r = ancestor.resolve(strict=False)
    return cand_r == anc_r or anc_r in cand_r.parents


def _validate_destination_file(
    dest_file: Path,
    *,
    resolved_inputs: Sequence[Path],
    overwrite: bool,
) -> None:
    if _is_reparse_or_symlink(dest_file):
        raise ValueError(f"Refusing symlink or reparse-point output destination: {dest_file}")
    resolved_dest = dest_file.resolve(strict=False)
    for inp in resolved_inputs:
        if _is_same_or_descendant(resolved_dest, inp):
            raise ValueError(f"Output destination '{resolved_dest}' aliases input session '{inp}'")
    if dest_file.exists() and not overwrite:
        raise FileExistsError(f"Refusing to overwrite existing output file '{dest_file}' without --overwrite")


def _validate_output_paths(
    *,
    out_dir: Path,
    all_input_dirs: Sequence[Path],
    session_ids: Sequence[str],
    overwrite: bool,
) -> dict[str, Path]:
    if _is_reparse_or_symlink(out_dir):
        raise ValueError(f"Refusing symlink or reparse-point --out-dir: {out_dir}")
    if out_dir.exists() and not out_dir.is_dir():
        raise ValueError(f"--out-dir exists and is not a directory: {out_dir}")

    resolved_inputs = [s.resolve(strict=False) for s in all_input_dirs]
    for inp in resolved_inputs:
        if _is_same_or_descendant(out_dir, inp):
            raise ValueError(f"--out-dir '{out_dir}' cannot be equal to or inside input session '{inp}'")

    per_session_targets: dict[str, Path] = {}
    out_root_resolved = out_dir.resolve(strict=False)
    seen_ids_lower: set[str] = set()
    seen_targets_lower: set[str] = set()

    for sid in session_ids:
        safe_sid = _validate_safe_session_id(sid)
        sid_key = safe_sid.lower()
        if sid_key in seen_ids_lower:
            raise ValueError(f"Duplicate or case-colliding session_id in batch: {safe_sid!r}")
        seen_ids_lower.add(sid_key)

        candidate_dir = out_dir / safe_sid
        if _is_reparse_or_symlink(candidate_dir):
            raise ValueError(f"Refusing symlink or reparse-point session output dir: {candidate_dir}")
        target_dir = candidate_dir.resolve(strict=False)
        if target_dir == out_root_resolved or out_root_resolved not in target_dir.parents:
            raise ValueError(f"Resolved output path '{target_dir}' escapes --out-dir '{out_root_resolved}'")
        for inp in resolved_inputs:
            if _is_same_or_descendant(target_dir, inp):
                raise ValueError(
                    f"Per-session output path '{target_dir}' cannot be equal to or inside input session '{inp}'"
                )

        target_key = str(target_dir).lower()
        if target_key in seen_targets_lower:
            raise ValueError(f"Duplicate or case-colliding output destination: {target_dir}")
        seen_targets_lower.add(target_key)

        for fname in ("gcs_digest.md", "gcs_digest.json"):
            _validate_destination_file(target_dir / fname, resolved_inputs=resolved_inputs, overwrite=overwrite)

        per_session_targets[sid] = target_dir

    return per_session_targets


def _atomic_write_text(dest_path: Path, content: str) -> None:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".part", dir=str(dest_path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, dest_path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def _bundle_to_dict(bundle: SessionAuditBundle) -> dict[str, object]:
    return {
        "session_id": bundle.gcs_digest.session_id,
        "provenance_category": bundle.gcs_digest.provenance_category,
        "configuration_id": bundle.gcs_digest.configuration_id,
        "observational_only": bundle.gcs_digest.observational_only,
        "physical_engine_validated": bundle.gcs_digest.physical_engine_validated,
        "task_eligibility": dict(bundle.gcs_digest.task_eligibility),
        "edge_state": bundle.edge_summary.state.value,
        "window_count": bundle.gcs_digest.window_count,
        "total_valid_residuals": bundle.gcs_digest.total_valid_residuals,
        "total_non_valid_residuals": bundle.gcs_digest.total_non_valid_residuals,
        "peak_abs_residual_deg_c": bundle.gcs_digest.peak_abs_residual_deg_c,
        "peak_crest_factor": bundle.gcs_digest.peak_crest_factor,
        "state_counts": dict(bundle.gcs_digest.state_counts),
        "data_quality_counts": dict(bundle.gcs_digest.data_quality_counts),
        "advisory_evidence_counts": dict(bundle.gcs_digest.advisory_evidence_counts),
        "applicability_counts": dict(bundle.gcs_digest.applicability_counts),
        "mechanical_status_counts": dict(bundle.gcs_digest.mechanical_status_counts),
        "window_statuses": [dict(w) for w in bundle.gcs_digest.window_statuses],
        "integrity_event_counts": dict(bundle.gcs_digest.integrity_event_counts),
        "rejection_reasons": {k: list(v) for k, v in bundle.gcs_digest.rejection_reasons.items()},
        "sequence_issues": list(bundle.gcs_digest.sequence_issues),
        "coverage": (
            {
                "input_frame_count": bundle.coverage.input_frame_count,
                "evaluated_frame_count": bundle.coverage.evaluated_frame_count,
                "valid_residual_count": bundle.coverage.valid_residual_count,
                "non_valid_residual_count": bundle.coverage.non_valid_residual_count,
                "skipped_frame_count": bundle.coverage.skipped_frame_count,
                "skipped_frame_reasons": dict(bundle.coverage.skipped_frame_reasons),
                "evaluated_valid_fraction": bundle.coverage.evaluated_valid_fraction,
                "audit_coverage": bundle.coverage.audit_coverage,
            }
            if bundle.coverage is not None
            else None
        ),
        "advisory_notes": list(bundle.gcs_digest.advisory_notes),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run read-only PistonSense offline session audits without mutating session inputs."
    )
    parser.add_argument(
        "session_dirs",
        nargs="+",
        type=Path,
        help="One or more recorded session directories containing manifest.json and raw_telemetry.csv",
    )
    parser.add_argument(
        "--replay-mode",
        choices=("causal", "offline_cleaned", "raw_diagnostic"),
        default="causal",
        help="Replay mode used during session audit (default: causal)",
    )
    parser.add_argument(
        "--stall-threshold-s",
        type=float,
        default=1.5,
        help="Source clock stall threshold in seconds (default: 1.5)",
    )
    parser.add_argument(
        "--jump-threshold-s",
        type=float,
        default=1.0,
        help="Source clock jump threshold in seconds (default: 1.0)",
    )
    parser.add_argument(
        "--thermal-warn-deg-c",
        type=float,
        default=25.0,
        help="Advisory thermal residual warning threshold in deg_C (default: 25.0)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Optional output directory to write per-session gcs_digest.md and gcs_digest.json files",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        default=False,
        help="Allow overwriting existing digest files in --out-dir",
    )

    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        stall_s = _validate_positive_finite("--stall-threshold-s", args.stall_threshold_s)
        jump_s = _validate_positive_finite("--jump-threshold-s", args.jump_threshold_s)
        warn_c = _validate_positive_finite("--thermal-warn-deg-c", args.thermal_warn_deg_c)
        edge_cfg = EdgeAdvisoryConfig(thermal_residual_warn_deg_c=warn_c)
    except ValueError as exc:
        print(f"Invalid CLI argument: {exc}", file=sys.stderr)
        return 2

    results: list[dict[str, object]] = []
    errors: list[dict[str, str]] = []
    staged_bundles: list[tuple[Path, SessionAuditBundle]] = []

    for sdir in args.session_dirs:
        try:
            if not sdir.exists() or not sdir.is_dir():
                raise FileNotFoundError(f"Session directory does not exist: {sdir}")
            bundle = run_offline_session_audit(
                sdir,
                replay_mode=args.replay_mode,
                stall_threshold_s=stall_s,
                jump_threshold_s=jump_s,
                edge_config=edge_cfg,
            )
            staged_bundles.append((sdir, bundle))
        except Exception as exc:
            err_msg = f"{sdir}: {exc}"
            print(f"Session audit error: {err_msg}", file=sys.stderr)
            errors.append({"session_dir": str(sdir), "error": str(exc)})

    if args.out_dir is not None:
        try:
            target_map = _validate_output_paths(
                out_dir=args.out_dir,
                all_input_dirs=list(args.session_dirs),
                session_ids=[b.gcs_digest.session_id for _, b in staged_bundles],
                overwrite=args.overwrite,
            )
            serialized_items: list[tuple[Path, str, str, dict[str, object]]] = []
            for _, bundle in staged_bundles:
                sid = bundle.gcs_digest.session_id
                per_dir = target_map[sid]
                summary_obj = _bundle_to_dict(bundle)
                json_text = json.dumps(summary_obj, indent=2, allow_nan=False) + "\n"
                serialized_items.append((per_dir, bundle.markdown_report, json_text, summary_obj))

            if serialized_items:
                args.out_dir.mkdir(parents=True, exist_ok=True)
                for per_dir, md_text, json_text, summary_obj in serialized_items:
                    _atomic_write_text(per_dir / "gcs_digest.md", md_text)
                    _atomic_write_text(per_dir / "gcs_digest.json", json_text)
                    results.append(summary_obj)
        except Exception as exc:
            print(f"Output path error: {exc}", file=sys.stderr)
            print(
                json.dumps(
                    {
                        "sessions": results,
                        "errors": errors + [{"session_dir": str(args.out_dir), "error": str(exc)}],
                    },
                    indent=2,
                    allow_nan=False,
                ),
                file=sys.stdout,
            )
            return 2
    else:
        for _, bundle in staged_bundles:
            results.append(_bundle_to_dict(bundle))

    payload = {"sessions": results, "errors": errors}
    print(json.dumps(payload, indent=2, allow_nan=False))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())