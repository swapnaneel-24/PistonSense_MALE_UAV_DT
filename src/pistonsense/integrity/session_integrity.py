"""Session integrity, clock/quality assessment, deterministic fixtures, and replay (Task B-04)."""

from __future__ import annotations

import csv
import hashlib
import json
import math
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Iterator, Protocol

from pistonsense.adapters.xp12_raw_adapter import (
    DEFAULT_SOURCE_ID,
    map_telemetry_row_to_measurements,
    summarize_measurements,
)
from pistonsense.contracts import CanonicalMeasurement


class ClockEventType(str, Enum):
    """Source clock progression classifications relative to host monotonic progression."""

    NORMAL = "NORMAL"
    SINGLE_REPEAT = "SINGLE_REPEAT"
    SUSTAINED_STALL = "SUSTAINED_STALL"
    RECOVERY = "RECOVERY"
    CLOCK_RESET = "CLOCK_RESET"
    CLOCK_JUMP = "CLOCK_JUMP"
    MISSING_SOURCE_CLOCK = "MISSING_SOURCE_CLOCK"


@dataclass(frozen=True)
class ClockEvent:
    """Discrete or interval source-clock observation tied to sample and host elapsed time."""

    row_index: int
    event_type: ClockEventType
    mono_elapsed_s: float | None
    source_time_s: float | None
    delta_source_s: float | None = None
    stalled_duration_s: float | None = None
    detail: str = ""


@dataclass(frozen=True)
class TimeInterval:
    """Host monotonic interval [start_mono_s, end_mono_s] with usability classification."""

    start_mono_s: float
    end_mono_s: float
    usable: bool
    reason: str
    row_count: int


