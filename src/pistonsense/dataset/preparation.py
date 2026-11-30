"""Deterministic offline dataset preparation and partitioning (Task B-06)."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from typing import Iterable, Sequence

from pistonsense.contracts import CanonicalMeasurement, QualityStatus
from pistonsense.integrity import SessionIntegrityReport


@dataclass(frozen=True)
class SessionCandidate:
    """Candidate session paired with its integrity report and optional parent/source lineage."""

    session_id: str
    lineage_id: str
    report: SessionIntegrityReport
    measurements: tuple[CanonicalMeasurement, ...] = ()


@dataclass(frozen=True)
class DatasetPartition:
    """Session-grouped dataset split preserving lineage isolation."""

    train: list[SessionCandidate]
    validation: list[SessionCandidate]
    test: list[SessionCandidate]


@dataclass(frozen=True)
class CausalWindow:
    """Causal observation window [start_time_s, end_time_s] with no future look-ahead."""

    session_id: str
    window_index: int
    start_time_s: float
    end_time_s: float
    measurements: tuple[CanonicalMeasurement, ...]
    valid_count_by_signal: dict[str, int]
    non_valid_count_by_signal: dict[str, int]


def select_eligible_sessions(
    candidates: Iterable[SessionCandidate],
    *,
    task: str,
    allow_synthetic_fixtures: bool = False,
) -> tuple[list[SessionCandidate], list[tuple[str, list[str]]]]:
    """Filter candidate sessions for a target task without mutating or zero-filling data.

    Returns (eligible_candidates, rejected_with_reasons).
    """
    eligible: list[SessionCandidate] = []
    rejected: list[tuple[str, list[str]]] = []

    for cand in candidates:
        reasons: list[str] = []
        if task not in cand.report.task_eligibility:
            reasons.append(f"unknown_task_profile:{task}")
        elif not cand.report.task_eligibility[task]:
            reasons.extend(cand.report.rejection_reasons.get(task, ["ineligible_for_task"]))

        if not cand.report.observational_only:
            reasons.append("not_observational_only")

        is_fixture = "SYNTHETIC" in cand.report.provenance_category.upper()
        if is_fixture and not allow_synthetic_fixtures:
            reasons.append("synthetic_fixture_excluded_from_dataset")

        if reasons:
            rejected.append((cand.session_id, reasons))
        else:
            eligible.append(cand)

    return eligible, rejected


def _lineage_bucket(lineage_id: str, seed: int) -> float:
    digest = hashlib.sha256(f"{seed}:{lineage_id}".encode("utf-8")).digest()
    int_val = int.from_bytes(digest[:8], byteorder="big")
    return int_val / float(2**64)


def partition_sessions_by_lineage(
    candidates: Sequence[SessionCandidate],
    *,
    train_ratio: float = 0.70,
    val_ratio: float = 0.15,
    seed: int = 42,
) -> DatasetPartition:
    """Group sessions by lineage_id so related recordings never split across train/val/test."""
    if not (0.0 < train_ratio < 1.0) or not (0.0 <= val_ratio < 1.0) or (train_ratio + val_ratio >= 1.0):
        raise ValueError("Invalid split ratios: require 0 < train_ratio, 0 <= val_ratio, and train_ratio + val_ratio < 1.0")

    grouped: dict[str, list[SessionCandidate]] = {}
    for cand in sorted(candidates, key=lambda c: (c.lineage_id, c.session_id)):
        grouped.setdefault(cand.lineage_id, []).append(cand)

    train: list[SessionCandidate] = []
    validation: list[SessionCandidate] = []
    test: list[SessionCandidate] = []

    for lineage_id in sorted(grouped.keys()):
        bucket = _lineage_bucket(lineage_id, seed)
        members = grouped[lineage_id]
        if bucket < train_ratio:
            train.extend(members)
        elif bucket < (train_ratio + val_ratio):
            validation.extend(members)
        else:
            test.extend(members)

    return DatasetPartition(train=train, validation=validation, test=test)


def _obs_time_s(m: CanonicalMeasurement) -> float | None:
    if m.timestamps.source_time_s is not None and math.isfinite(m.timestamps.source_time_s):
        return m.timestamps.source_time_s
    if m.timestamps.mono_elapsed_s is not None and math.isfinite(m.timestamps.mono_elapsed_s):
        return m.timestamps.mono_elapsed_s
    return None


def build_causal_windows(
    session_id: str,
    measurements: Sequence[CanonicalMeasurement],
    *,
    window_duration_s: float,
    step_s: float,
    start_time_s: float | None = None,
    end_time_s: float | None = None,
) -> list[CausalWindow]:
    """Build causal sliding windows [w_start, w_end] preserving non-VALID items as None (no zero-fill)."""
    if window_duration_s <= 0.0 or not math.isfinite(window_duration_s):
        raise ValueError("window_duration_s must be positive and finite")
    if step_s <= 0.0 or not math.isfinite(step_s):
        raise ValueError("step_s must be positive and finite")

    timed_items: list[tuple[float, CanonicalMeasurement]] = []
    for m in measurements:
        t = _obs_time_s(m)
        if t is not None:
            timed_items.append((t, m))

    if not timed_items:
        return []

    timed_items.sort(key=lambda pair: pair[0])
    min_t = start_time_s if start_time_s is not None else timed_items[0][0]
    max_t = end_time_s if end_time_s is not None else timed_items[-1][0]
    if not math.isfinite(min_t) or not math.isfinite(max_t) or max_t < min_t:
        raise ValueError("Invalid start_time_s / end_time_s window bounds")

    windows: list[CausalWindow] = []
    w_idx = 0
    cur_end = min_t + window_duration_s

    while cur_end <= max_t + 1e-12:
        w_start = cur_end - window_duration_s
        in_win = tuple(m for t, m in timed_items if (w_start - 1e-12) <= t <= (cur_end + 1e-12))

        valid_counts: dict[str, int] = {}
        non_valid_counts: dict[str, int] = {}
        for m in in_win:
            if m.quality == QualityStatus.VALID and m.value is not None:
                valid_counts[m.signal_id] = valid_counts.get(m.signal_id, 0) + 1
            else:
                non_valid_counts[m.signal_id] = non_valid_counts.get(m.signal_id, 0) + 1

        windows.append(
            CausalWindow(
                session_id=session_id,
                window_index=w_idx,
                start_time_s=round(w_start, 6),
                end_time_s=round(cur_end, 6),
                measurements=in_win,
                valid_count_by_signal=valid_counts,
                non_valid_count_by_signal=non_valid_counts,
            )
        )
        w_idx += 1
        cur_end += step_s

    return windows