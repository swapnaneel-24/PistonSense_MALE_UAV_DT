"""Deterministic offline dataset preparation and partitioning (Task B-06)."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from typing import Iterable, Sequence

from pistonsense.contracts import CanonicalMeasurement, QualityStatus
from pistonsense.integrity import SessionIntegrityReport


ALLOWED_OPERATING_REGIMES: frozenset[str] = frozenset(
    {
        "stationary",
        "transient",
        "steady_state",
        "unspecified",
    }
)


@dataclass(frozen=True)
class SessionCandidate:
    """Candidate session paired with integrity report, lineage, and optional descriptive regime metadata."""

    session_id: str
    lineage_id: str
    report: SessionIntegrityReport
    measurements: tuple[CanonicalMeasurement, ...] = ()
    development_only: bool = False
    regime_label: str | None = None
    configuration_fingerprint: str | None = None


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


def validate_candidate_identities(candidates: Sequence[SessionCandidate]) -> None:
    """Validate session/lineage consistency across candidates and embedded measurements."""
    session_to_lineages: dict[str, set[str]] = {}
    for cand in candidates:
        if not cand.session_id or not cand.session_id.strip():
            raise ValueError("Candidate session_id must be non-empty")
        if not cand.lineage_id or not cand.lineage_id.strip():
            raise ValueError(f"Candidate '{cand.session_id}' missing non-empty lineage_id")
        if cand.report.session_id != cand.session_id:
            raise ValueError(
                f"Candidate session_id '{cand.session_id}' does not match report session_id '{cand.report.session_id}'"
            )
        session_to_lineages.setdefault(cand.session_id, set()).add(cand.lineage_id)
        if len(session_to_lineages[cand.session_id]) > 1:
            raise ValueError(
                f"Conflicting lineage_id values for session '{cand.session_id}': "
                f"{sorted(session_to_lineages[cand.session_id])}"
            )
        if cand.regime_label is not None:
            if not isinstance(cand.regime_label, str) or not cand.regime_label.strip():
                raise ValueError(f"Candidate '{cand.session_id}' has invalid regime_label: {cand.regime_label!r}")
            norm_regime = cand.regime_label.strip().lower()
            if norm_regime not in ALLOWED_OPERATING_REGIMES:
                raise ValueError(
                    f"Candidate '{cand.session_id}' has unsupported regime_label '{cand.regime_label}'; "
                    f"expected one of {sorted(ALLOWED_OPERATING_REGIMES)}"
                )
        if cand.configuration_fingerprint is not None:
            if not isinstance(cand.configuration_fingerprint, str) or not cand.configuration_fingerprint.strip():
                raise ValueError(
                    f"Candidate '{cand.session_id}' has invalid configuration_fingerprint: {cand.configuration_fingerprint!r}"
                )
        for m in cand.measurements:
            if m.session_id != cand.session_id:
                raise ValueError(
                    f"Measurement session_id '{m.session_id}' does not match candidate '{cand.session_id}'"
                )


def _is_development_fixture(cand: SessionCandidate) -> bool:
    if cand.development_only:
        return True
    if "FIXTURE" in cand.report.provenance_category.upper():
        return True
    return False


def select_eligible_sessions(
    candidates: Iterable[SessionCandidate],
    *,
    task: str,
    allow_synthetic_fixtures: bool = False,
    allowed_regimes: Sequence[str] | None = None,
) -> tuple[list[SessionCandidate], list[tuple[str, list[str]]]]:
    """Filter candidate sessions for a target task without mutating or zero-filling data.

    Returns (eligible_candidates, rejected_with_reasons).
    """
    cand_list = list(candidates)
    validate_candidate_identities(cand_list)

    eligible: list[SessionCandidate] = []
    rejected: list[tuple[str, list[str]]] = []

    for cand in cand_list:
        reasons: list[str] = []
        if task not in cand.report.task_eligibility:
            reasons.append(f"unknown_task_profile:{task}")
        elif not cand.report.task_eligibility[task]:
            explicit_reasons = cand.report.rejection_reasons.get(task)
            if explicit_reasons:
                reasons.extend(explicit_reasons)
            else:
                reasons.append("ineligible_for_task")

        if not cand.report.observational_only:
            reasons.append("not_observational_only")

        if _is_development_fixture(cand) and not allow_synthetic_fixtures:
            reasons.append("development_fixture_excluded_from_dataset")

        if allowed_regimes is not None:
            allowed_set = {r.strip().lower() for r in allowed_regimes if isinstance(r, str) and r.strip()}
            cand_regime = (cand.regime_label or "unspecified").strip().lower()
            if cand_regime not in allowed_set:
                reasons.append(f"regime_not_permitted:{cand_regime}")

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

    validate_candidate_identities(candidates)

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


def _obs_time_s(
    m: CanonicalMeasurement,
    *,
    clock_domain: str | None = None,
) -> float | None:
    if clock_domain == "mono_elapsed_s":
        if m.timestamps.mono_elapsed_s is not None and math.isfinite(m.timestamps.mono_elapsed_s):
            return m.timestamps.mono_elapsed_s
        return None
    if clock_domain == "source_time_s":
        if m.timestamps.source_time_s is not None and math.isfinite(m.timestamps.source_time_s):
            return m.timestamps.source_time_s
        return None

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
    clock_domain: str | None = None,
    continuity_segment_id: str | None = None,
) -> list[CausalWindow]:
    """Build causal sliding windows [w_start, w_end] preserving non-VALID items as None (no zero-fill).

    Enforces session match, optional continuity segment match, and availability-time causality
    (observations with available_time_s > window end are excluded from that window).
    """
    if not session_id or not session_id.strip():
        raise ValueError("session_id must be non-empty")
    if window_duration_s <= 0.0 or not math.isfinite(window_duration_s):
        raise ValueError("window_duration_s must be positive and finite")
    if step_s <= 0.0 or not math.isfinite(step_s):
        raise ValueError("step_s must be positive and finite")

    timed_items: list[tuple[float, CanonicalMeasurement]] = []
    for m in measurements:
        if m.session_id != session_id:
            raise ValueError(f"Measurement session_id '{m.session_id}' does not match '{session_id}'")
        if continuity_segment_id is not None and m.timestamps.continuity_segment_id is not None:
            if m.timestamps.continuity_segment_id != continuity_segment_id:
                continue
        t = _obs_time_s(m, clock_domain=clock_domain)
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
        in_win_list: list[CanonicalMeasurement] = []
        for t, m in timed_items:
            if not ((w_start - 1e-12) <= t <= (cur_end + 1e-12)):
                continue
            avail_t = m.timestamps.available_time_s
            avail_dom = m.timestamps.availability_clock_domain
            if (
                avail_t is not None
                and avail_dom in (None, "source_time_s", "emulated_source_time")
                and avail_t > (cur_end + 1e-12)
            ):
                continue
            in_win_list.append(m)

        in_win = tuple(in_win_list)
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