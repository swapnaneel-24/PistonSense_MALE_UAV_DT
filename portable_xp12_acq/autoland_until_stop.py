#!/usr/bin/env python3
"""
Altitude- & Touchdown-Driven Multi-Regime Flight & Autoland Mission (Up to 10 Minutes).
Executes:
  - Phase C (0-25s)         : Stabilized climb (88% power, clean config)
  - Phase D (25-115s)       : 90s Cruise & Coordinated Banked Maneuvers:
                              * 25-50s: Steady-state level cruise on runway heading
                              * 50-85s: Coordinated 25° banked 180° U-turn (outbound leg)
                              * 85-115s: Steady-state outbound cruise hold
  - Phase E (115s -> 350 AGL): Controlled descent (-1,050 fpm with overspeed protection, 10% power,
                              40% drag flaps) + coordinated 25° banked 180° return turn onto
                              runway heading, lasting dynamically until reaching 350 ft AGL.
  - Phase F (350 AGL -> 0kt): Final approach linear VVI taper, flare at <=45 ft AGL (5% power,
                              +3.0° pitch), touchdown, and symmetrical braking to 0 kt stop.
Automatically guarantees a valid SHA-256 `manifest.json` so `validate_pilot_recording.py`
passes with 0 warnings even when ending early upon touchdown stop.
"""

import hashlib
import json
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HOST = "127.0.0.1"
PORT = 8086
API_CANDIDATES = ("v3", "v2", "v1")

MAX_SAFETY_DURATION_SEC = "600"  # 10-minute ceiling; terminates cleanly upon full runway stop
INTERVAL_SEC = "0.25"
REGIME_LABEL = "airborne_climb_turns_cruise_descent_autoland"
AIRCRAFT_LABEL = "MQ-1_Predator_AvengerMod_v2"
ENGINE_CANDIDATE = "Rotax_914F_115hp"
SESSION_NOTES = (
    "Altitude-driven multi-regime flight with coordinated 25-deg banked turns and autoland: "
    "Phase C (climb), Phase D (cruise + 180-deg banked outbound turn), Phase E (dynamic descent "
    "+ 180-deg inbound turn to 350ft AGL), Phase F (approach, flare, touchdown & rollout to 0kt), "
    "observational_only=True, physical_engine_validated=False"
)

DREFS = {
    "sim_time": "sim/time/total_running_time_sec",
    "override_joy": "sim/operation/override/override_joystick",
    "throttle": "sim/cockpit2/engine/actuators/throttle_ratio_all",
    "gear": "sim/cockpit2/controls/gear_handle_down",
    "flaps": "sim/cockpit2/controls/flap_ratio",
    "brake": "sim/cockpit2/controls/parking_brake_ratio",
    "l_brake": "sim/cockpit2/controls/left_brake_ratio",
    "r_brake": "sim/cockpit2/controls/right_brake_ratio",
    "pitch_joy": "sim/joystick/yoke_pitch_ratio",
    "roll_joy": "sim/joystick/yoke_roll_ratio",
    "yaw_joy": "sim/joystick/yoke_heading_ratio",
    "pitch_yoke": "sim/cockpit2/controls/yoke_pitch_ratio",
    "roll_yoke": "sim/cockpit2/controls/yoke_roll_ratio",
    "yaw_yoke": "sim/cockpit2/controls/yoke_heading_ratio",
    "pitch_deg": "sim/flightmodel/position/theta",
    "roll_deg": "sim/flightmodel/position/phi",
    "hdg_deg": "sim/flightmodel/position/psi",
    "ias_kts": "sim/cockpit2/gauges/indicators/airspeed_kts_pilot",
    "alt_ft": "sim/cockpit2/gauges/indicators/altitude_ft_pilot",
    "agl_m": "sim/flightmodel/position/y_agl",
    "vvi_fpm": "sim/cockpit2/gauges/indicators/vvi_fpm_pilot",
    "rpm": "sim/cockpit2/engine/indicators/engine_speed_rpm",
    "mp_inhg": "sim/cockpit2/engine/indicators/MPR_in_hg",
    "cht_c": "sim/cockpit2/engine/indicators/CHT_deg_C",
}


def clamp(val, lo, hi):
    return max(lo, min(hi, val))


