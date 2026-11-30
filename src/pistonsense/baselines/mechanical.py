"""Transparent mechanical statistical & shaft-order baseline helpers (Task B-08)."""

from __future__ import annotations

import math
from typing import Sequence

from pistonsense.contracts import ShaftReference


def compute_rms(samples: Sequence[float]) -> float | None:
    """Compute overflow-safe root-mean-square amplitude; returns None for empty/non-finite inputs."""
    if not samples:
        return None
    vals: list[float] = []
    max_abs = 0.0
    for s in samples:
        if isinstance(s, bool) or not isinstance(s, (int, float)) or not math.isfinite(float(s)):
            return None
        v = float(s)
        vals.append(v)
        av = abs(v)
        if av > max_abs:
            max_abs = av

    if max_abs == 0.0:
        return 0.0

    # Scale by max_abs to avoid squaring overflow on large finite floats
    scaled_mean_sq = sum((v / max_abs) ** 2 for v in vals) / len(vals)
    return max_abs * math.sqrt(scaled_mean_sq)


def compute_crest_factor(samples: Sequence[float], *, eps: float = 1e-12) -> float | None:
    """Compute peak / RMS crest factor; validates eps and returns None if RMS <= eps."""
    if isinstance(eps, bool) or not isinstance(eps, (int, float)) or not math.isfinite(float(eps)) or float(eps) <= 0.0:
        raise ValueError(f"eps must be a positive finite number, got {eps!r}")

    rms = compute_rms(samples)
    if rms is None or rms <= float(eps):
        return None
    peak = max(abs(float(s)) for s in samples)
    return peak / rms


def gearbox_order_ratios(
    *,
    gear_ratio_crank_to_prop: float,
    blade_count: int,
    input_shaft_reference: ShaftReference,
) -> dict[str, float] | None:
    """Compute kinematic shaft/blade order ratios relative to crankshaft and input shaft.

    Returns None when input_shaft_reference is UNSPECIFIED so shaft semantics are never guessed.
    """
    if not isinstance(input_shaft_reference, ShaftReference):
        raise ValueError(f"input_shaft_reference must be a ShaftReference enum, got {input_shaft_reference!r}")
    if input_shaft_reference == ShaftReference.UNSPECIFIED:
        return None
    if input_shaft_reference not in {ShaftReference.CRANKSHAFT, ShaftReference.PROPELLER}:
        raise ValueError(f"Unsupported input_shaft_reference for gearbox order conversion: {input_shaft_reference.value}")
    if (
        isinstance(gear_ratio_crank_to_prop, bool)
        or not isinstance(gear_ratio_crank_to_prop, (int, float))
        or not math.isfinite(float(gear_ratio_crank_to_prop))
        or float(gear_ratio_crank_to_prop) <= 0.0
    ):
        raise ValueError("gear_ratio_crank_to_prop must be positive and finite")
    if isinstance(blade_count, bool) or not isinstance(blade_count, int) or blade_count <= 0:
        raise ValueError("blade_count must be a positive integer")

    g = float(gear_ratio_crank_to_prop)
    b = float(blade_count)
    scale_to_crank = 1.0 if input_shaft_reference == ShaftReference.CRANKSHAFT else g

    return {
        "crank_order_wrt_crank": 1.0,
        "prop_shaft_order_wrt_crank": 1.0 / g,
        "blade_passing_order_wrt_crank": b / g,
        "crank_order_wrt_input_shaft": scale_to_crank,
        "prop_shaft_order_wrt_input_shaft": scale_to_crank / g,
        "blade_passing_order_wrt_input_shaft": (scale_to_crank * b) / g,
    }