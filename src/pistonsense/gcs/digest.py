"""Read-only GCS observational digest builder over integrity and Edge window summaries."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
from typing import Any, Sequence

from pistonsense.edge import (
    EdgeAdvisoryEvidence,
    EdgeAssessmentApplicability,
    EdgeDataQuality,
    EdgeHealthState,
    EdgeHealthSummary,
    EdgeMechanicalStatus,
)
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
    data_quality_counts: dict[str, int]
    advisory_evidence_counts: dict[str, int]
    applicability_counts: dict[str, int]
    mechanical_status_counts: dict[str, int]
    total_valid_residuals: int
    total_non_valid_residuals: int
    peak_abs_residual_deg_c: float | None
    peak_crest_factor: float | None
    advisory_notes: tuple[str, ...]
    window_statuses: tuple[dict[str, Any], ...] = ()
    integrity_event_counts: dict[str, int] = field(default_factory=dict)
    rejection_reasons: dict[str, list[str]] = field(default_factory=dict)
    sequence_issues: tuple[str, ...] = ()


def _enum_val(val: Any, default: str) -> str:
    if val is None:
        return default
    return str(getattr(val, "value", val))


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
    dq_counts: dict[str, int] = {dq.value: 0 for dq in EdgeDataQuality}
    adv_counts: dict[str, int] = {ae.value: 0 for ae in EdgeAdvisoryEvidence}
    app_counts: dict[str, int] = {ap.value: 0 for ap in EdgeAssessmentApplicability}
    mech_counts: dict[str, int] = {ms.value: 0 for ms in EdgeMechanicalStatus}

    valid_res_total = 0
    non_valid_res_total = 0
    peak_res: float | None = None
    peak_cf: float | None = None
    notes: list[str] = []
    window_records: list[dict[str, Any]] = []

    for idx, s in enumerate(edge_summaries):
        st_val = _enum_val(getattr(s, "state", None), EdgeHealthState.INSUFFICIENT_DATA.value)
        dq_val = _enum_val(getattr(s, "data_quality", None), EdgeDataQuality.INSUFFICIENT.value)
        adv_val = _enum_val(getattr(s, "advisory_evidence", None), EdgeAdvisoryEvidence.NONE.value)
        app_val = _enum_val(
            getattr(s, "assessment_applicability", None),
            EdgeAssessmentApplicability.INSUFFICIENT.value,
        )
        mech_val = _enum_val(getattr(s, "mechanical_status", None), EdgeMechanicalStatus.NOT_PROVIDED.value)

        state_counts[st_val] = state_counts.get(st_val, 0) + 1
        dq_counts[dq_val] = dq_counts.get(dq_val, 0) + 1
        adv_counts[adv_val] = adv_counts.get(adv_val, 0) + 1
        app_counts[app_val] = app_counts.get(app_val, 0) + 1
        mech_counts[mech_val] = mech_counts.get(mech_val, 0) + 1

        w_valid = int(getattr(s, "valid_residual_count", 0))
        w_non_valid = int(getattr(s, "non_valid_residual_count", 0))
        valid_res_total += w_valid
        non_valid_res_total += w_non_valid

        w_max_res = getattr(s, "max_abs_residual_deg_c", None)
        if w_max_res is not None and not isinstance(w_max_res, bool) and math.isfinite(float(w_max_res)):
            val: float | None = float(w_max_res)
            peak_res = val if peak_res is None else max(peak_res, val)
        else:
            val = None

        w_cf = getattr(s, "crest_factor_value", None)
        if w_cf is not None and not isinstance(w_cf, bool) and math.isfinite(float(w_cf)):
            cf: float | None = float(w_cf)
            peak_cf = cf if peak_cf is None else max(peak_cf, cf)
        else:
            cf = None

        w_reasons = list(getattr(s, "reasons", ()) or ())
        for rsn in w_reasons:
            if rsn not in notes:
                notes.append(rsn)

        window_records.append(
            {
                "window_index": idx,
                "session_id": s.session_id,
                "state": st_val,
                "data_quality": dq_val,
                "advisory_evidence": adv_val,
                "assessment_applicability": app_val,
                "mechanical_status": mech_val,
                "valid_residual_count": w_valid,
                "non_valid_residual_count": w_non_valid,
                "max_abs_residual_deg_c": val,
                "crest_factor_value": cf,
                "reasons": w_reasons,
            }
        )

    event_counts: dict[str, int] = {}
    for ev in getattr(report, "clock_events", ()) or ():
        ev_name = _enum_val(getattr(ev, "event_type", ev), "UNKNOWN")
        event_counts[ev_name] = event_counts.get(ev_name, 0) + 1

    rej_reasons: dict[str, list[str]] = {
        str(k): list(v) for k, v in sorted((getattr(report, "rejection_reasons", None) or {}).items())
    }
    seq_issues = tuple(str(x) for x in (getattr(report, "sequence_issues", None) or ()))

    for task, elig in sorted((getattr(report, "task_eligibility", None) or {}).items()):
        if not elig:
            tag = f"task_ineligible:{task}"
            if tag not in notes:
                notes.append(tag)

    return GcsSessionDigest(
        session_id=report.session_id,
        provenance_category=report.provenance_category,
        configuration_id=report.configuration_id,
        observational_only=True,
        physical_engine_validated=False,
        task_eligibility=dict(getattr(report, "task_eligibility", None) or {}),
        window_count=len(edge_summaries),
        state_counts=state_counts,
        data_quality_counts=dq_counts,
        advisory_evidence_counts=adv_counts,
        applicability_counts=app_counts,
        mechanical_status_counts=mech_counts,
        total_valid_residuals=valid_res_total,
        total_non_valid_residuals=non_valid_res_total,
        peak_abs_residual_deg_c=peak_res,
        peak_crest_factor=peak_cf,
        advisory_notes=tuple(notes),
        window_statuses=tuple(window_records),
        integrity_event_counts=event_counts,
        rejection_reasons=rej_reasons,
        sequence_issues=seq_issues,
    )


def render_gcs_digest_markdown(digest: GcsSessionDigest) -> str:
    """Render a deterministic human-readable markdown digest preserving observational boundaries."""
    lines = [
        f"# GCS Observational Digest — `{digest.session_id}`",
        "",
        f"- **Provenance:** `{digest.provenance_category}`",
        f"- **Configuration:** `{digest.configuration_id or 'none'}`",
        f"- **Observational Only:** `{digest.observational_only}`",
        f"- **Physical Engine Validated:** `{digest.physical_engine_validated}`",
        f"- **Windows:** `{digest.window_count}`",
        (
            f"- **Valid Residuals:** `{digest.total_valid_residuals}` | "
            f"**Non-Valid Residuals:** `{digest.total_non_valid_residuals}`"
        ),
        f"- **Peak |Residual| (deg_C):** `{digest.peak_abs_residual_deg_c}`",
        f"- **Peak Crest Factor:** `{digest.peak_crest_factor}`",
        "",
        "## Edge State & Evidence Counts",
        f"- **Health States:** `{json.dumps(digest.state_counts, sort_keys=True)}`",
        f"- **Data Quality:** `{json.dumps(digest.data_quality_counts, sort_keys=True)}`",
        f"- **Advisory Evidence:** `{json.dumps(digest.advisory_evidence_counts, sort_keys=True)}`",
        f"- **Applicability:** `{json.dumps(digest.applicability_counts, sort_keys=True)}`",
        f"- **Mechanical Status:** `{json.dumps(digest.mechanical_status_counts, sort_keys=True)}`",
        "",
        "## Integrity & Traceability",
        f"- **Clock Event Counts:** `{json.dumps(digest.integrity_event_counts, sort_keys=True)}`",
        f"- **Sequence Issues:** `{list(digest.sequence_issues)}`",
        f"- **Rejection Reasons:** `{json.dumps(digest.rejection_reasons, sort_keys=True)}`",
        f"- **Task Eligibility:** `{json.dumps(digest.task_eligibility, sort_keys=True)}`",
        "",
        "## Advisory Notes",
    ]
    if digest.advisory_notes:
        for n in digest.advisory_notes:
            lines.append(f"- {n}")
    else:
        lines.append("- none")
    sep = "\n"
    return sep.join(lines) + sep