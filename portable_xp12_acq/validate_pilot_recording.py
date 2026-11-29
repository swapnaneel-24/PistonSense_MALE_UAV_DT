#!/usr/bin/env python3
"""Automated quality and audit report generator for X-Plane 12 pilot recordings.

Runs on the analysis workstation (or simulator laptop) using only the Python standard library.
Inspects missing channels, invalid values, effective update cadence, timestamp discontinuities,
array dimensions, and provenance metadata.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from typing import Any


def is_valid_number(val: Any) -> bool:
    if val is None or val == "":
        return False
    try:
        num = float(val)
    except (ValueError, TypeError):
        return False
    return math.isfinite(num)


def analyze_session(session_dir: Path) -> dict[str, Any]:
    manifest_path = session_dir / "manifest.json"
    csv_path = session_dir / "raw_telemetry.csv"

    report: dict[str, Any] = {
        "session_dir": str(session_dir),
        "manifest_present": manifest_path.exists(),
        "raw_telemetry_present": csv_path.exists(),
        "provenance": {},
        "timing_audit": {},
        "channel_audit": {},
        "warnings": [],
    }

    if not manifest_path.exists():
        report["warnings"].append("MISSING_MANIFEST_JSON")
        return report

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    report["provenance"] = {
        "session_id": manifest.get("session_id"),
        "provenance_category": manifest.get("provenance_category"),
        "observational_only": manifest.get("observational_only"),
        "physical_engine_validated": manifest.get("physical_engine_validated"),
        "aircraft_label": manifest.get("aircraft_label"),
        "engine_configuration_note": manifest.get("engine_configuration_note"),
        "experimental_regime_note": manifest.get("experimental_regime_note"),
        "selected_api_version": manifest.get("target_endpoint", {}).get("selected_api_version"),
        "empty_discovery": manifest.get("discovery_summary", {}).get("empty_discovery"),
    }

    if not manifest.get("observational_only"):
        report["warnings"].append("PROVENANCE_NOT_MARKED_OBSERVATIONAL")
    if manifest.get("physical_engine_validated") is not False:
        report["warnings"].append("PHYSICAL_ENGINE_VALIDATED_MUST_BE_FALSE")
    if manifest.get("target_endpoint", {}).get("selected_api_version") is None:
        report["warnings"].append("NO_WEB_API_VERSION_CONNECTED")
    if manifest.get("discovery_summary", {}).get("empty_discovery"):
        report["warnings"].append("EMPTY_DATAREF_DISCOVERY")

    missing_registered = manifest.get("discovery_summary", {}).get("missing_candidates", [])
    if missing_registered:
        report["warnings"].append(f"MISSING_REGISTERED_CANDIDATES_COUNT_{len(missing_registered)}")

    if not csv_path.exists():
        report["warnings"].append("MISSING_RAW_TELEMETRY_CSV")
        return report

    with csv_path.open("r", newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        rows = list(reader)

    report["timing_audit"]["row_count"] = len(rows)
    if len(rows) == 0:
        report["warnings"].append("ZERO_TELEMETRY_ROWS_RECORDED")
        return report

    req_interval = float(manifest.get("timing_semantics", {}).get("requested_interval_sec", 0.25) or 0.25)
    gap_threshold_s = max(1.0, 2.5 * req_interval)

    mono_times: list[float] = []
    for r in rows:
        try:
            mono_times.append(float(r["mono_elapsed_s"]))
        except (KeyError, ValueError, TypeError):
            pass

    host_dts = [mono_times[i] - mono_times[i - 1] for i in range(1, len(mono_times))]
    host_gaps = [round(dt, 6) for dt in host_dts if dt > gap_threshold_s or dt < 0]
    if host_gaps:
        report["warnings"].append(f"HOST_TIMESTAMP_DISCONTINUITIES_{len(host_gaps)}")

    mean_dt = sum(host_dts) / len(host_dts) if host_dts else None
    report["timing_audit"].update({
        "requested_interval_sec": req_interval,
        "gap_threshold_s": gap_threshold_s,
        "mean_host_dt_s": round(mean_dt, 6) if mean_dt is not None else None,
        "effective_cadence_hz": round(1.0 / mean_dt, 3) if (mean_dt and mean_dt > 0) else None,
        "max_host_dt_s": round(max(host_dts), 6) if host_dts else None,
        "host_discontinuities_s": host_gaps[:20],
    })

    sim_times: list[tuple[int, float]] = []
    sim_non_ok = 0
    for idx, r in enumerate(rows):
        st = r.get("sim_time_status", "")
        if st != "OK":
            sim_non_ok += 1
        if is_valid_number(r.get("sim_time_raw")):
            sim_times.append((idx, float(r["sim_time_raw"])))

    sim_deltas = [sim_times[i][1] - sim_times[i - 1][1] for i in range(1, len(sim_times))]
    sim_jumps = [round(d, 6) for d in sim_deltas if d < 0 or d > gap_threshold_s]
    if sim_jumps:
        report["warnings"].append(f"SIM_CLOCK_JUMPS_OR_REVERSALS_{len(sim_jumps)}")
    if sim_non_ok > 0:
        report["warnings"].append(f"SIM_CLOCK_NON_OK_SAMPLES_{sim_non_ok}")

    report["timing_audit"]["sim_clock"] = {
        "valid_samples": len(sim_times),
        "non_ok_samples": sim_non_ok,
        "sim_time_span_s": round(sim_times[-1][1] - sim_times[0][1], 4) if len(sim_times) >= 2 else None,
        "jumps_or_reversals_s": sim_jumps[:20],
    }

    matched_aliases = list(manifest.get("discovery_summary", {}).get("matched_candidates", {}).keys())
    for alias in matched_aliases:
        val_col = f"{alias}__val"
        st_col = f"{alias}__status"
        dim_col = f"{alias}__dims"

        ok_count = 0
        non_finite_count = 0
        status_counts: dict[str, int] = {}
        dims_seen: set[str] = set()
        numeric_vals: list[float] = []

        for r in rows:
            st = r.get(st_col, "MISSING_COL")
            status_counts[st] = status_counts.get(st, 0) + 1
            d = r.get(dim_col, "")
            if d:
                dims_seen.add(d)
            raw_v = r.get(val_col, "")
            if st == "OK" and is_valid_number(raw_v):
                ok_count += 1
                numeric_vals.append(float(raw_v))
            else:
                if raw_v not in ("", None):
                    non_finite_count += 1

        if ok_count == 0:
            report["warnings"].append(f"CHANNEL_NO_VALID_SAMPLES_{alias}")
        elif non_finite_count > 0:
            report["warnings"].append(f"CHANNEL_NON_FINITE_VALUES_{alias}_{non_finite_count}")

        report["channel_audit"][alias] = {
            "dataref": manifest["discovery_summary"]["matched_candidates"][alias].get("dataref"),
            "valid_numeric_samples": ok_count,
            "total_rows": len(rows),
            "status_counts": status_counts,
            "dimensions_observed": sorted(dims_seen),
            "min_val": min(numeric_vals) if numeric_vals else None,
            "max_val": max(numeric_vals) if numeric_vals else None,
        }

    return report


def format_markdown_report(rep: dict[str, Any]) -> str:
    lines = [
        "# Pilot Recording Quality Report",
        f"- **Session Dir:** `{rep['session_dir']}`",
        f"- **Provenance Category:** `{rep.get('provenance', {}).get('provenance_category')}`",
        f"- **Observational Only:** `{rep.get('provenance', {}).get('observational_only')}`",
        f"- **Physical Engine Validated:** `{rep.get('provenance', {}).get('physical_engine_validated')}`",
        f"- **API Version Connected:** `{rep.get('provenance', {}).get('selected_api_version')}`",
        "",
        "## Timing & Cadence Audit",
    ]
    for k, v in rep.get("timing_audit", {}).items():
        lines.append(f"- `{k}`: `{v}`")

    lines.append("")
    lines.append("## Warnings & Quality Flags")
    warnings = rep.get("warnings", [])
    if not warnings:
        lines.append("- None")
    else:
        for w in warnings:
            lines.append(f"- `{w}`")

    lines.append("")
    lines.append("## Channel Audit")
    for ch, info in rep.get("channel_audit", {}).items():
        lines.append(
            f"- **`{ch}`** (`{info.get('dataref')}`): valid={info.get('valid_numeric_samples')}/{info.get('total_rows')}, "
            f"dims={info.get('dimensions_observed')}, min={info.get('min_val')}, max={info.get('max_val')}, statuses={info.get('status_counts')}"
        )

    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Validate an X-Plane 12 pilot recording directory.")
    p.add_argument("--session-dir", required=True, help="Path to recorded session directory")
    args = p.parse_args(argv)

    sdir = Path(args.session_dir)
    rep = analyze_session(sdir)

    json_out = sdir / "quality_report.json"
    md_out = sdir / "quality_report.md"
    json_out.write_text(json.dumps(rep, indent=2), encoding="utf-8")
    md_out.write_text(format_markdown_report(rep), encoding="utf-8")

    print(f"Wrote {json_out} and {md_out} | Warnings: {len(rep['warnings'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())