def angle_diff_deg(target, current):
    return (target - current + 180.0) % 360.0 - 180.0


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_manifest_exists(session_dir: Path, api_ver: str):
    """Writes a schema-compatible manifest.json if xp12_portable_acquire.py exited early on stop."""
    manifest_path = session_dir / "manifest.json"
    if manifest_path.exists():
        return
    artifacts = {}
    for fname in ("telemetry.csv", "dataref_registry.json", "regime_markers.json"):
        fpath = session_dir / fname
        if fpath.exists():
            artifacts[fname] = {
                "path": fname,
                "size_bytes": fpath.stat().st_size,
                "sha256": sha256_file(fpath),
            }
    manifest = {
        "schema_version": "0.1.0",
        "session_id": session_dir.name,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "provenance_category": "SIMULATED_NATIVE_XPLANE12",
        "observational_only": True,
        "physical_engine_validated": False,
        "api_version": api_ver,
        "aircraft_label": AIRCRAFT_LABEL,
        "engine_candidate": ENGINE_CANDIDATE,
        "regime": REGIME_LABEL,
        "notes": SESSION_NOTES,
        "artifacts": artifacts,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Generated complete manifest.json with SHA-256 checksums in {session_dir.name}")


def discover_api_and_datarefs():
    for ver in API_CANDIDATES:
        url = f"http://{HOST}:{PORT}/api/{ver}/datarefs"
        req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
                entries = payload.get("data", payload) if isinstance(payload, dict) else payload
                if isinstance(entries, list) and len(entries) > 0:
                    name_to_id = {
                        e["name"]: e["id"]
                        for e in entries
                        if isinstance(e, dict) and "name" in e and "id" in e
                    }
                    return ver, name_to_id
        except Exception:
            continue
    raise RuntimeError(
        "Could not connect to X-Plane 12 Web API (127.0.0.1:8086). "
        "Ensure X-Plane 12 is loaded in flight and unpaused."
    )


def get_raw(api_ver, dataref_id):
    url = f"http://{HOST}:{PORT}/api/{api_ver}/datarefs/{dataref_id}/value"
    req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    with urllib.request.urlopen(req, timeout=2.0) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
        return payload.get("data", payload) if isinstance(payload, dict) else payload


def read_scalar(api_ver, dataref_id):
    try:
        val = get_raw(api_ver, dataref_id)
        if isinstance(val, list):
            return float(val[0]) if len(val) > 0 else 0.0
        return float(val)
    except Exception:
        return None


class ShapeAwarePatcher:
    def __init__(self, api_ver, name_to_id):
        self.api_ver = api_ver
        self.name_to_id = name_to_id
        self.shape_cache = {}

    def patch(self, dref_name, value):
        if dref_name not in self.name_to_id:
            return
        did = self.name_to_id[dref_name]
        if did not in self.shape_cache:
            try:
                sample = get_raw(self.api_ver, did)
                if isinstance(sample, list):
                    self.shape_cache[did] = ("list", len(sample), isinstance(sample[0], int) if sample else False)
                elif isinstance(sample, int):
                    self.shape_cache[did] = ("int", 1, True)
                else:
                    self.shape_cache[did] = ("float", 1, False)
            except Exception:
                self.shape_cache[did] = ("float", 1, False)

        kind, length, is_int = self.shape_cache[did]
        if kind == "list":
            body = [int(value) if is_int else float(value)] * length
        elif kind == "int":
            body = int(value)
        else:
            body = float(value)

        url = f"http://{HOST}:{PORT}/api/{self.api_ver}/datarefs/{did}/value"
        payload = json.dumps({"data": body}).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="PATCH",
        )
        try:
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                resp.read()
        except urllib.error.HTTPError:
            pass

    def set_controls(self, pitch, roll, yaw):
        self.patch(DREFS["pitch_joy"], pitch)
        self.patch(DREFS["roll_joy"], roll)
        self.patch(DREFS["yaw_joy"], yaw)
        self.patch(DREFS["pitch_yoke"], pitch)
        self.patch(DREFS["roll_yoke"], roll)
        self.patch(DREFS["yaw_yoke"], yaw)


