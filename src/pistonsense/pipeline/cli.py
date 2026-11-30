"""Read-only CLI for running offline session audits across one or more session folders."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from pistonsense.edge import EdgeAdvisoryConfig
from pistonsense.pipeline.session_audit import SessionAuditBundle, run_offline_session_audit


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

    args = parser.parse_args(list(argv) if argv is not None else None)
    edge_cfg = EdgeAdvisoryConfig(thermal_residual_warn_deg_c=args.thermal_warn_deg_c)

    if args.out_dir is not None:
        args.out_dir.mkdir(parents=True, exist_ok=True)

    summaries: list[dict[str, object]] = []
    for sdir in args.session_dirs:
        bundle = run_offline_session_audit(
            sdir,
            replay_mode=args.replay_mode,
            stall_threshold_s=args.stall_threshold_s,
            jump_threshold_s=args.jump_threshold_s,
            edge_config=edge_cfg,
        )
        summary_obj = _bundle_to_dict(bundle)
        summaries.append(summary_obj)

        if args.out_dir is not None:
            per_dir = args.out_dir / bundle.gcs_digest.session_id
            per_dir.mkdir(parents=True, exist_ok=True)
            (per_dir / "gcs_digest.md").write_text(bundle.markdown_report, encoding="utf-8")
            (per_dir / "gcs_digest.json").write_text(
                json.dumps(summary_obj, indent=2) + "\n",
                encoding="utf-8",
            )

    print(json.dumps({"sessions": summaries}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())