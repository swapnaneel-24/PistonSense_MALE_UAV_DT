"""
Dynamic State-Driven Multi-Regime Flight Controller & Telemetry Capture (Phases A -> E).
Transitions between takeoff, climb, level cruise, and descent are driven by live aircraft
altitude and airspeed states rather than fixed timers—preventing premature power cuts
and guaranteeing a full 60s steady-state cruise segment plus safe descent cutoff.
"""

import json
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
import hashlib
from datetime import datetime, timezone

HOST = "127.0.0.1"
PORT = 8086
API_CANDIDATES = ("v3", "v2", "v1")

MAX_DURATION_SEC = "300"  # Safety ceiling; script finishes cleanly once Phase E completes
INTERVAL_SEC = "0.25"
REGIME_LABEL = "auto_multi_regime_A_to_E_dynamic"
AIRCRAFT_LABEL = "MQ-1_Predator_AvengerMod_v2"
ENGINE_CANDIDATE = "Rotax_914F_115hp"
SESSION_NOTES = (
    "Dynamic state-driven multi-regime capture: Phase A (stationary idle), "
    "Phase B (throttle step sweep), Phase C (dynamic takeoff & climb to +500ft AGL), "
    "Phase D (60s steady_state level cruise hold), Phase E (40s controlled descent), "
    "observational_only=True, physical_engine_validated=False"
)

DREFS = {
    "sim_time": "sim/time/total_running_time_sec",
    "override_joy": "sim/operation/override/override_joystick",
    "throttle": "sim/cockpit2/engine/actuators/throttle_ratio_all",
    "brake": "sim/cockpit2/controls/parking_brake_ratio",
    "flaps": "sim/cockpit2/controls/flap_ratio",
    "pitch_joy": "sim/joystick/yoke_pitch_ratio",
    "roll_joy": "sim/joystick/yoke_roll_ratio",
    "yaw_joy": "sim/joystick/yoke_heading_ratio",
    "pitch_yoke": "sim/cockpit2/controls/yoke_pitch_ratio",
    "roll_yoke": "sim/cockpit2/controls/yoke_roll_ratio",
    "yaw_yoke": "sim/cockpit2/controls/yoke_heading_ratio",
    "elv1_def": "sim/flightmodel/controls/elv1_def",
    "hstab_elv": "sim/flightmodel/controls/hstab1_elv1def",
    "pitch_deg": "sim/flightmodel/position/theta",
    "roll_deg": "sim/flightmodel/position/phi",
    "hdg_deg": "sim/flightmodel/position/psi",
    "ias_kts": "sim/cockpit2/gauges/indicators/airspeed_kts_pilot",
    "alt_ft": "sim/cockpit2/gauges/indicators/altitude_ft_pilot",
    "vvi_fpm": "sim/cockpit2/gauges/indicators/vvi_fpm_pilot",
    "rpm": "sim/cockpit2/engine/indicators/engine_speed_rpm",
    "mp_inhg": "sim/cockpit2/engine/indicators/MPR_in_hg",
    "cht_c": "sim/cockpit2/engine/indicators/CHT_deg_C",
}


def clamp(val, lo, hi):
    return max(lo, min(hi, val))


