from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from pistonsense.contracts import (
    CanonicalMeasurement,
    ProvenanceCategory,
    QualityStatus,
    ShaftReference,
    TimestampBundle,
)


def l0_row_to_measurements(
    row: dict[str, object],
    *,
    session_id: str,
    source_id: str = "l0_numerical_sim_v0.1.0",
) -> list[CanonicalMeasurement]:
    """Convert a single L0 observation row into canonical measurements (truth excluded)."""
    t_s = float(row["t_sec"])
    ts = TimestampBundle(
        source_time_s=t_s,
        mono_elapsed_s=t_s,
        clock_domain="source_time_s",
        continuity_segment_id=f"{session_id}:seg0",
        observed_time_s=t_s,
        available_time_s=t_s,
    )
    common = dict(
        provenance=ProvenanceCategory.EMULATED,
        quality=QualityStatus.VALID,
        timestamps=ts,
        source_id=source_id,
        session_id=session_id,
    )
    return [
        CanonicalMeasurement(
            signal_id="engine_rpm",
            value=float(row["rpm"]),
            unit="rpm",
            shaft_reference=ShaftReference.CRANKSHAFT,
            **common,
        ),
        CanonicalMeasurement(
            signal_id="cht_deg_c",
            value=float(row["temp_slow_c"]),
            unit="deg_C",
            **common,
        ),
    ]


def load_l0_observations_as_measurements(
    run_dir: Path,
    *,
    session_id: str | None = None,
) -> list[CanonicalMeasurement]:
    """Load observations.json from an L0 bundle without reading reference_truth.json."""
    obs_path = run_dir / "observations.json"
    rows = json.loads(obs_path.read_text(encoding="utf-8"))
    sid = session_id or run_dir.name
    out: list[CanonicalMeasurement] = []
    for row in rows:
        out.extend(l0_row_to_measurements(row, session_id=sid))
    return out


def iter_l0_measurements(run_dir: Path, *, session_id: str | None = None) -> Iterable[CanonicalMeasurement]:
    return iter(load_l0_observations_as_measurements(run_dir, session_id=session_id))
