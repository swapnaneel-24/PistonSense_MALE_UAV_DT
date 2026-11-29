#!/usr/bin/env python3
"""Minimal read-only X-Plane 12 capability probe, recorder, and session manifest writer.

Uses only the Python standard library. Performs strictly read-only HTTP GET requests
against the X-Plane local Web API with automatic API version probing (/api/v3 -> /api/v2 -> /api/v1).
Never invents DataRef names or sends control commands.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import platform
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PACKAGE_VERSION = "0.1.0-portable"
API_CANDIDATES = ("v3", "v2", "v1")

CANDIDATE_DATAREFS: dict[str, str] = {
    "sim_time_total_sec": "sim/time/total_running_time_sec",
    "rpm_cockpit": "sim/cockpit2/engine/indicators/engine_speed_rpm",
    "eng_rad_sec": "sim/flightmodel2/engines/engine_rotation_speed_rad_sec",
    "map_inhg": "sim/cockpit2/engine/indicators/MPR_in_hg",
    "cht_cockpit": "sim/cockpit2/engine/indicators/CHT_deg_C",
    "egt_cockpit": "sim/cockpit2/engine/indicators/EGT_deg_C",
    "oil_temp_cockpit": "sim/cockpit2/engine/indicators/oil_temperature_deg_C",
    "oil_press_psi": "sim/cockpit2/engine/indicators/oil_pressure_psi",
    "fuel_flow_kg_sec": "sim/cockpit2/engine/indicators/fuel_flow_kg_sec",
    "oat_degc": "sim/cockpit2/temperature/outside_air_temp_degc",
    "tas_mps": "sim/flightmodel/position/true_airspeed",
    "ias_kts_pilot": "sim/cockpit2/gauges/indicators/airspeed_kts_pilot",
    "baro_pa": "sim/weather/aircraft/barometer_current_pas",
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def http_get_json(url: str, timeout_sec: float) -> tuple[bool, Any, str | None]:
    req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return True, json.loads(body), None
    except urllib.error.HTTPError as exc:
        return False, None, f"HTTP_{exc.code}: {exc.reason}"
    except urllib.error.URLError as exc:
        return False, None, f"URL_ERROR: {exc.reason}"
    except TimeoutError:
        return False, None, "TIMEOUT"
    except json.JSONDecodeError as exc:
        return False, None, f"JSON_DECODE_ERROR: {exc}"
    except OSError as exc:
        return False, None, f"OS_ERROR: {exc}"


def probe_api_and_discover(
    host: str, port: int, preferred_api: str | None, timeout_sec: float
) -> tuple[str | None, list[dict[str, Any]], list[dict[str, str]]]:
    versions = [preferred_api] + [v for v in API_CANDIDATES if v != preferred_api] if preferred_api else list(API_CANDIDATES)
    attempts: list[dict[str, str]] = []

    for ver in versions:
        url = f"http://{host}:{port}/api/{ver}/datarefs"
        ok, payload, err = http_get_json(url, timeout_sec=timeout_sec)
        if ok:
            entries = payload.get("data", payload) if isinstance(payload, dict) else payload
            if isinstance(entries, list):
                valid_entries = [e for e in entries if isinstance(e, dict) and "name" in e and "id" in e]
                attempts.append({"api_version": ver, "status": "OK", "count": str(len(valid_entries))})
                return ver, valid_entries, attempts
            attempts.append({"api_version": ver, "status": "UNEXPECTED_PAYLOAD", "detail": type(payload).__name__})
        else:
            attempts.append({"api_version": ver, "status": "FAILED", "detail": err or "UNKNOWN"})

    return None, [], attempts


def extract_value_and_dims(raw_payload: Any) -> tuple[Any, str, str]:
    val = raw_payload.get("data", raw_payload) if isinstance(raw_payload, dict) else raw_payload
    if val is None:
        return "", "null", "0"
    if isinstance(val, list):
        dims = f"list_len_{len(val)}"
        first = val[0] if len(val) > 0 else ""
        return first, "array_slot_0", dims
    return val, type(val).__name__, "scalar"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Read-only X-Plane 12 capability discovery and recorder.")
    p.add_argument("--host", default="127.0.0.1", help="X-Plane Web API host (default: 127.0.0.1)")
    p.add_argument("--port", type=int, default=8086, help="X-Plane Web API port (default: 8086)")
    p.add_argument("--api-version", default=None, choices=["v1", "v2", "v3"], help="Optional preferred API version")
    p.add_argument("--duration-sec", type=float, default=15.0, help="Recording duration in seconds")
    p.add_argument("--interval-sec", type=float, default=0.25, help="Target polling interval in seconds")
    p.add_argument("--timeout-sec", type=float, default=2.0, help="Per-request HTTP timeout in seconds")
    p.add_argument("--output-root", default="runs", help="Output directory for sessions")
    p.add_argument("--regime", default="UNSPECIFIED", help="Experimental regime label (for offline analysis only)")
    p.add_argument("--aircraft-label", default="UNVERIFIED", help="Observed/declared aircraft label")
    p.add_argument("--engine-candidate", default="ROTAX_914_CANDIDATE_UNVERIFIED", help="Engine configuration note")
    p.add_argument("--notes", default="", help="Free-text session notes")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    start_utc = utc_now_iso()
    session_id = "xp12_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    session_dir = Path(args.output_root) / session_id
    session_dir.mkdir(parents=True, exist_ok=True)

    api_ver, registry_entries, probe_attempts = probe_api_and_discover(
        args.host, args.port, args.api_version, args.timeout_sec
    )

    registry_path = session_dir / "dataref_registry.json"
    registry_path.write_text(json.dumps(registry_entries, indent=2), encoding="utf-8")

    name_to_entry = {e["name"]: e for e in registry_entries}
    matched_candidates: dict[str, dict[str, Any]] = {}
    missing_candidates: list[str] = []

    for alias, dref_name in CANDIDATE_DATAREFS.items():
        if dref_name in name_to_entry:
            matched_candidates[alias] = {
                "dataref": dref_name,
                "id": name_to_entry[dref_name]["id"],
                "value_type": name_to_entry[dref_name].get("value_type", "UNKNOWN"),
            }
        else:
            missing_candidates.append(dref_name)

    telemetry_path = session_dir / "raw_telemetry.csv"
    base_cols = [
        "sample_idx",
        "recv_utc_iso",
        "mono_elapsed_s",
        "poll_cycle_dt_s",
        "sim_time_raw",
        "sim_time_status",
        "sim_time_fetch_ms",
    ]
    chan_cols: list[str] = []
    for alias in matched_candidates:
        chan_cols.extend([
            f"{alias}__val",
            f"{alias}__status",
            f"{alias}__dims",
            f"{alias}__fetch_ms",
        ])

    sim_clock_entry = name_to_entry.get(CANDIDATE_DATAREFS["sim_time_total_sec"])
    samples_written = 0
    disconnect_events = 0
    timeout_events = 0

    t_start = time.monotonic()
    prev_mono = t_start

    with telemetry_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=base_cols + chan_cols)
        writer.writeheader()

        if api_ver is not None and (matched_candidates or sim_clock_entry is not None):
            while (time.monotonic() - t_start) < args.duration_sec:
                now_mono = time.monotonic()
                row: dict[str, Any] = {
                    "sample_idx": samples_written,
                    "recv_utc_iso": utc_now_iso(),
                    "mono_elapsed_s": round(now_mono - t_start, 6),
                    "poll_cycle_dt_s": round(now_mono - prev_mono, 6) if samples_written > 0 else "",
                }
                prev_mono = now_mono

                if sim_clock_entry is not None:
                    c_t0 = time.monotonic()
                    ok_c, pay_c, err_c = http_get_json(
                        f"http://{args.host}:{args.port}/api/{api_ver}/datarefs/{sim_clock_entry['id']}/value",
                        args.timeout_sec,
                    )
                    row["sim_time_fetch_ms"] = round((time.monotonic() - c_t0) * 1000.0, 2)
                    if ok_c:
                        s_val, _, _ = extract_value_and_dims(pay_c)
                        row["sim_time_raw"] = s_val if s_val != "" else None
                        row["sim_time_status"] = "OK" if s_val != "" else "NULL_VALUE"
                    else:
                        row["sim_time_raw"] = None
                        row["sim_time_status"] = err_c or "ERROR"
                        if err_c == "TIMEOUT":
                            timeout_events += 1
                        else:
                            disconnect_events += 1
                else:
                    row["sim_time_raw"] = None
                    row["sim_time_status"] = "UNREGISTERED"
                    row["sim_time_fetch_ms"] = ""

                for alias, meta in matched_candidates.items():
                    q_t0 = time.monotonic()
                    ok_q, pay_q, err_q = http_get_json(
                        f"http://{args.host}:{args.port}/api/{api_ver}/datarefs/{meta['id']}/value",
                        args.timeout_sec,
                    )
                    row[f"{alias}__fetch_ms"] = round((time.monotonic() - q_t0) * 1000.0, 2)
                    if ok_q:
                        val, _, dims = extract_value_and_dims(pay_q)
                        row[f"{alias}__val"] = val if val != "" else None
                        row[f"{alias}__status"] = "OK" if val != "" else "NULL_VALUE"
                        row[f"{alias}__dims"] = dims
                    else:
                        row[f"{alias}__val"] = None
                        row[f"{alias}__status"] = err_q or "ERROR"
                        row[f"{alias}__dims"] = "unavailable"
                        if err_q == "TIMEOUT":
                            timeout_events += 1
                        else:
                            disconnect_events += 1

                writer.writerow(row)
                samples_written += 1

                elapsed_in_step = time.monotonic() - now_mono
                sleep_for = max(0.0, args.interval_sec - elapsed_in_step)
                if sleep_for > 0 and (time.monotonic() - t_start) < args.duration_sec:
                    time.sleep(sleep_for)

    end_utc = utc_now_iso()
    manifest: dict[str, Any] = {
        "manifest_schema": "pistonsense.raw_recording_manifest.v0.1-draft",
        "session_id": session_id,
        "package_version": PACKAGE_VERSION,
        "observational_only": True,
        "physical_engine_validated": False,
        "provenance_category": "SIMULATED_NATIVE_XPLANE12",
        "experimental_regime_note": args.regime,
        "aircraft_label": args.aircraft_label,
        "engine_configuration_note": args.engine_candidate,
        "notes": args.notes,
        "host_environment": {
            "os": platform.system(),
            "os_release": platform.release(),
            "python_version": sys.version.split()[0],
        },
        "target_endpoint": {
            "host": args.host,
            "port": args.port,
            "selected_api_version": api_ver,
            "probe_attempts": probe_attempts,
        },
        "timing_semantics": {
            "requested_interval_sec": args.interval_sec,
            "requested_duration_sec": args.duration_sec,
            "per_channel_polling": True,
            "clock_note": "recv_utc_iso and mono_elapsed_s reflect host reception/elapsed time; sim_time_raw reflects simulator clock when registered; channels are polled sequentially without claiming simultaneous hardware lock.",
        },
        "discovery_summary": {
            "total_registered_datarefs": len(registry_entries),
            "empty_discovery": len(registry_entries) == 0,
            "matched_candidates": matched_candidates,
            "missing_candidates": missing_candidates,
        },
        "recording_summary": {
            "started_utc": start_utc,
            "ended_utc": end_utc,
            "samples_written": samples_written,
            "timeout_events": timeout_events,
            "disconnect_or_transport_events": disconnect_events,
        },
        "artifacts": {
            "registry_json": {"path": "dataref_registry.json", "sha256": sha256_file(registry_path)},
            "raw_telemetry_csv": {"path": "raw_telemetry.csv", "sha256": sha256_file(telemetry_path)},
        },
    }

    manifest_path = session_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    print(f"Session saved: {session_dir}")
    print(f"API selected: {api_ver} | Registered DataRefs: {len(registry_entries)} | Matched: {len(matched_candidates)} | Samples: {samples_written}")
    if api_ver is None:
        print("WARNING: Could not reach X-Plane Web API on any probed version (/api/v3, /api/v2, /api/v1).")
    elif len(registry_entries) == 0:
        print("WARNING: Discovery returned 0 DataRefs (verify a flight is loaded and incoming connections are allowed).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())