def angle_diff_deg(target, current):
    return (target - current + 180.0) % 360.0 - 180.0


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
        "Ensure X-Plane 12 is loaded on the runway, engines running, and unpaused."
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
        self.patch(DREFS["elv1_def"], -pitch * 25.0)
        self.patch(DREFS["hstab_elv"], -pitch * 25.0)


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
    runway_hdg = read_scalar(api_ver, ids["hdg_deg"]) or 0.0
    runway_alt = read_scalar(api_ver, ids["alt_ft"]) or 0.0
    print(f"Initial state: RPM={rpm_init:.0f} | Runway Heading={runway_hdg:.1f}° | Field Elev={runway_alt:.0f} ft")

    if rpm_init < 800.0:
        raise RuntimeError(
            f"Engine RPM is {rpm_init:.0f} (below idle). Click inside X-Plane 12 and press Ctrl+Shift+E first, then re-run."
        )

    patcher.patch(DREFS["override_joy"], 1)
    patcher.patch(DREFS["brake"], 1.0)
    patcher.patch(DREFS["flaps"], 0.0)
    patcher.patch(DREFS["throttle"], 0.05)
    patcher.set_controls(0.0, 0.0, 0.0)

    existing_sessions = {d for d in runs_dir.glob("xp12_*") if d.is_dir()} if runs_dir.exists() else set()
    cmd = [
        sys.executable,
        str(acquire_script),
        "--host", HOST,
        "--port", str(PORT),
        "--api-version", api_ver,
        "--duration-sec", MAX_DURATION_SEC,
        "--interval-sec", INTERVAL_SEC,
        "--output-root", str(runs_dir),
        "--regime", REGIME_LABEL,
        "--aircraft-label", AIRCRAFT_LABEL,
        "--engine-candidate", ENGINE_CANDIDATE,
        "--notes", SESSION_NOTES,
    ]

    print("Starting dynamic state-driven multi-regime mission...")
    proc = subprocess.Popen(cmd, cwd=str(script_dir))

    session_dir = wait_for_recording_start(runs_dir, existing_sessions)
    if session_dir is None:
        patcher.patch(DREFS["override_joy"], 0)
        proc.wait()
        raise RuntimeError("Timed out waiting for session folder creation.")

    markers = []
    state = "A"
    phase_start_t = 0.0
    cruise_target_alt = runway_alt + 500.0
    peak_ias_c = 0.0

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

    print(f"Recording in: {session_dir.name} (dynamic state machine active!)")
    print("-" * 94)
    print(f"{'Time':>5} | {'Ph':>2} | {'IAS':>6} | {'Alt ft':>7} | {'Pitch':>6} | {'Thr%':>5} | {'EngRPM':>7} | {'MP inHg':>7} | {'CHT °C':>6}")
    print("-" * 94)

    t0 = time.monotonic()
    last_print = -1.0
    first_sim_t = read_scalar(api_ver, ids["sim_time"]) if "sim_time" in ids else None
    enter_phase("A", "Phase_A_Ground_Idle", "stationary", 0.0, first_sim_t)

    try:
        while proc.poll() is None:
            t = time.monotonic() - t0

            dt_phase = t - phase_start_t
            s = {k: read_scalar(api_ver, did) for k, did in ids.items()}
            ias = s.get("ias_kts") or 0.0
            alt = s.get("alt_ft") or runway_alt
            agl = alt - runway_alt
            pitch = s.get("pitch_deg") or 0.0
            roll = s.get("roll_deg") or 0.0
            hdg = s.get("hdg_deg") or runway_hdg
            vvi = s.get("vvi_fpm") or 0.0

            # Dynamic State Transitions
            if state == "A" and dt_phase >= 20.0:
                enter_phase("B", "Phase_B_Throttle_Prop_Sweep", "transient", t, s.get("sim_time"))
            elif state == "B" and dt_phase >= 36.0:
                enter_phase("C", "Phase_C_Takeoff_Climb", "transient_to_steady_state", t, s.get("sim_time"))
            elif state == "C":
                peak_ias_c = max(peak_ias_c, ias)
                if agl >= 500.0:
                    cruise_target_alt = alt
                    enter_phase("D", "Phase_D_Level_Cruise_Hold", "steady_state", t, s.get("sim_time"))
                    print(f"    -> Reached +500ft AGL! Locking Level Cruise Hold at {cruise_target_alt:.0f} ft for 60s")
                elif peak_ias_c >= 18.0 and ias < 5.0 and agl < 5.0:
                    print("\n[!] Aborting early: airspeed collapsed after takeoff roll (runway overrun/water impact).")
                    proc.terminate()
                    break
            elif state == "D" and dt_phase >= 60.0:
                enter_phase("E", "Phase_E_Descent_Cooldown", "transient_to_steady_state", t, s.get("sim_time"))
            elif state == "E" and (dt_phase >= 40.0 or agl <= 120.0):
                print("\n[OK] Completed full Phase A -> E multi-regime mission cleanly! Finishing recording...")
                proc.terminate()
                break

            # Closed-Loop Control Laws per Dynamic State
            if state == "A":
                patcher.patch(DREFS["brake"], 1.0)
                patcher.patch(DREFS["flaps"], 0.0)
                patcher.patch(DREFS["throttle"], 0.05)
                patcher.set_controls(0.0, 0.0, 0.0)

            elif state == "B":
                patcher.patch(DREFS["brake"], 1.0)
                patcher.patch(DREFS["flaps"], 0.0)
                if dt_phase < 9.0:
                    thr_cmd = 0.30
                elif dt_phase < 18.0:
                    thr_cmd = 0.65
                elif dt_phase < 27.0:
                    thr_cmd = 1.00
                else:
                    thr_cmd = 0.10
                patcher.patch(DREFS["throttle"], thr_cmd)
                patcher.set_controls(0.0, 0.0, 0.0)

            elif state == "C":
                patcher.patch(DREFS["brake"], 0.0)
                patcher.patch(DREFS["flaps"], 0.65 if agl < 200.0 else 0.0)
                patcher.patch(DREFS["throttle"], 0.90 if agl > 80.0 else 1.00)
                hdg_err = angle_diff_deg(runway_hdg, hdg)

                if agl < 10.0:
                    yaw_cmd = clamp(hdg_err * 0.035, -0.35, 0.35)
                    roll_cmd = clamp(-roll * 0.05, -0.35, 0.35)
                    pitch_cmd = 1.00 if ias >= 34.0 else 0.0
                    patcher.set_controls(pitch_cmd, roll_cmd, yaw_cmd)
                else:
                    pitch_cmd = clamp((7.5 - pitch) * 0.06, -0.5, 0.75)
                    desired_roll = clamp(hdg_err * 0.8, -15.0, 15.0)
                    roll_cmd = clamp((desired_roll - roll) * 0.04, -0.45, 0.45)
                    yaw_cmd = clamp(hdg_err * 0.02, -0.2, 0.2)
                    patcher.set_controls(pitch_cmd, roll_cmd, yaw_cmd)

            elif state == "D":
                patcher.patch(DREFS["brake"], 0.0)
                patcher.patch(DREFS["flaps"], 0.0)
                patcher.patch(DREFS["throttle"], 0.65)
                alt_err = cruise_target_alt - alt
                target_vvi = clamp(alt_err * 3.0, -500.0, 500.0)
                target_pitch = clamp(1.5 + (target_vvi - vvi) * 0.004, -5.0, 8.0)
                pitch_cmd = clamp((target_pitch - pitch) * 0.055, -0.45, 0.45)
                hdg_err = angle_diff_deg(runway_hdg, hdg)
                desired_roll = clamp(hdg_err * 0.8, -15.0, 15.0)
                roll_cmd = clamp((desired_roll - roll) * 0.04, -0.4, 0.4)
                patcher.set_controls(pitch_cmd, roll_cmd, 0.0)

            elif state == "E":
                patcher.patch(DREFS["brake"], 0.0)
                patcher.patch(DREFS["flaps"], 0.25)
                patcher.patch(DREFS["throttle"], 0.25)
                target_pitch = -2.5
                pitch_cmd = clamp((target_pitch - pitch) * 0.055, -0.45, 0.45)
                hdg_err = angle_diff_deg(runway_hdg, hdg)
                desired_roll = clamp(hdg_err * 0.8, -15.0, 15.0)
                roll_cmd = clamp((desired_roll - roll) * 0.04, -0.4, 0.4)
                patcher.set_controls(pitch_cmd, roll_cmd, 0.0)

            if t - last_print >= 1.0:
                last_print = t
                thr_p = (s.get("throttle") or 0.0) * 100.0
                rpm_v = s.get("rpm") or 0.0
                mp_v = s.get("mp_inhg") or 0.0
                cht_v = s.get("cht_c") or 0.0
                print(f"{t:4.0f}s |  {state} | {ias:4.0f}kt | {alt:7.0f} | {pitch:5.1f}° | {thr_p:4.0f}% | {rpm_v:7.0f} | {mp_v:7.2f} | {cht_v:5.1f}°")

            time.sleep(0.10)

    finally:
        patcher.set_controls(0.0, 0.0, 0.0)
        patcher.patch(DREFS["flaps"], 0.0)
        patcher.patch(DREFS["override_joy"], 0)

    proc.wait()

    print("-" * 94)

    markers_file = session_dir / "regime_markers.json"
    markers_file.write_text(json.dumps({"phases": markers}, indent=2), encoding="utf-8")
    print(f"Saved phase timeline to {markers_file.name}")

    manifest_path = session_dir / "manifest.json"
    if not manifest_path.exists():
        artifacts = {}
        for fname in ("telemetry.csv", "dataref_registry.json", "regime_markers.json"):
            fpath = session_dir / fname
            if fpath.exists():
                h = hashlib.sha256(fpath.read_bytes()).hexdigest()
                artifacts[fname] = {"path": fname, "size_bytes": fpath.stat().st_size, "sha256": h}
        manifest_path.write_text(json.dumps({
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
        }, indent=2), encoding="utf-8")
   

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