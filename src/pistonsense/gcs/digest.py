"""Read-only GCS observational digest builder over integrity and Edge window summaries."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Sequence

from pistonsense.edge import EdgeHealthState, EdgeHealthSummary
from pistonsense.integrity import SessionIntegrityReport


@dataclass(frozen=True)
class GcsSessionDigest:
    """Observational ground-side rollup (strictly non-controlling and non-validated)."""

    session_id: str
    provenance_category: str
    configuration_id: str | None
    observational_only: bool
    physical_engine_validated: bool
    task_eligibility: dict[str, bool]
    window_count: int
    state_counts: dict[str, int]
    total_valid_residuals: int
    total_non_valid_residuals: int
    peak_abs_residual_deg_c: float | None
    peak_crest_factor: float | None
    advisory_notes: tuple[str, ...]


def build_gcs_session_digest(
    *,
    report: SessionIntegrityReport,
    edge_summaries: Sequence[EdgeHealthSummary],
) -> GcsSessionDigest:
    """Aggregate Edge window summaries with session integrity metadata for ground inspection."""
    for s in edge_summaries:
        if s.session_id != report.session_id:
            raise ValueError(
                f"Edge summary session_id '{s.session_id}' does not match report '{report.session_id}'"
            )

    state_counts: dict[str, int] = {st.value: 0 for st in EdgeHealthState}
    valid_res_total = 0
    non_valid_res_total = 0
    peak_res: float | None = None
    peak_cf: float | None = None
    notes: list[str] = []

    for s in edge_summaries:
        state_counts[s.state.value] = state_counts.get(s.state.value, 0) + 1
        valid_res_total += s.valid_residual_count
        non_valid_res_total += s.non_valid_residual_count
        if s.max_abs_residual_deg_c is not None and math.isfinite(float(s.max_abs_residual_deg_c)):
            val = float(s.max_abs_residual_deg_c)
            peak_res = val if peak_res is None else max(peak_res, val)
        if s.crest_factor_value is not None and math.isfinite(float(s.crest_factor_value)):
            cf = float(s.crest_factor_value)
            peak_cf = cf if peak_cf is None else max(peak_cf, cf)
        for rsn in s.reasons:
            if rsn not in notes:
                notes.append(rsn)

    for task, elig in sorted(report.task_eligibility.items()):
        if not elig:
            notes.append(f"task_ineligible:{task}")

    return GcsSessionDigest(
        session_id=report.session_id,
        provenance_category=report.provenance_category,
        configuration_id=report.configuration_id,
        observational_only=True,
        physical_engine_validated=False,
        task_eligibility=dict(report.task_eligibility),
        window_count=len(edge_summaries),
        state_counts=state_counts,
        total_valid_residuals=valid_res_total,
        total_non_valid_residuals=non_valid_res_total,
        peak_abs_residual_deg_c=round(peak_res, 4) if peak_res is not None else None,
        peak_crest_factor=round(peak_cf, 6) if peak_cf is not None else None,
        advisory_notes=tuple(notes),
    )


def render_gcs_digest_markdown(digest: GcsSessionDigest) -> str:
    """Render a deterministic Markdown summary of a GcsSessionDigest."""
    lines = [
        f"# GCS Observational Digest — `{digest.session_id}`",
        f"- **Provenance Category:** `{digest.provenance_category}`",
        f"- **Configuration ID:** `{digest.configuration_id}`",
        f"- **Observational Only:** `{digest.observational_only}`",
        f"- **Physical Engine Validated:** `{digest.physical_engine_validated}`",
        f"- **Windows Evaluated:** `{digest.window_count}`",
        f"- **Residual Counts:** valid=`{digest.total_valid_residuals}`, non_valid=`{digest.total_non_valid_residuals}`",
        f"- **Peak |Residual| (deg_C):** `{digest.peak_abs_residual_deg_c}`",
        f"- **Peak Crest Factor:** `{digest.peak_crest_factor}`",
        "## Edge State Counts",
    ]
    for k, v in sorted(digest.state_counts.items()):
        lines.append(f"- `{k}`: `{v}`")
    lines.append("## Task Eligibility")
    for k, v in sorted(digest.task_eligibility.items()):
        lines.append(f"- `{k}`: `{v}`")
    lines.append("## Advisory & Gating Notes")
    if digest.advisory_notes:
        for n in digest.advisory_notes:
            lines.append(f"- `{n}`")
    else:
        lines.append("- None")
    return "\n".join(lines) + "\n"