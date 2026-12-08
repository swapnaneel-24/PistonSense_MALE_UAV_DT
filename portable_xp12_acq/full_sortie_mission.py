#!/usr/bin/env python3
"""
Complete End-to-End UAV Sortie & Telemetry Capture (Phases A -> B -> C -> D -> E -> F).
1. Phase A: Ground Idle (stationary, 20s)
2. Phase B: Ground Throttle Step Sweep (transient, 36s)
3. Phase C: Takeoff Roll (42 kt rotation), Staged Gear/Flap Cleanup & Climb to +600 ft AGL
4. Phase D: Level Cruise Hold + Coordinated 25-deg Banked 180-deg Turn (75s)
5. Phase E: Coordinated 25-deg Return Turn + Safe Controlled Descent to 300 ft AGL (wings-level gate)
6. Phase F: Smooth VVI Flare Ramp, Vfe-Guarded Landing Flaps, Touchdown & Full-Stop Rollout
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

MAX_SAFETY_DURATION_SEC = "600"
INTERVAL_SEC = "0.25"
REGIME_LABEL = "full_sortie_takeoff_climb_cruise_bank_descent_touchdown"
AIRCRAFT_LABEL = "MQ-1_Predator_AvengerMod_v2"
ENGINE_CANDIDATE = "Rotax_914F_115hp"
SESSION_NOTES = (
    "Complete end-to-end sortie: Phase A (idle), Phase B (throttle sweep), "
    "Phase C (takeoff & climb to +600ft AGL), Phase D (cruise + 25-deg banked turn), "
    "Phase E (return turn + safe descent to 300ft AGL), Phase F (flare, touchdown & full stop), "
    "observational_only=True, physical_engine_validated=False"
)

DREFS = {
    "sim_time": "sim/time/total_running_time_sec",
    "override_joy": "sim/operation/override/override_joystick",
    "throttle": "sim/cockpit2/engine/actuators/throttle_ratio_all",
    "gear": "sim/cockpit2/controls/gear_handle_down",
    "flaps": "sim/cockpit2/controls/flap_ratio",
    "elv_trim": "sim/cockpit2/controls/elevator_trim",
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
    "tacrad": "sim/flightmodel/engine/ENGN_tacrad",
    "cht_c": "sim/cockpit2/engine/indicators/CHT_deg_C",
}


def clamp(val, lo, hi):
    return max(lo, min(hi, val))


def angle_diff_deg(target, current):
    return (target - current + 180.0) % 360.0 - 180.0


def sha256_chunked(fpath: Path) -> str:
    h = hashlib.sha256()
    with fpath.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_manifest_exists(session_dir: Path, api_ver: str):
    manifest_path = session_dir / "manifest.json"
    if manifest_path.exists():
        return
    artifacts = {}
    for fname in ("raw_telemetry.csv", "telemetry.csv", "dataref_registry.json", "regime_markers.json"):
        fpath = session_dir / fname
        if fpath.exists():
            artifacts[fname] = {
                "path": fname,
                "size_bytes": fpath.stat().st_size,
                "sha256": sha256_chunked(fpath),
            }
    manifest = {
        "schema_version": "piston_sense.raw_recording_manifest.v0.1-draft",
        "session_id": session_dir.name,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "provenance_category": "SIMULATED_NATIVE_XPLANE12",
        "observational_only": True,
        "physical_engine_validated": False,
        "target_endpoint": {
            "host": HOST,
            "port": PORT,
            "selected_api_version": api_ver,
        },
        "aircraft_label": AIRCRAFT_LABEL,
        "engine_candidate": ENGINE_CANDIDATE,
        "regime": REGIME_LABEL,
        "notes": SESSION_NOTES,
        "artifacts": artifacts,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def discover_api_and_datarefs():
    for ver in API_CANDIDATES:
        url = f"http://{HOST}:{PORT}/api/{ver}/datarefs"
        req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
                entries = payload.get("data", payload) if isinstance(payload, dict) else payload
                if isinstance(entries, list) and len(entries) > 0:
                    return ver, {e["name"]: e["id"] for e in entries if isinstance(e, dict) and "name" in e and "id" in e}
        except Exception:
            continue
    raise RuntimeError("Could not connect to X-Plane 12 Web API (127.0.0.1:8086).")


def get_raw(api_ver, dataref_id):
    url = f"http://{HOST}:{PORT}/api/{api_ver}/datarefs/{dataref_id}/value"
    req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    with urllib.request.urlopen(req, timeout=2.0) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
        return payload.get("data", payload) if isinstance(payload, dict) else payload


def read_scalar(api_ver, dataref_id):
    try:
        val = get_raw(api_ver, dataref_id)
        return float(val[0]) if isinstance(val, list) and val else float(val)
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
        body = ([int(value) if is_int else float(value)] * length) if kind == "list" else (int(value) if kind == "int" else float(value))
        url = f"http://{HOST}:{PORT}/api/{self.api_ver}/datarefs/{did}/value"
        req = urllib.request.Request(
            url,
            data=json.dumps({"data": body}).encode("utf-8"),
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

    api_ver, name_to_id = discover_api_and_datarefs()
    ids = {k: name_to_id[v] for k, v in DREFS.items() if v in name_to_id}
    patcher = ShapeAwarePatcher(api_ver, name_to_id)

    # Clear any stale override from a prior interrupted session before checking engine state
    patcher.patch(DREFS["override_joy"], 0)
    if DREFS["elv_trim"] not in name_to_id:
        print("[Warn] sim/cockpit2/controls/elevator_trim not found on this aircraft; trim commands will be skipped.")

    def read_dref(name, default=0.0):
        did = name_to_id.get(name)
        val = read_scalar(api_ver, did) if did is not None else None
        return val if val is not None else default

    def get_engine_state():
        rpm_ind = read_dref("sim/cockpit2/engine/indicators/engine_speed_rpm", 0.0)
        tacrad = read_dref("sim/flightmodel/engine/ENGN_tacrad", 0.0)
        rpm_phys = tacrad * 9.549296596425384
        rpm = max(rpm_ind, rpm_phys) if max(rpm_ind, rpm_phys) > 100.0 else rpm_ind
        n1 = read_dref("sim/cockpit2/engine/indicators/N1_percent", 0.0)
        running = int(read_dref("sim/flightmodel/engine/ENGN_running", 0.0))
        fuel_kg = read_dref("sim/flightmodel/weight/m_fuel_total", 0.0)
        return rpm, n1, running, fuel_kg
    rpm_init, n1_init, eng_running, fuel_kg = get_engine_state()


    if eng_running == 0 and rpm_init < 800.0 and n1_init < 15.0:
        print(f"Engine off (Running={eng_running}, RPM={rpm_init:.0f}, Fuel={fuel_kg:.1f}kg). Triggering X-Plane auto_start...")
        patcher.patch("sim/cockpit2/electrical/battery_on", 1)
        patcher.patch("sim/cockpit2/switches/avionics_power_on", 1)
        patcher.patch("sim/cockpit2/engine/actuators/fuel_pump_on", 1)
        patcher.patch("sim/cockpit2/fuel/fuel_tank_selector", 4)
        patcher.patch("sim/cockpit2/engine/actuators/mixture_ratio_all", 1.0)
        patcher.patch("sim/cockpit2/engine/actuators/throttle_ratio_all", 0.30)
        patcher.patch("sim/cockpit2/engine/actuators/ignition_key", 4)

        # Trigger X-Plane 12 menu command: Flight -> Start Engines to Running (sim/operation/auto_start)
        try:
            cmd_url = f"http://{HOST}:{PORT}/api/{api_ver}/commands"
            req = urllib.request.Request(cmd_url, headers={"Accept": "application/json"}, method="GET")
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                cmds = json.loads(resp.read().decode("utf-8")).get("data", [])
            for cname in ("sim/operation/auto_start", "sim/operation/quick_start"):
                cid = next((c["id"] for c in cmds if c.get("name") == cname), None)
                if cid is not None:
                    act_req = urllib.request.Request(
                        f"http://{HOST}:{PORT}/api/{api_ver}/commands/{cid}/activate",
                        data=json.dumps({"duration": 0.5}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    urllib.request.urlopen(act_req, timeout=2.0).read()
        except Exception:
            pass

        for _ in range(25):
            patcher.patch("sim/cockpit2/engine/actuators/starter_hit", 1)
            time.sleep(0.2)
            rpm_init, n1_init, eng_running, fuel_kg = get_engine_state()
            if eng_running == 1 or rpm_init >= 800.0 or n1_init >= 15.0:
                break

        # Direct physics fallback if starter didn't catch
        if eng_running == 0 and rpm_init < 800.0:
            patcher.patch("sim/cockpit2/engine/actuators/ignition_key", 3)
            patcher.patch("sim/flightmodel/engine/ENGN_mixt", 1.0)
            patcher.patch("sim/flightmodel/engine/ENGN_thro", 0.30)
            patcher.patch("sim/flightmodel/engine/ENGN_running", 1)
            patcher.patch("sim/flightmodel/engine/ENGN_tacrad", 250.0)
            time.sleep(0.5)
            rpm_init, n1_init, eng_running, fuel_kg = get_engine_state()

        patcher.patch("sim/cockpit2/engine/actuators/starter_hit", 0)
        patcher.patch("sim/cockpit2/engine/actuators/ignition_key", 3)



    runway_hdg = read_scalar(api_ver, ids["hdg_deg"]) or 0.0
    outbound_hdg = (runway_hdg + 180.0) % 360.0
    runway_alt = read_scalar(api_ver, ids["alt_ft"]) or 0.0
    ground_agl_ft = (read_scalar(api_ver, ids["agl_m"]) or 0.0) * 3.28084
    ground_contact_ft = max(2.0, ground_agl_ft + 1.5)
    print(
        f"Runway Start: Running={eng_running} | RPM={rpm_init:.0f} | N1={n1_init:.1f}% | Fuel={fuel_kg:.1f}kg | "
        f"Hdg={runway_hdg:.1f}° | Elev={runway_alt:.0f} ft MSL | RefAGL={ground_agl_ft:.1f} ft"
    )

    if fuel_kg <= 0.1:
        raise RuntimeError("Fuel tank is empty (0.0 kg)! Add fuel in X-Plane 12 Flight Configuration > Weight, Balance & Fuel.")
    if eng_running == 0 and rpm_init < 800.0 and n1_init < 15.0:
        raise RuntimeError(f"Engine still stopped (RPM={rpm_init:.0f}, N1={n1_init:.1f}%). Unpause X-Plane (P) or use Flight > Start Engines to Running.")



    patcher.patch(DREFS["override_joy"], 1)
    patcher.patch("sim/cockpit2/electrical/battery_on", 1)
    patcher.patch("sim/cockpit2/engine/actuators/fuel_pump_on", 1)
    patcher.patch("sim/cockpit2/fuel/fuel_tank_selector", 4)
    patcher.patch("sim/cockpit2/engine/actuators/mixture_ratio_all", 1.0)
    patcher.patch("sim/cockpit2/engine/actuators/ignition_key", 3)
    patcher.patch(DREFS["gear"], 1)
    patcher.patch(DREFS["flaps"], 0.0)
    patcher.patch(DREFS["elv_trim"], 0.15)
    patcher.patch(DREFS["brake"], 1.0)
    patcher.patch(DREFS["l_brake"], 0.0)
    patcher.patch(DREFS["r_brake"], 0.0)
    patcher.patch(DREFS["throttle"], 0.05)
    patcher.set_controls(0.0, 0.0, 0.0)

    existing_sessions = {d for d in runs_dir.glob("xp12_*") if d.is_dir()} if runs_dir.exists() else set()
    cmd = [
        sys.executable, str(acquire_script),
        "--host", HOST, "--port", str(PORT), "--api-version", api_ver,
        "--duration-sec", MAX_SAFETY_DURATION_SEC, "--interval-sec", INTERVAL_SEC,
        "--output-root", str(runs_dir), "--regime", REGIME_LABEL,
        "--aircraft-label", AIRCRAFT_LABEL, "--engine-candidate", ENGINE_CANDIDATE,
        "--notes", SESSION_NOTES,
    ]
    creation_flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    proc = subprocess.Popen(cmd, cwd=str(script_dir), creationflags=creation_flags)

    session_dir = wait_for_recording_start(runs_dir, existing_sessions)
    if session_dir is None:
        patcher.patch(DREFS["override_joy"], 0)
        proc.wait()
        raise RuntimeError("Timed out waiting for session folder creation.")

    markers = []
    state = "A"
    phase_start_t = 0.0
    cruise_target_alt = runway_alt + 600.0
    target_hdg = runway_hdg
    turn_started = False
    gear_retracted = False
    flaps_retracted = False
    landing_flaps_set = False
    phase_e_exit_vvi = -550.0
    peak_ias_c = 0.0
    touchdown_time = None
    stopped_since = None

    def enter_phase(code, name, tag, elapsed_s, sim_t):
        nonlocal state, phase_start_t
        state = code
        phase_start_t = elapsed_s
        markers.append({
            "phase_key": code, "phase_name": name, "descriptive_regime": tag,
            "host_elapsed_s": round(elapsed_s, 3),
            "sim_time_total_sec": round(sim_t, 3) if sim_t is not None else None,
        })
        print(f"\n=== [{code}] {name} ({tag}) @ t={elapsed_s:.1f}s ===")

    print(f"Recording full sortie in: {session_dir.name}")
    print("-" * 110)
    print(f"{'Time':>5} | {'Ph':>2} | {'IAS':>6} | {'Alt MSL':>7} | {'AGL ft':>6} | {'Hdg':>5} | {'Roll':>5} | {'Pitch':>5} | {'Thr%':>4} | {'EngRPM':>6}")
    print("-" * 110)

    t0 = time.monotonic()
    last_print = -1.0
    enter_phase("A", "Phase_A_Ground_Idle", "stationary", 0.0, read_scalar(api_ver, ids["sim_time"]))

    try:
        while proc.poll() is None:
            t = time.monotonic() - t0
            dt_phase = t - phase_start_t
            s = {k: read_scalar(api_ver, did) for k, did in ids.items()}
            ias = s.get("ias_kts") or 0.0
            alt = s.get("alt_ft") or runway_alt
            agl_ft = (s.get("agl_m") or 0.0) * 3.28084
            pitch = s.get("pitch_deg") or 0.0
            roll = s.get("roll_deg") or 0.0
            hdg = s.get("hdg_deg") or runway_hdg
            vvi = s.get("vvi_fpm") or 0.0
            hdg_err = angle_diff_deg(target_hdg, hdg)

            # State Machine Transitions
            if state == "A" and dt_phase >= 20.0:
                enter_phase("B", "Phase_B_Throttle_Prop_Sweep", "transient", t, s.get("sim_time"))
            elif state == "B" and dt_phase >= 36.0:
                enter_phase("C", "Phase_C_Takeoff_And_Climb", "transient_to_steady_state", t, s.get("sim_time"))
                patcher.patch(DREFS["brake"], 0.0)
                patcher.patch(DREFS["flaps"], 0.50)
                patcher.patch(DREFS["elv_trim"], 0.15)
            elif state == "C":
                peak_ias_c = max(peak_ias_c, ias)
                if agl_ft >= 100.0 and not gear_retracted:
                    gear_retracted = True
                    patcher.patch(DREFS["gear"], 0)
                if agl_ft >= 350.0 and not flaps_retracted:
                    flaps_retracted = True
                    patcher.patch(DREFS["flaps"], 0.0)
                    patcher.patch(DREFS["elv_trim"], 0.05)
                if agl_ft >= 600.0:
                    cruise_target_alt = alt
                    enter_phase("D", "Phase_D_Cruise_And_Banked_Turn", "steady_state", t, s.get("sim_time"))
                    print(f"    -> Reached +600 ft AGL ({cruise_target_alt:.0f} ft MSL)! Holding cruise + 25° banked turn")
                elif peak_ias_c >= 25.0 and ias < 5.0 and agl_ft <= ground_contact_ft + 2.0:
                    print("\n[!] Aborting early: runway overrun before liftoff.")
                    proc.terminate()
                    break
            elif state == "D":
                if dt_phase >= 25.0 and not turn_started:
                    turn_started = True
                    target_hdg = outbound_hdg
                    print(f"    -> Executing coordinated 25° banked 180° turn to {target_hdg:.0f}°")
                if dt_phase >= 75.0:
                    target_hdg = runway_hdg
                    enter_phase("E", "Phase_E_Return_Turn_And_Safe_Descent", "transient_to_steady_state", t, s.get("sim_time"))
                    patcher.patch(DREFS["flaps"], 0.40)
            elif state == "E":
                if agl_ft <= 300.0 and abs(hdg_err) <= 12.0:
                    phase_e_exit_vvi = clamp(vvi, -750.0, -350.0)
                    enter_phase("F", "Phase_F_Safe_Approach_Flare_Touchdown", "transient_to_stationary", t, s.get("sim_time"))
                    patcher.patch(DREFS["gear"], 1)
                    print("    -> 300 ft AGL & wings-level aligned: Gear DOWN, decelerating for flare & touchdown")
            elif state == "F":
                if not landing_flaps_set and ias <= 85.0:
                    landing_flaps_set = True
                    patcher.patch(DREFS["flaps"], 0.65)
                if agl_ft <= ground_contact_ft:
                    if touchdown_time is None:
                        touchdown_time = t
                        print(f"\n>>> TOUCHDOWN CONFIRMED at {ias:.0f} kts! Braking to full stop... <<<")
                    if ias <= 2.0:
                        if stopped_since is None:
                            stopped_since = t
                        elif t - stopped_since >= 2.0:
                            print("\n[OK] Aircraft came to a complete stop on runway. Sortie finished!")
                            if sys.platform == "win32":
                                proc.send_signal(signal.CTRL_BREAK_EVENT)
                            else:
                                proc.send_signal(signal.SIGINT)
                            break
                    else:
                        stopped_since = None
                    if touchdown_time is not None and t - touchdown_time >= 25.0:
                        print("\n[OK] Rollout safety ceiling reached. Stopping recording.")
                        if sys.platform == "win32":
                            proc.send_signal(signal.CTRL_BREAK_EVENT)
                        else:
                            proc.send_signal(signal.SIGINT)
                        break

            # Flight Control Laws
            max_bank = 25.0 if state in ("D", "E") else 15.0
            desired_roll = clamp(hdg_err * 0.9, -max_bank, max_bank)
            roll_cmd = clamp((desired_roll - roll) * 0.045, -0.5, 0.5)
            turn_pitch_boost = abs(roll) * 0.08
            coord_yaw = clamp(desired_roll * 0.006, -0.15, 0.15)

            if state == "A":
                thr_cmd = 0.22
                patcher.patch(DREFS["throttle"], thr_cmd)
                patcher.set_controls(0.0, 0.0, 0.0)

            elif state == "B":
                thr_cmd = 0.30 if dt_phase < 9.0 else (0.65 if dt_phase < 18.0 else (1.00 if dt_phase < 27.0 else 0.20))
                patcher.patch(DREFS["throttle"], thr_cmd)
                patcher.set_controls(0.0, 0.0, 0.0)

            elif state == "C":
                thr_cmd = 0.88 if agl_ft > 100.0 else 1.00
                patcher.patch(DREFS["throttle"], thr_cmd)
                if agl_ft < ground_contact_ft + 6.0:
                    yaw_cmd = clamp(hdg_err * 0.04, -0.4, 0.4)
                    pitch_cmd = clamp((ias - 40.0) * 0.12, 0.0, 0.65) if ias >= 42.0 else 0.0
                    patcher.set_controls(pitch_cmd, clamp(-roll * 0.05, -0.35, 0.35), yaw_cmd)
                else:
                    target_pitch = 6.5 if ias > 50.0 else 3.5
                    patcher.set_controls(clamp((target_pitch - pitch) * 0.06, -0.4, 0.65), roll_cmd, coord_yaw)

            elif state == "D":
                thr_cmd = 0.68 if abs(roll) > 10.0 else 0.65
                patcher.patch(DREFS["throttle"], thr_cmd)
                target_vvi = clamp((cruise_target_alt - alt) * 3.0, -450.0, 450.0)
                target_pitch = clamp(1.5 + (target_vvi - vvi) * 0.004 + turn_pitch_boost, -5.0, 8.5)
                patcher.set_controls(clamp((target_pitch - pitch) * 0.055, -0.45, 0.45), roll_cmd, coord_yaw)

            elif state == "E":
                thr_cmd = 0.15
                patcher.patch(DREFS["throttle"], thr_cmd)
                # Hold level once down to 300 ft AGL if return turn is still completing
                if agl_ft <= 300.0:
                    target_vvi = clamp((300.0 - agl_ft) * 3.0, -250.0, 250.0)
                else:
                    target_vvi = -500.0 if ias > 85.0 else -650.0
                target_pitch = clamp((target_vvi - vvi) * 0.004 + turn_pitch_boost, -5.0, 5.0)
                patcher.set_controls(clamp((target_pitch - pitch) * 0.055, -0.45, 0.45), roll_cmd, coord_yaw)

            else:
                if agl_ft <= ground_contact_ft:
                    thr_cmd = 0.0
                    patcher.patch(DREFS["throttle"], thr_cmd)
                    bf = clamp((ias - 2.0) * 0.035, 0.0, 0.90) if ias > 2.0 else 1.0
                    patcher.patch(DREFS["l_brake"], bf)
                    patcher.patch(DREFS["r_brake"], bf)
                    patcher.set_controls(0.0, 0.0, clamp(hdg_err * 0.12, -0.5, 0.5))
                elif agl_ft <= 45.0:
                    thr_cmd = 0.05
                    patcher.patch(DREFS["throttle"], thr_cmd)
                    patcher.set_controls(clamp((3.0 - pitch) * 0.06, -0.3, 0.6), roll_cmd, coord_yaw)
                else:
                    thr_cmd = 0.18
                    patcher.patch(DREFS["throttle"], thr_cmd)
                    taper = clamp((agl_ft - 120.0) / 180.0, 0.0, 1.0)
                    nominal_vvi = -200.0 - 220.0 * taper
                    blend = clamp(dt_phase / 5.0, 0.0, 1.0)
                    target_vvi = phase_e_exit_vvi * (1.0 - blend) + nominal_vvi * blend
                    target_pitch = clamp(1.0 + (target_vvi - vvi) * 0.004 + turn_pitch_boost, -4.0, 5.0)
                    patcher.set_controls(clamp((target_pitch - pitch) * 0.055, -0.4, 0.45), roll_cmd, coord_yaw)

            if t - last_print >= 1.0:
                last_print = t
                print(
                    f"{t:4.0f}s |  {state} | {ias:4.0f}kt | {alt:7.0f} | {agl_ft:6.0f} | "
                    f"{hdg:4.0f}° | {roll:4.0f}° | {pitch:4.1f}° | {thr_cmd*100:3.0f}% | {(s.get('rpm') or 0):6.0f}"
                )

            time.sleep(0.10)

    finally:
        patcher.set_controls(0.0, 0.0, 0.0)
        patcher.patch(DREFS["elv_trim"], 0.0)
        patcher.patch(DREFS["l_brake"], 0.0)
        patcher.patch(DREFS["r_brake"], 0.0)
        patcher.patch(DREFS["override_joy"], 0)

    try:
        proc.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        proc.terminate()
        proc.wait()


    (session_dir / "regime_markers.json").write_text(json.dumps({"phases": markers}, indent=2), encoding="utf-8")
    ensure_manifest_exists(session_dir, api_ver)

    if validate_script.exists():
        subprocess.run([sys.executable, str(validate_script), "--session-dir", str(session_dir)], cwd=str(script_dir), check=False)

    md_report = session_dir / "quality_report.md"
    if md_report.exists():
        print("\n" + md_report.read_text(encoding="utf-8"))

    zip_file = shutil.make_archive(str(runs_dir / session_dir.name), "zip", root_dir=str(runs_dir), base_dir=session_dir.name)
    print(f"Created clean archive ready to send: {zip_file}")


if __name__ == "__main__":
    main()