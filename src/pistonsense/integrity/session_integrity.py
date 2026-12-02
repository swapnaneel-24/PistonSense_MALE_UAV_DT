"""Session integrity, clock/quality assessment, deterministic fixtures, and replay (Task B-04R)."""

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
    resolve_manifest_provenance,
    summarize_measurements,
)
from pistonsense.contracts import CanonicalMeasurement, ProvenanceCategory, QualityStatus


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

    start_mono_s: float | None
    end_mono_s: float | None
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
    checksum_status: dict[str, bool | None]
    host_clock_issues: list[str]
    clock_events: list[ClockEvent]
    channel_summaries: dict[str, dict[str, Any]]
    intervals: list[TimeInterval]
    task_eligibility: dict[str, bool]
    configuration_id: str | None = None
    rejection_reasons: dict[str, list[str]] = field(default_factory=dict)
    sequence_issues: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ReplayFrame:
    """Deterministic playback frame preserving original ordering, timing, and canonical items."""

    frame_index: int
    raw_row: dict[str, str]
    measurements: list[CanonicalMeasurement]
    source_time_s: float | None = None
    mono_elapsed_s: float | None = None
    clock_event: ClockEventType = ClockEventType.NORMAL
    continuity_segment_id: str | None = None
    timing_quality: QualityStatus = QualityStatus.VALID


class MeasurementProvider(Protocol):
    """Replaceable read-only measurement source interface for live or replay execution."""

    def frames(self) -> Iterator[ReplayFrame]:
        ...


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


def _parse_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    txt = str(val).strip()
    if txt == "":
        return None
    try:
        return int(txt)
    except ValueError:
        return None


def verify_manifest_artifacts(
    session_dir: Path,
    manifest: dict[str, Any],
    *,
    required_artifacts: tuple[str, ...] = ("raw_telemetry_csv",),
) -> dict[str, bool | None]:
    """Verify SHA-256 checksums for declared artifacts without mutating session files.

    Binds raw_telemetry_csv verification directly to session_dir / 'raw_telemetry.csv'.
    Returns True (verified), False (mismatch/missing/invalid path), or None (unverified/absent).
    """
    results: dict[str, bool | None] = {}
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict) or not artifacts:
        for req in required_artifacts:
            results[req] = None
        return results

    resolved_root = session_dir.resolve()
    canonical_csv = (session_dir / "raw_telemetry.csv").resolve()

    for art_key, spec in artifacts.items():
        key = str(art_key)
        if not isinstance(spec, dict):
            results[key] = None
            continue
        rel_path = spec.get("path")
        expected_sha = spec.get("sha256")
        if not rel_path or not expected_sha:
            results[key] = None
            continue
        rel_obj = Path(str(rel_path))
        if rel_obj.is_absolute():
            results[key] = False
            continue
        target = (session_dir / rel_obj).resolve()
        if resolved_root not in target.parents or not target.exists() or not target.is_file():
            results[key] = False
            continue
        if key == "raw_telemetry_csv" and target != canonical_csv:
            results[key] = False
            continue
        results[key] = (_sha256_bytes(target).lower() == str(expected_sha).lower())

    for req in required_artifacts:
        if req not in results:
            results[req] = None
    return results


def _detect_sequence_issues(rows: list[dict[str, str]]) -> list[str]:
    issues: list[str] = []
    prev_idx: int | None = None
    for pos, r in enumerate(rows):
        parsed = _parse_int(r.get("sample_idx"))
        if parsed is None:
            issues.append(f"missing_or_invalid_sample_idx_at_row:{pos}")
            continue
        if prev_idx is not None:
            if parsed == prev_idx:
                issues.append(f"duplicate_sample_idx:{parsed}_at_row:{pos}")
            elif parsed < prev_idx:
                issues.append(f"out_of_order_sample_idx:{parsed}_after_{prev_idx}_at_row:{pos}")
            elif parsed > prev_idx + 1:
                issues.append(f"gap_in_sample_idx:{prev_idx}_to_{parsed}_at_row:{pos}")
        prev_idx = parsed
    return issues