@dataclass(frozen=True)
class SessionIntegrityReport:
    """Session-level integrity, quality summary, intervals, and task-specific eligibility."""

    session_id: str
    source_id: str
    provenance_category: str
    observational_only: bool
    physical_engine_validated: bool
    row_count: int
    actual_host_duration_s: float | None
    effective_cadence_hz: float | None
    source_time_start_s: float | None
    source_time_end_s: float | None
    checksum_status: dict[str, bool]
    clock_events: list[ClockEvent]
    channel_summaries: dict[str, dict[str, Any]]
    intervals: list[TimeInterval]
    task_eligibility: dict[str, bool]
    rejection_reasons: dict[str, list[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class ReplayFrame:
    """Deterministic playback frame preserving original ordering, timing, and canonical items."""

    frame_index: int
    raw_row: dict[str, str]
    measurements: list[CanonicalMeasurement]


class MeasurementProvider(Protocol):
    """Replaceable read-only measurement source interface for live or replay execution."""

    def frames(self) -> Iterator[ReplayFrame]:
        ...


class SessionReplayEngine:
    """Deterministic replay engine over recorded raw_telemetry.csv + manifest.json."""

    def __init__(self, session_dir: Path) -> None:
        self.session_dir = session_dir
        manifest_path = session_dir / "manifest.json"
        csv_path = session_dir / "raw_telemetry.csv"
        if not manifest_path.exists():
            raise FileNotFoundError(f"Missing manifest.json in {session_dir}")
        if not csv_path.exists():
            raise FileNotFoundError(f"Missing raw_telemetry.csv in {session_dir}")

        self.manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.session_id: str = str(self.manifest.get("session_id") or session_dir.name)
        self.source_id: str = str(
            self.manifest.get("provenance_category") or DEFAULT_SOURCE_ID
        )

        with csv_path.open("r", newline="", encoding="utf-8") as fh:
            self._rows: list[dict[str, str]] = list(csv.DictReader(fh))

    def frames(self) -> Iterator[ReplayFrame]:
        prev_sim_time: float | None = None
        for idx, row in enumerate(self._rows):
            meas, prev_sim_time = map_telemetry_row_to_measurements(
                row,
                session_id=self.session_id,
                source_id=self.source_id,
                prev_sim_time_s=prev_sim_time,
            )
            yield ReplayFrame(frame_index=idx, raw_row=dict(row), measurements=meas)


def _sha256_bytes(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    txt = str(val).strip()
    if txt == "":
        return None
    try:
        num = float(txt)
    except ValueError:
        return None
    return num if math.isfinite(num) else None


def verify_manifest_artifacts(session_dir: Path, manifest: dict[str, Any]) -> dict[str, bool]:
    """Verify SHA-256 checksums for declared artifacts without mutating session files."""
    results: dict[str, bool] = {}
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict):
        return results

    for art_key, spec in artifacts.items():
        if not isinstance(spec, dict):
            continue
        rel_path = spec.get("path")
        expected_sha = spec.get("sha256")
        if not rel_path or not expected_sha:
            continue
        target = session_dir / str(rel_path)
        if not target.exists() or not target.is_file():
            results[str(art_key)] = False
        else:
            results[str(art_key)] = (_sha256_bytes(target).lower() == str(expected_sha).lower())

    return results


def assess_session_integrity(
    session_dir: Path,
    *,
    stall_threshold_s: float = 1.5,
    jump_threshold_s: float = 1.0,
) -> SessionIntegrityReport:
    """Assess session integrity, clock progression/stalls/resets, channel quality, and eligibility."""
    if stall_threshold_s <= 0.0:
        raise ValueError("stall_threshold_s must be positive")
    if jump_threshold_s <= 0.0:
        raise ValueError("jump_threshold_s must be positive")

    manifest_path = session_dir / "manifest.json"
    csv_path = session_dir / "raw_telemetry.csv"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    session_id = str(manifest.get("session_id") or session_dir.name)
    provenance_category = str(manifest.get("provenance_category") or "UNKNOWN")
    source_id = provenance_category if provenance_category != "UNKNOWN" else DEFAULT_SOURCE_ID
    observational_only = bool(manifest.get("observational_only", True))
    physical_engine_validated = bool(manifest.get("physical_engine_validated", False))

    checksum_status = verify_manifest_artifacts(session_dir, manifest)

    with csv_path.open("r", newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))

    row_count = len(rows)
    mono_times: list[float | None] = [_parse_float(r.get("mono_elapsed_s")) for r in rows]
    valid_mono = [m for m in mono_times if m is not None]
    actual_host_duration_s = (
        round(max(valid_mono) - min(valid_mono), 6) if len(valid_mono) >= 2 else None
    )
    effective_cadence_hz = (
        round((row_count - 1) / actual_host_duration_s, 3)
        if (actual_host_duration_s and actual_host_duration_s > 0 and row_count > 1)
        else None
    )

    clock_events: list[ClockEvent] = []
    all_measurements: list[CanonicalMeasurement] = []
    prev_sim_time: float | None = None
    stall_start_mono: float | None = None
    in_sustained_stall = False
    valid_source_times: list[float] = []

    for idx, row in enumerate(rows):
        row_meas, next_sim = map_telemetry_row_to_measurements(
            row,
            session_id=session_id,
            source_id=source_id,
            prev_sim_time_s=prev_sim_time,
        )
        all_measurements.extend(row_meas)

        mono_now = mono_times[idx]
        src_now = _parse_float(row.get("sim_time_raw"))
        if src_now is None:
            src_now = _parse_float(row.get("sim_time_total_sec__val"))

        if src_now is None:
            stall_start_mono = None
            in_sustained_stall = False
            clock_events.append(
                ClockEvent(
                    row_index=idx,
                    event_type=ClockEventType.MISSING_SOURCE_CLOCK,
                    mono_elapsed_s=mono_now,
                    source_time_s=None,
                    detail="sim_time unavailable or non-numeric",
                )
            )
        else:
            valid_source_times.append(src_now)
            if prev_sim_time is None:
                clock_events.append(
                    ClockEvent(
                        row_index=idx,
                        event_type=ClockEventType.NORMAL,
                        mono_elapsed_s=mono_now,
                        source_time_s=src_now,
                        detail="initial source timestamp",
                    )
                )
            else:
                delta_src = src_now - prev_sim_time
                if delta_src < 0.0:
                    stall_start_mono = None
                    in_sustained_stall = False
                    clock_events.append(
                        ClockEvent(
                            row_index=idx,
                            event_type=ClockEventType.CLOCK_RESET,
                            mono_elapsed_s=mono_now,
                            source_time_s=src_now,
                            delta_source_s=round(delta_src, 6),
                            detail="source clock moved backward",
                        )
                    )
                elif delta_src == 0.0:
                    if stall_start_mono is None:
                        stall_start_mono = mono_now if mono_now is not None else float(idx)
                    elapsed_stall = (
                        (mono_now - stall_start_mono)
                        if (mono_now is not None and stall_start_mono is not None)
                        else 0.0
                    )
                    if elapsed_stall >= stall_threshold_s:
                        in_sustained_stall = True
                        clock_events.append(
                            ClockEvent(
                                row_index=idx,
                                event_type=ClockEventType.SUSTAINED_STALL,
                                mono_elapsed_s=mono_now,
                                source_time_s=src_now,
                                delta_source_s=0.0,
                                stalled_duration_s=round(elapsed_stall, 6),
                                detail="source clock unchanged across sustained interval",
                            )
                        )
                    else:
                        clock_events.append(
                            ClockEvent(
                                row_index=idx,
                                event_type=ClockEventType.SINGLE_REPEAT,
                                mono_elapsed_s=mono_now,
                                source_time_s=src_now,
                                delta_source_s=0.0,
                                stalled_duration_s=round(elapsed_stall, 6),
                                detail="repeated source timestamp within stall threshold",
                            )
                        )
                else:
                    if in_sustained_stall:
                        clock_events.append(
                            ClockEvent(
                                row_index=idx,
                                event_type=ClockEventType.RECOVERY,
                                mono_elapsed_s=mono_now,
                                source_time_s=src_now,
                                delta_source_s=round(delta_src, 6),
                                detail="source clock resumed progression after sustained stall",
                            )
                        )
                    elif delta_src > jump_threshold_s:
                        clock_events.append(
                            ClockEvent(
                                row_index=idx,
                                event_type=ClockEventType.CLOCK_JUMP,
                                mono_elapsed_s=mono_now,
                                source_time_s=src_now,
                                delta_source_s=round(delta_src, 6),
                                detail="source clock jumped forward above gap threshold",
                            )
                        )
                    else:
                        clock_events.append(
                            ClockEvent(
                                row_index=idx,
                                event_type=ClockEventType.NORMAL,
                                mono_elapsed_s=mono_now,
                                source_time_s=src_now,
                                delta_source_s=round(delta_src, 6),
                            )
                        )
                    stall_start_mono = None
                    in_sustained_stall = False

        prev_sim_time = next_sim

    channel_summaries = summarize_measurements(all_measurements)

    # Build contiguous usability intervals based on sustained stalls / resets / missing clock
    intervals: list[TimeInterval] = []
    if row_count > 0:
        def _row_usable(ev: ClockEvent) -> tuple[bool, str]:
            if ev.event_type == ClockEventType.SUSTAINED_STALL:
                return False, "sustained_source_clock_stall"
            if ev.event_type == ClockEventType.CLOCK_RESET:
                return False, "source_clock_reset"
            if ev.event_type == ClockEventType.MISSING_SOURCE_CLOCK:
                return False, "missing_source_clock"
            return True, "nominal_progression"

        cur_usable, cur_reason = _row_usable(clock_events[0])
        cur_start = mono_times[0] if mono_times[0] is not None else 0.0
        cur_end = cur_start
        cur_count = 1

        for idx in range(1, row_count):
            u, rsn = _row_usable(clock_events[idx])
            m_val = mono_times[idx] if mono_times[idx] is not None else cur_end
            if u == cur_usable and rsn == cur_reason:
                cur_end = m_val
                cur_count += 1
            else:
                intervals.append(
                    TimeInterval(
                        start_mono_s=round(cur_start, 6),
                        end_mono_s=round(cur_end, 6),
                        usable=cur_usable,
                        reason=cur_reason,
                        row_count=cur_count,
                    )
                )
                cur_usable, cur_reason = u, rsn
                cur_start = m_val
                cur_end = m_val
                cur_count = 1

        intervals.append(
            TimeInterval(
                start_mono_s=round(cur_start, 6),
                end_mono_s=round(cur_end, 6),
                usable=cur_usable,
                reason=cur_reason,
                row_count=cur_count,
            )
        )

    checksums_ok = all(checksum_status.values()) if checksum_status else True
    has_sustained_stall = any(e.event_type == ClockEventType.SUSTAINED_STALL for e in clock_events)
    has_reset = any(e.event_type == ClockEventType.CLOCK_RESET for e in clock_events)
    has_invalid_or_missing_rows = any(
        (stats.get("invalid", 0) > 0) or (stats.get("missing", 0) > 0)
        for stats in channel_summaries.values()
    )

    replay_reasons: list[str] = []
    if row_count == 0:
        replay_reasons.append("zero_rows_recorded")
    if not checksums_ok:
        replay_reasons.append("artifact_checksum_mismatch")

    thermal_reasons: list[str] = list(replay_reasons)
    if has_sustained_stall:
        thermal_reasons.append("sustained_source_clock_stall_detected")
    if has_reset:
        thermal_reasons.append("source_clock_reset_detected")
    if has_invalid_or_missing_rows:
        thermal_reasons.append("missing_or_invalid_channel_observations_present")

    rpm_stats = channel_summaries.get("engine_rpm [rpm]")
    rpm_has_nonzero = bool(
        rpm_stats
        and rpm_stats.get("max") is not None
        and rpm_stats.get("min") is not None
        and abs(float(rpm_stats["max"]) - float(rpm_stats["min"])) > 1.0
    )

    mech_reasons: list[str] = list(thermal_reasons)
    if not rpm_has_nonzero:
        mech_reasons.append("insufficient_rotational_speed_variation")

    task_eligibility = {
        "replay_testing": len(replay_reasons) == 0,
        "thermal_baseline_training": len(thermal_reasons) == 0,
        "mechanical_dsp_training": len(mech_reasons) == 0,
    }

    return SessionIntegrityReport(
        session_id=session_id,
        source_id=source_id,
        provenance_category=provenance_category,
        observational_only=observational_only,
        physical_engine_validated=physical_engine_validated,
        row_count=row_count,
        actual_host_duration_s=actual_host_duration_s,
        effective_cadence_hz=effective_cadence_hz,
        source_time_start_s=valid_source_times[0] if valid_source_times else None,
        source_time_end_s=valid_source_times[-1] if valid_source_times else None,
        checksum_status=checksum_status,
        clock_events=clock_events,
        channel_summaries=channel_summaries,
        intervals=intervals,
        task_eligibility=task_eligibility,
        rejection_reasons={
            "replay_testing": replay_reasons,
            "thermal_baseline_training": thermal_reasons,
            "mechanical_dsp_training": mech_reasons,
        },
    )


def build_pilot_freeze_fixture_session(target_dir: Path) -> Path:
    """Create a lightweight synthetic session fixture reproducing the pilot clock-freeze pattern."""
    session_dir = target_dir / "xp12_freeze_fixture"
    session_dir.mkdir(parents=True, exist_ok=True)

    header = (
        "sample_idx,recv_utc_iso,mono_elapsed_s,sim_time_raw,"
        "rpm_cockpit__val,rpm_cockpit__status,rpm_cockpit__dims,"
        "cht_cockpit__val,cht_cockpit__status,cht_cockpit__dims\n"
    )
    rows: list[str] = [header]
    for idx in range(12):
        mono = round(idx * 0.25, 6)
        if idx < 5:
            sim_t = round(111.13483 + idx * 0.27, 5)
            rpm_v = round(0.002 * (idx - 2), 6)
            cht_v = round(224.5 - idx * 0.05, 4)
        else:
            sim_t = 121.72138
            rpm_v = 0.000703
            cht_v = 223.0103
        rows.append(
            f"{idx},2026-11-28T15:06:27Z,{mono},{sim_t},"
            f"{rpm_v},OK,list_len_16,{cht_v},OK,list_len_16\n"
        )

    csv_path = session_dir / "raw_telemetry.csv"
    csv_path.write_text("".join(rows), encoding="utf-8")

    reg_path = session_dir / "dataref_registry.json"
    reg_path.write_text("[]", encoding="utf-8")

    manifest: dict[str, Any] = {
        "manifest_schema": "pistonsense.raw_recording_manifest.v0.1-draft",
        "session_id": "xp12_freeze_fixture",
        "observational_only": True,
        "physical_engine_validated": False,
        "provenance_category": "SIMULATED_NATIVE_XPLANE12",
        "aircraft_label": "EXPERIMENTAL_PISTON_SURROGATE",
        "engine_configuration_note": "ROTAX_914_SURROGATE_UNVERIFIED",
        "artifacts": {
            "registry_json": {"path": "dataref_registry.json", "sha256": _sha256_bytes(reg_path)},
            "raw_telemetry_csv": {"path": "raw_telemetry.csv", "sha256": _sha256_bytes(csv_path)},
        },
    }
    (session_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return session_dir