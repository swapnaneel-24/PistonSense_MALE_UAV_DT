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


def _require_strict_int(val: Any, field_name: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val < 0:
        raise ValueError(f"{field_name} must be a non-negative int, got {val!r}")
    return int(val)


def _optional_finite_float(val: Any, field_name: str) -> float | None:
    if val is None:
        return None
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
        raise ValueError(f"{field_name} must be a finite number or None, got {val!r}")
    return float(val)


def _validate_observational_scope(report: SessionIntegrityReport, edge_summaries: Sequence[EdgeHealthSummary]) -> None:
    if getattr(report, "observational_only", None) is not True:
        raise ValueError(f"Scope violation in report '{report.session_id}': observational_only must be True")
    if getattr(report, "physical_engine_validated", None) is not False:
        raise ValueError(f"Scope violation in report '{report.session_id}': physical_engine_validated must be False")
    for idx, s in enumerate(edge_summaries):
        if getattr(s, "observational_only", None) is not True:
            raise ValueError(f"Scope violation in edge summary[{idx}]: observational_only must be True")
        if getattr(s, "physical_engine_validated", None) is not False:
            raise ValueError(f"Scope violation in edge summary[{idx}]: physical_engine_validated must be False")


def build_gcs_session_digest(
    *,
    report: SessionIntegrityReport,
    edge_summaries: Sequence[EdgeHealthSummary],
) -> GcsSessionDigest:
    """Aggregate Edge window summaries with session integrity metadata for ground inspection."""
    _validate_observational_scope(report, edge_summaries)

    for s in edge_summaries:
        if not isinstance(s, EdgeHealthSummary):
            raise ValueError(f"Expected EdgeHealthSummary instance, got {type(s).__name__}")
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
        if not isinstance(s.state, EdgeHealthState):
            raise ValueError(f"Invalid EdgeHealthState on window[{idx}]: {s.state!r}")
        if not isinstance(s.data_quality, EdgeDataQuality):
            raise ValueError(f"Invalid EdgeDataQuality on window[{idx}]: {s.data_quality!r}")
        if not isinstance(s.advisory_evidence, EdgeAdvisoryEvidence):
            raise ValueError(f"Invalid EdgeAdvisoryEvidence on window[{idx}]: {s.advisory_evidence!r}")
        if not isinstance(s.assessment_applicability, EdgeAssessmentApplicability):
            raise ValueError(f"Invalid EdgeAssessmentApplicability on window[{idx}]: {s.assessment_applicability!r}")
        if not isinstance(s.mechanical_status, EdgeMechanicalStatus):
            raise ValueError(f"Invalid EdgeMechanicalStatus on window[{idx}]: {s.mechanical_status!r}")

        w_valid = _require_strict_int(s.valid_residual_count, f"window[{idx}].valid_residual_count")
        w_non_valid = _require_strict_int(s.non_valid_residual_count, f"window[{idx}].non_valid_residual_count")
        w_max_res = _optional_finite_float(s.max_abs_residual_deg_c, f"window[{idx}].max_abs_residual_deg_c")
        w_cf = _optional_finite_float(s.crest_factor_value, f"window[{idx}].crest_factor_value")

        st_val = s.state.value
        dq_val = s.data_quality.value
        adv_val = s.advisory_evidence.value
        app_val = s.assessment_applicability.value
        mech_val = s.mechanical_status.value

        state_counts[st_val] = state_counts.get(st_val, 0) + 1
        dq_counts[dq_val] = dq_counts.get(dq_val, 0) + 1
        adv_counts[adv_val] = adv_counts.get(adv_val, 0) + 1
        app_counts[app_val] = app_counts.get(app_val, 0) + 1
        mech_counts[mech_val] = mech_counts.get(mech_val, 0) + 1

        valid_res_total += w_valid
        non_valid_res_total += w_non_valid

        if w_max_res is not None:
            peak_res = w_max_res if peak_res is None else max(peak_res, w_max_res)
        if w_cf is not None:
            peak_cf = w_cf if peak_cf is None else max(peak_cf, w_cf)

        w_reasons = [str(rsn) for rsn in s.reasons]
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
                "max_abs_residual_deg_c": w_max_res,
                "crest_factor_value": w_cf,
                "reasons": w_reasons,
            }
        )

    event_counts: dict[str, int] = {}
    for ev in report.clock_events:
        ev_type = getattr(ev, "event_type", ev)
        ev_name = str(getattr(ev_type, "value", ev_type))
        event_counts[ev_name] = event_counts.get(ev_name, 0) + 1

    rej_reasons: dict[str, list[str]] = {
        str(k): [str(item) for item in v] for k, v in sorted((report.rejection_reasons or {}).items())
    }
    seq_issues = tuple(str(x) for x in (report.sequence_issues or ()))

    for task, elig in sorted((report.task_eligibility or {}).items()):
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
        task_eligibility=dict(report.task_eligibility or {}),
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
    """Render a deterministic Markdown summary of a GcsSessionDigest."""
    lines = [
        f"# GCS Observational Digest \u2014 `{digest.session_id}`",
        f"- **Provenance Category:** `{digest.provenance_category}`",
        f"- **Configuration ID:** `{digest.configuration_id}`",
        f"- **Observational Only:** `{digest.observational_only}`",
        f"- **Physical Engine Validated:** `{digest.physical_engine_validated}`",
        f"- **Windows Evaluated:** `{digest.window_count}`",
        f"- **Residual Counts:** valid=`{digest.total_valid_residuals}`, non_valid=`{digest.total_non_valid_residuals}`",
        f"- **Peak |Residual| (deg_C):** `{digest.peak_abs_residual_deg_c}`",
        f"- **Peak Crest Factor:** `{digest.peak_crest_factor}`",
        "## Edge State & Evidence Counts",
        f"- **Health States:** `{json.dumps(digest.state_counts, sort_keys=True)}`",
        f"- **Data Quality:** `{json.dumps(digest.data_quality_counts, sort_keys=True)}`",
        f"- **Advisory Evidence:** `{json.dumps(digest.advisory_evidence_counts, sort_keys=True)}`",
        f"- **Applicability:** `{json.dumps(digest.applicability_counts, sort_keys=True)}`",
        f"- **Mechanical Status:** `{json.dumps(digest.mechanical_status_counts, sort_keys=True)}`",
        "## Window Assessments",
    ]
    if digest.window_statuses:
        for w in digest.window_statuses:
            lines.append(
                f"- Window `{w.get('window_index')}`: state=`{w.get('state')}`, "
                f"quality=`{w.get('data_quality')}`, evidence=`{w.get('advisory_evidence')}`, "
                f"applicability=`{w.get('assessment_applicability')}`, mech=`{w.get('mechanical_status')}`"
            )
    else:
        lines.append("- None")
    lines.append("## Integrity & Traceability")
    lines.append(f"- **Clock Event Counts:** `{json.dumps(digest.integrity_event_counts, sort_keys=True)}`")
    lines.append(f"- **Sequence Issues:** `{list(digest.sequence_issues)}`")
    lines.append(f"- **Rejection Reasons:** `{json.dumps(digest.rejection_reasons, sort_keys=True)}`")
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
