"""Shared finalize step: apply an analyst disposition to a case.

Used by both runtimes. Enforces the governance rule that only an analyst
decision changes case routing - the runtimes themselves can never reach a
routed state.
"""
from __future__ import annotations

from ..audit import AuditLog
from ..models import AnalystDisposition, CaseRecord, CaseStatus


def apply_disposition(
    case: CaseRecord,
    disposition: AnalystDisposition,
    audit: AuditLog,
    actor: str,
) -> CaseRecord:
    case.disposition = disposition

    if disposition.action == "approve":
        route = disposition.override_route or (
            case.report.recommended_route if case.report else None
        )
        case.final_route = route
        case.status = CaseStatus.ROUTED
        audit.record(
            case.case_id,
            disposition.analyst_id,
            "disposition.approved",
            {
                "rationale": disposition.rationale,
                "route": route.value if route else None,
                "via_runtime": actor,
            },
        )
        audit.record(
            case.case_id,
            disposition.analyst_id,
            "case.routed",
            {"final_route": route.value if route else None},
        )
    else:
        case.status = CaseStatus.RETURNED_FOR_ANALYSIS
        audit.record(
            case.case_id,
            disposition.analyst_id,
            "disposition.rejected",
            {
                "rationale": disposition.rationale,
                "override_route": (
                    disposition.override_route.value
                    if disposition.override_route
                    else None
                ),
                "via_runtime": actor,
            },
        )
    return case