def assess_session_integrity(
    session_dir: Path,
    *,
    stall_threshold_s: float = 1.5,
    jump_threshold_s: float = 1.0,
    required_thermal_signals: tuple[str, ...] = ("cht_deg_c", "oat_deg_c"),
) -> SessionIntegrityReport:
    """Assess session integrity, clock progression/stalls/resets, channel quality, and eligibility."""
    if stall_threshold_s <= 0.0 or not math.isfinite(stall_threshold_s):
        raise ValueError("stall_threshold_s must be positive and finite")
    if jump_threshold_s <= 0.0 or not math.isfinite(jump_threshold_s):
        raise ValueError("jump_threshold_s must be positive and finite")

    manifest_path = session_dir / "manifest.json"
    csv_path = session_dir / "raw_telemetry.csv"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    session_id = str(manifest.get("session_id") or session_dir.name)
    provenance_category = str(manifest.get("provenance_category") or "UNKNOWN")
    raw_source_id = manifest.get("source_id")
    source_id = str(raw_source_id).strip() if raw_source_id else DEFAULT_SOURCE_ID
    cfg_raw = manifest.get("configuration_id")
    configuration_id = str(cfg_raw).strip() if cfg_raw else None
    raw_obs_only = manifest.get("observational_only", True)
    raw_phys_val = manifest.get("physical_engine_validated", False)
    if not isinstance(raw_obs_only, bool) or raw_obs_only is not True:
        raise ValueError(f"Manifest scope violation in '{session_id}': observational_only must be True, got {raw_obs_only!r}")
    if not isinstance(raw_phys_val, bool) or raw_phys_val is not False:
        raise ValueError(
            f"Manifest scope violation in '{session_id}': physical_engine_validated must be False, got {raw_phys_val!r}"
        )
    observational_only = True
    physical_engine_validated = False

    prov_enum = resolve_manifest_provenance(provenance_category)

    checksum_status = verify_manifest_artifacts(session_dir, manifest)

    with csv_path.open("r", newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))

    row_count = len(rows)
    sequence_issues = _detect_sequence_issues(rows)
    mono_times: list[float | None] = [_parse_float(r.get("mono_elapsed_s")) for r in rows]
    host_clock_issues: list[str] = []

    missing_mono_count = sum(1 for m in mono_times if m is None)
    if missing_mono_count > 0:
        host_clock_issues.append(f"missing_mono_elapsed_s_rows:{missing_mono_count}")

    nonmonotonic_host = False
    prev_mono_valid: float | None = None
    for m in mono_times:
        if m is not None:
            if prev_mono_valid is not None and m < prev_mono_valid:
                nonmonotonic_host = True
            prev_mono_valid = m
    if nonmonotonic_host:
        host_clock_issues.append("nonmonotonic_host_elapsed_s")

    valid_mono = [m for m in mono_times if m is not None]
    actual_host_duration_s = (
        round(max(valid_mono) - min(valid_mono), 6)
        if (len(valid_mono) >= 2 and not nonmonotonic_host)
        else None
    )
    effective_cadence_hz = (
        round((row_count - 1) / actual_host_duration_s, 3)
        if (actual_host_duration_s and actual_host_duration_s > 0 and row_count > 1)
        else None
    )

    clock_events: list[ClockEvent] = []
    all_measurements: list[CanonicalMeasurement] = []
    prev_sim_time: float | None = None
    repeat_start_mono: float | None = None
    in_sustained_stall = False
    valid_source_times: list[float] = []

    for idx, row in enumerate(rows):
        row_meas, next_sim = map_telemetry_row_to_measurements(
            row,
            session_id=session_id,
            source_id=source_id,
            provenance=prov_enum,
            configuration_id=configuration_id,
            prev_sim_time_s=prev_sim_time,
        )
        all_measurements.extend(row_meas)

        mono_now = mono_times[idx]
        src_now = _parse_float(row.get("sim_time_raw"))
        if src_now is None:
            src_now = _parse_float(row.get("sim_time_total_sec__val"))

        if src_now is None:
            repeat_start_mono = None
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
                    repeat_start_mono = None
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
                    if repeat_start_mono is None:
                        repeat_start_mono = mono_now
                    elapsed_stall = (
                        round(mono_now - repeat_start_mono, 6)
                        if (mono_now is not None and repeat_start_mono is not None and mono_now >= repeat_start_mono)
                        else None
                    )
                    if elapsed_stall is not None and elapsed_stall >= stall_threshold_s:
                        in_sustained_stall = True
                        clock_events.append(
                            ClockEvent(
                                row_index=idx,
                                event_type=ClockEventType.SUSTAINED_STALL,
                                mono_elapsed_s=mono_now,
                                source_time_s=src_now,
                                delta_source_s=0.0,
                                stalled_duration_s=elapsed_stall,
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
                                stalled_duration_s=elapsed_stall,
                                detail="repeated source timestamp before sustained threshold",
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
                    repeat_start_mono = None
                    in_sustained_stall = False

        prev_sim_time = next_sim

    channel_summaries = summarize_measurements(all_measurements)

    # Retrospectively mark full sustained-stall runs (including onset row) as unusable offline
    stalled_row_indices: set[int] = set()
    sustained_indices = [e.row_index for e in clock_events if e.event_type == ClockEventType.SUSTAINED_STALL]
    for s_idx in sustained_indices:
        stalled_row_indices.add(s_idx)
        back = s_idx - 1
        while back >= 0 and clock_events[back].event_type == ClockEventType.SINGLE_REPEAT:
            stalled_row_indices.add(back)
            back -= 1

    intervals: list[TimeInterval] = []
    if row_count > 0:
        def _row_usable(i: int, ev: ClockEvent) -> tuple[bool, str]:
            if i in stalled_row_indices or ev.event_type == ClockEventType.SUSTAINED_STALL:
                return False, "sustained_source_clock_stall"
            if ev.event_type == ClockEventType.CLOCK_RESET:
                return False, "source_clock_reset"
            if ev.event_type == ClockEventType.CLOCK_JUMP:
                return False, "source_clock_jump_discontinuity"
            if ev.event_type == ClockEventType.MISSING_SOURCE_CLOCK:
                return False, "missing_source_clock"
            if mono_times[i] is None:
                return False, "missing_host_monotonic_time"
            return True, "nominal_progression"

        cur_usable, cur_reason = _row_usable(0, clock_events[0])
        cur_start = mono_times[0]
        cur_end = mono_times[0]
        cur_count = 1

        for idx in range(1, row_count):
            u, rsn = _row_usable(idx, clock_events[idx])
            m_val = mono_times[idx]
            if u == cur_usable and rsn == cur_reason:
                if m_val is not None:
                    cur_end = m_val
                cur_count += 1
            else:
                intervals.append(
                    TimeInterval(
                        start_mono_s=cur_start,
                        end_mono_s=cur_end,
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
                start_mono_s=cur_start,
                end_mono_s=cur_end,
                usable=cur_usable,
                reason=cur_reason,
                row_count=cur_count,
            )
        )

    raw_csv_checksum = checksum_status.get("raw_telemetry_csv")
    checksums_verified = raw_csv_checksum is True and all(v is not False for v in checksum_status.values())
    has_sustained_stall = len(stalled_row_indices) > 0
    has_reset = any(e.event_type == ClockEventType.CLOCK_RESET for e in clock_events)
    has_jump = any(e.event_type == ClockEventType.CLOCK_JUMP for e in clock_events)
    has_missing_clock = any(e.event_type == ClockEventType.MISSING_SOURCE_CLOCK for e in clock_events)
    has_invalid_or_missing_rows = any(
        (stats.get("invalid", 0) > 0) or (stats.get("missing", 0) > 0)
        for stats in channel_summaries.values()
    )

    replay_reasons: list[str] = []
    if row_count == 0:
        replay_reasons.append("zero_rows_recorded")
    if raw_csv_checksum is False or any(v is False for v in checksum_status.values()):
        replay_reasons.append("artifact_checksum_mismatch")
    elif not checksums_verified:
        replay_reasons.append("artifact_checksum_unverified")

    thermal_reasons: list[str] = list(replay_reasons)
    if missing_mono_count > 0:
        thermal_reasons.append("missing_host_monotonic_time")
    if nonmonotonic_host:
        thermal_reasons.append("nonmonotonic_host_clock")
    if has_sustained_stall:
        thermal_reasons.append("sustained_source_clock_stall_detected")
    if has_reset:
        thermal_reasons.append("source_clock_reset_detected")
    if has_jump:
        thermal_reasons.append("source_clock_jump_detected")
    if has_missing_clock:
        thermal_reasons.append("missing_source_clock_detected")
    if has_invalid_or_missing_rows:
        thermal_reasons.append("missing_or_invalid_channel_observations_present")

    present_sig_ids = {stats.get("signal_id") for stats in channel_summaries.values()}
    for req_sig in required_thermal_signals:
        if req_sig not in present_sig_ids:
            thermal_reasons.append(f"missing_required_thermal_channel:{req_sig}")
        else:
            matching = [
                s for s in channel_summaries.values() if s.get("signal_id") == req_sig and s.get("valid", 0) > 0
            ]
            if not matching:
                thermal_reasons.append(f"no_valid_thermal_observations:{req_sig}")

    rpm_stats = channel_summaries.get("engine_rpm [rpm]")
    rpm_active = bool(
        rpm_stats
        and rpm_stats.get("valid", 0) > 0
        and rpm_stats.get("max") is not None
        and float(rpm_stats["max"]) > 50.0
    )
    if not rpm_active:
        thermal_reasons.append("insufficient_active_engine_rpm_evidence")

    mech_reasons: list[str] = list(thermal_reasons)
    if not rpm_active:
        mech_reasons.append("no_active_rotational_speed_observed")
    mech_reasons.append("waveform_channel_not_present_in_macro_recording")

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
        host_clock_issues=host_clock_issues,
        clock_events=clock_events,
        channel_summaries=channel_summaries,
        intervals=intervals,
        task_eligibility=task_eligibility,
        configuration_id=configuration_id,
        rejection_reasons={
            "replay_testing": replay_reasons,
            "thermal_baseline_training": thermal_reasons,
            "mechanical_dsp_training": mech_reasons,
        },
        sequence_issues=sequence_issues,
    )


class SessionReplayEngine:
    """Deterministic replay engine supporting raw, retrospective offline-cleaned, and causal modes."""

    def __init__(
        self,
        session_dir: Path,
        *,
        quality_aware: bool = False,
        replay_mode: str | None = None,
        stall_threshold_s: float = 1.5,
        jump_threshold_s: float = 1.0,
    ) -> None:
        self.session_dir = session_dir
        if replay_mode is None:
            self.replay_mode = "offline_cleaned" if quality_aware else "raw_diagnostic"
        else:
            if replay_mode not in {"raw_diagnostic", "offline_cleaned", "causal"}:
                raise ValueError(f"Unsupported replay_mode: {replay_mode!r}")
            self.replay_mode = replay_mode
        self.quality_aware = self.replay_mode in {"offline_cleaned", "causal"}
        self.stall_threshold_s = stall_threshold_s
        self.jump_threshold_s = jump_threshold_s

        manifest_path = session_dir / "manifest.json"
        csv_path = session_dir / "raw_telemetry.csv"
        if not manifest_path.exists():
            raise FileNotFoundError(f"Missing manifest.json in {session_dir}")
        if not csv_path.exists():
            raise FileNotFoundError(f"Missing raw_telemetry.csv in {session_dir}")

        self.manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.session_id: str = str(self.manifest.get("session_id") or session_dir.name)
        raw_source_id = self.manifest.get("source_id")
        self.source_id: str = str(raw_source_id).strip() if raw_source_id else DEFAULT_SOURCE_ID
        cfg_raw = self.manifest.get("configuration_id")
        self.configuration_id: str | None = str(cfg_raw).strip() if cfg_raw else None
        self.provenance: ProvenanceCategory = resolve_manifest_provenance(self.manifest.get("provenance_category"))

        checksum_status = verify_manifest_artifacts(session_dir, self.manifest)
        if checksum_status.get("raw_telemetry_csv") is False or any(
            v is False for v in checksum_status.values()
        ):
            raise ValueError(f"Artifact checksum mismatch in session {session_dir}")

        with csv_path.open("r", newline="", encoding="utf-8") as fh:
            self._rows: list[dict[str, str]] = list(csv.DictReader(fh))

        self._retrospective_stalled_indices: set[int] = set()
        if self.replay_mode == "offline_cleaned" and self._rows:
            rep = assess_session_integrity(
                session_dir,
                stall_threshold_s=stall_threshold_s,
                jump_threshold_s=jump_threshold_s,
            )
            for idx, ev in enumerate(rep.clock_events):
                if ev.event_type == ClockEventType.SUSTAINED_STALL:
                    self._retrospective_stalled_indices.add(idx)
                    back = idx - 1
                    while back >= 0 and rep.clock_events[back].event_type == ClockEventType.SINGLE_REPEAT:
                        self._retrospective_stalled_indices.add(back)
                        back -= 1

    def frames(self) -> Iterator[ReplayFrame]:
        prev_sim_time: float | None = None
        repeat_start_mono: float | None = None
        was_stalled = False
        segment_idx = 0

        for idx, row in enumerate(self._rows):
            prior_src_t = prev_sim_time
            meas, next_sim = map_telemetry_row_to_measurements(
                row,
                session_id=self.session_id,
                source_id=self.source_id,
                provenance=self.provenance,
                configuration_id=self.configuration_id,
                prev_sim_time_s=prior_src_t,
            )

            src_now = _parse_float(row.get("sim_time_raw"))
            if src_now is None:
                src_now = _parse_float(row.get("sim_time_total_sec__val"))
            mono_now = _parse_float(row.get("mono_elapsed_s"))

            mark_stale_now = False
            causal_stalled_now = False
            if self.replay_mode == "offline_cleaned":
                mark_stale_now = idx in self._retrospective_stalled_indices
            elif self.replay_mode == "causal":
                if src_now is not None and prior_src_t is not None and src_now == prior_src_t:
                    if repeat_start_mono is None:
                        repeat_start_mono = mono_now
                    if (
                        mono_now is not None
                        and repeat_start_mono is not None
                        and (mono_now - repeat_start_mono) >= self.stall_threshold_s
                    ):
                        mark_stale_now = True
                        causal_stalled_now = True
                else:
                    repeat_start_mono = None

            if mark_stale_now:
                adjusted: list[CanonicalMeasurement] = []
                for m in meas:
                    if m.quality == QualityStatus.VALID:
                        extra_copy = dict(m.extra or {})
                        extra_copy["marked_stale_by_sustained_stall"] = True
                        extra_copy["replay_mode"] = self.replay_mode
                        adjusted.append(
                            CanonicalMeasurement(
                                signal_id=m.signal_id,
                                value=None,
                                unit=m.unit,
                                provenance=m.provenance,
                                quality=QualityStatus.STALE,
                                timestamps=m.timestamps,
                                source_id=m.source_id,
                                session_id=m.session_id,
                                shaft_reference=m.shaft_reference,
                                extra=extra_copy,
                            )
                        )
                    else:
                        adjusted.append(m)
                meas = adjusted

            frame_src_t: float | None = None
            frame_mono_t: float | None = mono_now
            for m in meas:
                if frame_src_t is None and m.timestamps.source_time_s is not None and math.isfinite(float(m.timestamps.source_time_s)):
                    frame_src_t = float(m.timestamps.source_time_s)
                if frame_mono_t is None and m.timestamps.mono_elapsed_s is not None and math.isfinite(float(m.timestamps.mono_elapsed_s)):
                    frame_mono_t = float(m.timestamps.mono_elapsed_s)

            if self.replay_mode == "causal":
                if frame_src_t is None:
                    ev_known = ClockEventType.MISSING_SOURCE_CLOCK
                    t_q = QualityStatus.MISSING
                    was_stalled = False
                elif causal_stalled_now:
                    ev_known = ClockEventType.SUSTAINED_STALL
                    t_q = QualityStatus.STALE
                    was_stalled = True
                elif prior_src_t is not None and frame_src_t == prior_src_t:
                    ev_known = ClockEventType.SINGLE_REPEAT
                    t_q = QualityStatus.VALID
                elif prior_src_t is not None and frame_src_t < prior_src_t:
                    ev_known = ClockEventType.CLOCK_RESET
                    t_q = QualityStatus.INVALID
                    was_stalled = False
                elif prior_src_t is not None and (frame_src_t - prior_src_t) > self.jump_threshold_s:
                    ev_known = ClockEventType.CLOCK_JUMP
                    t_q = QualityStatus.INVALID
                    was_stalled = False
                elif was_stalled:
                    ev_known = ClockEventType.RECOVERY
                    t_q = QualityStatus.VALID
                    was_stalled = False
                else:
                    ev_known = ClockEventType.NORMAL
                    t_q = QualityStatus.VALID
            else:
                ev_known = ClockEventType.SUSTAINED_STALL if mark_stale_now else ClockEventType.NORMAL
                t_q = QualityStatus.STALE if mark_stale_now else QualityStatus.VALID

            if idx > 0 and ev_known in {
                ClockEventType.SUSTAINED_STALL,
                ClockEventType.CLOCK_RESET,
                ClockEventType.CLOCK_JUMP,
                ClockEventType.MISSING_SOURCE_CLOCK,
                ClockEventType.RECOVERY,
            }:
                segment_idx += 1

            seg_id = f"{self.session_id}:seg_{segment_idx}"
            yield ReplayFrame(
                frame_index=idx,
                raw_row=dict(row),
                measurements=meas,
                source_time_s=frame_src_t,
                mono_elapsed_s=frame_mono_t,
                clock_event=ev_known,
                continuity_segment_id=seg_id,
                timing_quality=t_q,
            )

            if next_sim is not None and math.isfinite(float(next_sim)):
                prev_sim_time = float(next_sim)
            elif frame_src_t is not None:
                prev_sim_time = frame_src_t

def build_pilot_freeze_fixture_session(target_dir: Path) -> Path:
    """Create a synthetic development session fixture reproducing the pilot clock-freeze pattern."""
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
        "source_id": "synthetic_freeze_fixture",
        "configuration_id": "xp12_rotax914f_surrogate_v1_fixture",
        "development_only": True,
        "observational_only": True,
        "physical_engine_validated": False,
        "provenance_category": "SYNTHETIC_DEVELOPMENT_FIXTURE",
        "aircraft_label": "EXPERIMENTAL_PISTON_SURROGATE_FIXTURE",
        "engine_configuration_note": "ROTAX_914_SURROGATE_UNVERIFIED",
        "artifacts": {
            "registry_json": {"path": "dataref_registry.json", "sha256": _sha256_bytes(reg_path)},
            "raw_telemetry_csv": {"path": "raw_telemetry.csv", "sha256": _sha256_bytes(csv_path)},
        },
    }
    (session_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return session_dir