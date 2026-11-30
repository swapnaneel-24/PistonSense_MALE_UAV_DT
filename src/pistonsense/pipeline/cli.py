"""Read-only CLI for running offline session audits across one or more session folders."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Sequence

from pistonsense.edge import EdgeAdvisoryConfig
from pistonsense.pipeline.session_audit import SessionAuditBundle, run_offline_session_audit

_SAFE_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _validate_positive_finite(name: str, val: float) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)) or float(val) <= 0.0:
        raise ValueError(f"{name} must be a positive finite number, got {val!r}")
    return float(val)


def _validate_safe_session_id(session_id: str) -> str:
    if not isinstance(session_id, str) or session_id in {".", ".."} or not _SAFE_SESSION_ID_RE.match(session_id):
        raise ValueError(f"Unsafe or invalid session_id for output directory: {session_id!r}")
    return session_id


def _is_same_or_descendant(candidate: Path, ancestor: Path) -> bool:
    cand_r = candidate.resolve()
    anc_r = ancestor.resolve()
    return cand_r == anc_r or anc_r in cand_r.parents


def _validate_output_paths(
    *,
    out_dir: Path,
    session_dirs: Sequence[Path],
    session_ids: Sequence[str],
    overwrite: bool,
) -> dict[str, Path]:
    if out_dir.exists() and not out_dir.is_dir():
        raise ValueError(f"--out-dir exists and is not a directory: {out_dir}")

    resolved_inputs = [s.resolve() for s in session_dirs]
    if out_dir.exists():
        for inp in resolved_inputs:
            if _is_same_or_descendant(out_dir, inp):
                raise ValueError(f"--out-dir '{out_dir}' cannot be equal to or inside input session '{inp}'")

    per_session_targets: dict[str, Path] = {}
    out_root_resolved = out_dir.resolve()

    for sid in session_ids:
        safe_sid = _validate_safe_session_id(sid)
        target_dir = (out_dir / safe_sid).resolve()
        if target_dir == out_root_resolved or out_root_resolved not in target_dir.parents:
            raise ValueError(f"Resolved output path '{target_dir}' escapes --out-dir '{out_root_resolved}'")
        for inp in resolved_inputs:
            if _is_same_or_descendant(target_dir, inp):
                raise ValueError(
                    f"Per-session output path '{target_dir}' cannot be equal to or inside input session '{inp}'"
                )
        if not overwrite:
            for fname in ("gcs_digest.md", "gcs_digest.json"):
                if (target_dir / fname).exists():
                    raise FileExistsError(
                        f"Refusing to overwrite existing output file '{target_dir / fname}' without --overwrite"
                    )
        per_session_targets[sid] = target_dir

    return per_session_targets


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
        help="Optional output directory to write per-session digest.md and digest.json files",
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

    if args.out_dir is not None and staged_bundles:
        try:
            target_map = _validate_output_paths(
                out_dir=args.out_dir,
                session_dirs=[sd for sd, _ in staged_bundles],
                session_ids=[b.gcs_digest.session_id for _, b in staged_bundles],
                overwrite=args.overwrite,
            )
            args.out_dir.mkdir(parents=True, exist_ok=True)
            for _, bundle in staged_bundles:
                sid = bundle.gcs_digest.session_id
                per_dir = target_map[sid]
                per_dir.mkdir(parents=True, exist_ok=True)
                summary_obj = _bundle_to_dict(bundle)
                (per_dir / "gcs_digest.md").write_text(bundle.markdown_report, encoding="utf-8")
                (per_dir / "gcs_digest.json").write_text(
                    json.dumps(summary_obj, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8",
                )
                results.append(summary_obj)
        except Exception as exc:
            print(f"Output path error: {exc}", file=sys.stderr)
            print(
                json.dumps({"sessions": [], "errors": errors + [{"session_dir": str(args.out_dir), "error": str(exc)}]}, indent=2, allow_nan=False),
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