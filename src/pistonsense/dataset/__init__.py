"""Offline dataset eligibility gating, session-lineage partitioning, and causal windowing (Task B-06)."""

from pistonsense.dataset.preparation import (
    CausalWindow,
    DatasetPartition,
    SessionCandidate,
    build_causal_windows,
    partition_sessions_by_lineage,
    select_eligible_sessions,
)

__all__ = [
    "CausalWindow",
    "DatasetPartition",
    "SessionCandidate",
    "build_causal_windows",
    "partition_sessions_by_lineage",
    "select_eligible_sessions",
]