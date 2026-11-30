"""Transparent mechanical statistical & shaft-order baseline helpers (Task B-08)."""

from __future__ import annotations

import math
from typing import Sequence

from pistonsense.contracts import ShaftReference


def compute_rms(samples: Sequence[float]) -> float | None:
    """Compute root-mean-square amplitude; returns None for empty or non-finite sequences."""
    if not samples:
        return None
    vals: list[float] = []
    for s in samples:
        if isinstance(s, bool) or not isinstance(s, (int, float)) or not math.isfinite(float(s)):
            return None
        vals.append(float(s))
    mean_sq = sum(v * v for v in vals) / len(vals)
    return math.sqrt(mean_sq)


def compute_crest_factor(samples: Sequence[float], *, eps: float = 1e-12) -> float | None:
    """Compute peak / RMS crest factor; returns None if RMS is near zero or invalid."""
    rms = compute_rms(samples)
    if rms is None or rms <= eps:
        return None
    peak = max(abs(float(s)) for s in samples)
    return peak / rms


def gearbox_order_ratios(
    *,
    gear_ratio_crank_to_prop: float = 2.43,
    blade_count: int = 2,
    shaft_reference: ShaftReference = ShaftReference.UNSPECIFIED,
) -> dict[str, float] | None:
    """Return nominal shaft/blade order ratios relative to crankshaft when shaft is known.

    Returns None when shaft_reference is UNSPECIFIED so unspecified shaft semantics are not guessed.
    """
    if shaft_reference == ShaftReference.UNSPECIFIED:
        return None
    if gear_ratio_crank_to_prop <= 0.0 or not math.isfinite(gear_ratio_crank_to_prop):
        raise ValueError("gear_ratio_crank_to_prop must be positive and finite")
    if blade_count <= 0:
        raise ValueError("blade_count must be positive")

    return {
        "crank_order": 1.0,
        "prop_shaft_order_wrt_crank": 1.0 / gear_ratio_crank_to_prop,
        "blade_passing_order_wrt_crank": float(blade_count) / gear_ratio_crank_to_prop,
    }