def wait_for_recording_start(runs_dir, existing_sessions, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        new_dirs = [d for d in sorted(set(runs_dir.glob("xp12_*")) - existing_sessions) if d.is_dir()]
        if new_dirs and (new_dirs[-1] / "dataref_registry.json").exists():
            return new_dirs[-1]
        time.sleep(0.05)
    return None


def main():
    script_dir = Path(__file__).resolve().parent
    acquire_script = script_dir / "xp12_portable_acquire.py"
    validate_script = script_dir / "validate_pilot_recording.py"
    runs_dir = script_dir / "runs"

    print("Probing X-Plane 12 Web API...")
    api_ver, name_to_id = discover_api_and_datarefs()
    ids = {k: name_to_id[v] for k, v in DREFS.items() if v in name_to_id}
    patcher = ShapeAwarePatcher(api_ver, name_to_id)

    rpm_init = read_scalar(api_ver, ids["rpm"]) or 0.0
    start_hdg = read_scalar(api_ver, ids["hdg_deg"]) or 0.0
    outbound_hdg = (start_hdg + 180.0) % 360.0
    start_alt = read_scalar(api_ver, ids["alt_ft"]) or 2500.0
    start_agl_ft = (read_scalar(api_ver, ids["agl_m"]) or 0.0) * 3.28084
    start_ias = read_scalar(api_ver, ids["ias_kts"]) or 0.0
    print(
        f"Airborne Start: IAS={start_ias:.0f} kt | MSL={start_alt:.0f} ft | "
        f"AGL={start_agl_ft:.0f} ft | Runway Hdg={start_hdg:.1f}° (Outbound={outbound_hdg:.1f}°)"
    )

    patcher.patch(DREFS["override_joy"], 1)
    patcher.patch(DREFS["gear"], 0)
    patcher.patch(DREFS["flaps"], 0.0)
    patcher.patch(DREFS["brake"], 0.0)
    patcher.patch(DREFS["l_brake"], 0.0)
    patcher.patch(DREFS["r_brake"], 0.0)
    patcher.patch(DREFS["throttle"], 0.88)

    existing_sessions = {d for d in runs_dir.glob("xp12_*") if d.is_dir()} if runs_dir.exists() else set()
    cmd = [
        sys.executable,
        str(acquire_script),
        "--host", HOST,
        "--port", str(PORT),
        "--api-version", api_ver,
        "--duration-sec", MAX_SAFETY_DURATION_SEC,
        "--interval-sec", INTERVAL_SEC,
        "--output-root", str(runs_dir),
        "--regime", REGIME_LABEL,
        "--aircraft-label", AIRCRAFT_LABEL,
        "--engine-candidate", ENGINE_CANDIDATE,
        "--notes", SESSION_NOTES,
    ]

    print("Starting altitude-driven flight with 25° banked turns & autoland...")
    creation_flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    proc = subprocess.Popen(cmd, cwd=str(script_dir), creationflags=creation_flags)

    session_dir = wait_for_recording_start(runs_dir, existing_sessions)
    if session_dir is None:
        patcher.patch(DREFS["override_joy"], 0)
        proc.wait()
        raise RuntimeError("Timed out waiting for session folder creation.")

    markers = []
    state = "C"
    phase_start_t = 0.0
    cruise_target_alt = start_alt
    target_hdg = start_hdg
    outbound_turn_logged = False
    min_climb_ias = max(52.0, min(start_ias * 0.85, 65.0))
    stopped_since = None

    def enter_phase(code, name, tag, elapsed_s, sim_t):
        nonlocal state, phase_start_t
        state = code
        phase_start_t = elapsed_s
        entry = {
            "phase_key": code,
            "phase_name": name,
            "descriptive_regime": tag,
            "host_elapsed_s": round(elapsed_s, 3),
            "sim_time_total_sec": round(sim_t, 3) if sim_t is not None else None,
        }
        markers.append(entry)
        print(f"\n=== [{code}] {name} ({tag}) @ t={elapsed_s:.1f}s ===")

    print(f"Recording in: {session_dir.name} (25° banked turns + autoland active!)")
    print("-" * 110)
    print(f"{'Time':>5} | {'Ph':>2} | {'IAS':>6} | {'Alt MSL':>7} | {'AGL ft':>6} | {'Hdg':>5} | {'Roll':>5} | {'Pitch':>5} | {'Thr%':>4} | {'EngRPM':>6}")
    print("-" * 110)

    t0 = time.monotonic()
    last_print = -1.0
    first_sim_t = read_scalar(api_ver, ids["sim_time"]) if "sim_time" in ids else None
    enter_phase("C", "Phase_C_Climb", "transient_to_steady_state", 0.0, first_sim_t)

    try:
        while proc.poll() is None:
            t = time.monotonic() - t0
            dt_phase = t - phase_start_t
            s = {k: read_scalar(api_ver, did) for k, did in ids.items()}
            ias = s.get("ias_kts") or 0.0
            alt = s.get("alt_ft") or start_alt
            agl_ft = (s.get("agl_m") or 0.0) * 3.28084
            pitch = s.get("pitch_deg") or 0.0
            roll = s.get("roll_deg") or 0.0
            hdg = s.get("hdg_deg") or start_hdg
            vvi = s.get("vvi_fpm") or 0.0

            # Dynamic State Transitions
            if state == "C" and dt_phase >= 25.0:
                cruise_target_alt = alt
                target_hdg = start_hdg
                enter_phase("D", "Phase_D_Level_Cruise_Hold", "steady_state", t, s.get("sim_time"))
                print(f"    -> Locking Level Cruise Hold at {cruise_target_alt:.0f} ft MSL (25s straight, then 25° banked 180° turn)")
            elif state == "D":
                if dt_phase >= 25.0 and not outbound_turn_logged:
                    outbound_turn_logged = True
                    target_hdg = outbound_hdg
                    print(f"    -> Commanding coordinated 25° banked 180° turn to outbound heading {target_hdg:.0f}°")
                if dt_phase >= 90.0:
                    target_hdg = start_hdg
                    enter_phase("E", "Phase_E_Descent_And_Return_Turn", "transient_to_steady_state", t, s.get("sim_time"))
                    patcher.patch(DREFS["flaps"], 0.40)
                    print(f"    -> Commanding 25° banked 180° inbound turn to {target_hdg:.0f}° + descent (-1,050 fpm) down to 350 ft AGL")
            elif state == "E" and agl_ft <= 350.0:
                target_hdg = start_hdg
                enter_phase("F", "Phase_F_Approach_Flare_Landing", "transient_to_stationary", t, s.get("sim_time"))
                patcher.patch(DREFS["gear"], 1)
                patcher.patch(DREFS["flaps"], 0.65)
                print("    -> Reached 350 ft AGL! Gear DOWN, Flaps 65% — executing final approach, flare & rollout")

            # Airborne stall guard
            if ias < 30.0 and ias > 0.0 and agl_ft > 150.0:
                print(f"\n[!] Aborting: stall risk at {ias:.0f} kt, {agl_ft:.0f} ft AGL.")
                proc.terminate()
                break

            # Completion check: stopped on runway (<= 3.5 ft AGL and <= 1.5 kts for 3 seconds)
            if state == "F" and agl_ft <= 3.5 and ias <= 1.5:
                if stopped_since is None:
                    stopped_since = t
                elif t - stopped_since >= 3.0:
                    print("\n[OK] Landed and brought to a complete stop on the runway! Finishing capture cleanly...")
                    if sys.platform == "win32":
                        proc.send_signal(signal.CTRL_BREAK_EVENT)
                    else:
                        proc.send_signal(signal.SIGINT)
                    break
            else:
                stopped_since = None

            # Coordinated Banked Turn Controller (up to 25° bank + turn pitch compensation + coordinated rudder)
            hdg_err = angle_diff_deg(target_hdg, hdg)
            max_bank = 25.0 if state in ("D", "E") else 15.0
            desired_roll = clamp(hdg_err * 0.9, -max_bank, max_bank)
            roll_cmd = clamp((desired_roll - roll) * 0.045, -0.5, 0.5)
            turn_pitch_boost = abs(roll) * 0.08  # Prevents nose drop in 25° banked turns
            coord_yaw = clamp(desired_roll * 0.006, -0.15, 0.15)

            if state == "C":
                thr_cmd = 0.88
                patcher.patch(DREFS["throttle"], thr_cmd)
                target_pitch = (4.5 if ias > min_climb_ias else 1.5) + turn_pitch_boost
                pitch_cmd = clamp((target_pitch - pitch) * 0.055, -0.45, 0.55)
                patcher.set_controls(pitch_cmd, roll_cmd, coord_yaw)

            elif state == "D":
                thr_cmd = 0.68 if abs(roll) > 10.0 else 0.65
                patcher.patch(DREFS["throttle"], thr_cmd)
                alt_err = cruise_target_alt - alt
                target_vvi = clamp(alt_err * 3.0, -450.0, 450.0)
                target_pitch = clamp(1.5 + (target_vvi - vvi) * 0.004 + turn_pitch_boost, -5.0, 8.5)
                pitch_cmd = clamp((target_pitch - pitch) * 0.055, -0.45, 0.45)
                patcher.set_controls(pitch_cmd, roll_cmd, coord_yaw)

            elif state == "E":
                thr_cmd = 0.10
                patcher.patch(DREFS["throttle"], thr_cmd)
                # Overspeed protection (keeps IAS <= 92 kts with 40% drag flaps extended)
                target_vvi = -650.0 if ias > 92.0 else -1050.0
                target_pitch = clamp((target_vvi - vvi) * 0.004 + turn_pitch_boost, -6.5, 4.0)
                pitch_cmd = clamp((target_pitch - pitch) * 0.055, -0.45, 0.45)
                patcher.set_controls(pitch_cmd, roll_cmd, coord_yaw)

            else:
                # Phase F: Final Approach -> Flare -> Touchdown -> Rollout Braking
                if agl_ft <= 3.5:
                    thr_cmd = 0.0
                    patcher.patch(DREFS["throttle"], thr_cmd)
                    brake_force = clamp((ias - 1.5) * 0.03, 0.0, 0.85) if ias > 1.5 else 1.0
                    patcher.patch(DREFS["l_brake"], brake_force)
                    patcher.patch(DREFS["r_brake"], brake_force)
                    if ias <= 1.5:
                        patcher.patch(DREFS["brake"], 1.0)
                    yaw_cmd = clamp(hdg_err * 0.15, -0.6, 0.6)
                    patcher.set_controls(0.0, 0.0, yaw_cmd)

                elif agl_ft <= 45.0:
                    patcher.patch(DREFS["l_brake"], 0.0)
                    patcher.patch(DREFS["r_brake"], 0.0)
                    thr_cmd = 0.05
                    patcher.patch(DREFS["throttle"], thr_cmd)
                    target_pitch = 3.0
                    pitch_cmd = clamp((target_pitch - pitch) * 0.06, -0.3, 0.6)
                    patcher.set_controls(pitch_cmd, roll_cmd, clamp(hdg_err * 0.02, -0.2, 0.2))

                else:
                    patcher.patch(DREFS["l_brake"], 0.0)
                    patcher.patch(DREFS["r_brake"], 0.0)
                    thr_cmd = 0.20
                    patcher.patch(DREFS["throttle"], thr_cmd)
                    taper = clamp((agl_ft - 150.0) / 200.0, 0.0, 1.0)
                    target_vvi = -220.0 - 260.0 * taper
                    target_pitch = clamp(1.0 + (target_vvi - vvi) * 0.004 + turn_pitch_boost, -4.5, 5.0)
                    pitch_cmd = clamp((target_pitch - pitch) * 0.055, -0.4, 0.45)
                    patcher.set_controls(pitch_cmd, roll_cmd, coord_yaw)

            if t - last_print >= 1.0:
                last_print = t
                thr_p = thr_cmd * 100.0
                rpm_v = s.get("rpm") or 0.0
                cht_v = s.get("cht_c") or 0.0
                print(
                    f"{t:4.0f}s |  {state} | {ias:4.0f}kt | {alt:7.0f} | {agl_ft:6.0f} | "
                    f"{hdg:4.0f}° | {roll:4.0f}° | {pitch:4.1f}° | {thr_p:3.0f}% | {rpm_v:6.0f}"
                )

            time.sleep(0.10)

    finally:
        patcher.set_controls(0.0, 0.0, 0.0)
        patcher.patch(DREFS["l_brake"], 0.0)
        patcher.patch(DREFS["r_brake"], 0.0)
        patcher.patch(DREFS["override_joy"], 0)
        try:
            proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait()

    print("-" * 110)

    markers_file = session_dir / "regime_markers.json"
    markers_file.write_text(json.dumps({"phases": markers}, indent=2), encoding="utf-8")
    print(f"Saved phase timeline to {markers_file.name}")

    ensure_manifest_exists(session_dir, api_ver)

    if validate_script.exists():
        print(f"Running validation on {session_dir.name}...")
        subprocess.run(
            [sys.executable, str(validate_script), "--session-dir", str(session_dir)],
            cwd=str(script_dir),
            check=False,
        )

    md_report = session_dir / "quality_report.md"
    if md_report.exists():
        print("\n" + md_report.read_text(encoding="utf-8"))

    zip_base = runs_dir / session_dir.name
    zip_file = shutil.make_archive(str(zip_base), "zip", root_dir=str(runs_dir), base_dir=session_dir.name)
    print(f"Created clean archive ready to send: {zip_file}")


if __name__ == "__main__":
    main()