"""FinTrust Bank - fraud investigation case-management API.

FastAPI validates input, authenticates/authorizes users, persists cases,
exposes the review queue and audit views, and drives the selected agentic
runtime (LangGraph or Google ADK) behind one interface.

Governance: the system recommends review routes only. Refunds, freezes and
final fraud decisions do not exist in this API - every consequential action
is an analyst disposition on a recommended route.
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, status
from pydantic import BaseModel, Field

from . import config
from .audit import AuditLog
from .genai.intake import extract_complaint
from .genai.rag import PolicyRAG
from .models import (
    AnalystDisposition,
    CaseRecord,
    CaseStatus,
    ComplaintSubmission,
    ReviewRoute,
)
from .runtimes import InvestigationServices, get_runtime, runtime_names
from .security import User, get_current_user, require_role
from .store import CaseStore

app = FastAPI(
    title="FinTrust Fraud Investigation API",
    version="0.1.0",
    description=(
        "AI-assisted, human-governed dispute investigation. "
        "All data is fictional training data."
    ),
)

# Shared application state. Runtime instances are cached because LangGraph
# checkpoints and ADK sessions must persist between investigate and resume.
app.state.store = CaseStore()
app.state.audit = AuditLog()
app.state.services = InvestigationServices()
app.state.runtimes: dict = {}


def _store() -> CaseStore:
    return app.state.store


def _audit() -> AuditLog:
    return app.state.audit


def _runtime(name: str):
    if name not in app.state.runtimes:
        app.state.runtimes[name] = get_runtime(
            name, store=app.state.store, audit=app.state.audit,
            services=app.state.services,
        )
    return app.state.runtimes[name]


def _get_case_or_404(case_id: str) -> CaseRecord:
    case = _store().get(case_id)
    if not case:
        raise HTTPException(status_code=404, detail=f"Case {case_id} not found")
    return case


def _check_case_access(case: CaseRecord, user: User) -> None:
    if user.role == "customer" and user.user_id not in (
        case.customer_id,
        case.submitted_by,
    ):
        raise HTTPException(status_code=403, detail="Not your case")


# ---------------------------------------------------------------------------
# Health & metadata
# ---------------------------------------------------------------------------


@app.get("/health")
def health():
    return {"status": "ok", "runtimes": runtime_names()}


# ---------------------------------------------------------------------------
# Complaint intake
# ---------------------------------------------------------------------------


@app.post("/cases", status_code=status.HTTP_201_CREATED)
def create_case(
    submission: ComplaintSubmission,
    user: User = Depends(require_role("customer", "analyst", "admin")),
):
    # Any authenticated user may file a complaint for any customer (e.g. a
    # customer filing for a family member, or staff assisting a caller).
    # The filer's identity is kept on the case and in the audit trail.
    store, audit = _store(), _audit()

    if store.get(submission.case_id):
        raise HTTPException(409, f"Case {submission.case_id} already exists")

    case = CaseRecord(
        case_id=submission.case_id,
        customer_id=submission.customer_id,
        transaction_id=submission.transaction_id,
        submission=submission,
        submitted_by=user.user_id,
    )
    store.create(case)
    audit.record(case.case_id, user.user_id, "case.created", {
        "customer_id": case.customer_id,
        "transaction_id": case.transaction_id,
        "allegation_type": submission.allegation_type.value,
        "submitted_by": user.user_id,
    })

    # GenAI intake extraction into the constrained schema.
    case.intake = extract_complaint(submission)
    store.save(case)
    audit.record(case.case_id, "genai-intake", "intake.completed", {
        "allegation_category": case.intake.allegation_category.value,
        "validation_flags": case.intake.validation_flags,
        "model": case.intake.model,
    })
    return case


@app.post("/cases/{case_id}/investigate")
def investigate_case(
    case_id: str,
    runtime: str = Query(default=None),
    user: User = Depends(require_role("customer", "analyst", "admin")),
):
    case = _get_case_or_404(case_id)
    _check_case_access(case, user)
    if case.status == CaseStatus.AWAITING_REVIEW:
        raise HTTPException(409, "Case already awaiting human review")
    if case.status == CaseStatus.INVESTIGATING:
        raise HTTPException(409, "Investigation already in progress")
    if case.status == CaseStatus.ROUTED:
        raise HTTPException(409, "Case already routed")

    name = runtime or config.DEFAULT_RUNTIME
    if name not in runtime_names():
        raise HTTPException(400, f"Unknown runtime '{name}'")

    rt = _runtime(name)
    case.runtime = name
    case.status = CaseStatus.INVESTIGATING
    _store().save(case)
    _audit().record(case_id, user.user_id, "investigation.started",
                    {"runtime": name})

    try:
        report = rt.investigate(case)
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return {
        "case_id": case_id,
        "status": "AWAITING_REVIEW",
        "report": report,
    }


# ---------------------------------------------------------------------------
# Case views
# ---------------------------------------------------------------------------


@app.get("/cases")
def list_cases(
    status_filter: Optional[CaseStatus] = Query(default=None, alias="status"),
    user: User = Depends(get_current_user),
):
    cases = _store().list(status=status_filter)
    if user.role == "customer":
        cases = [
            c for c in cases
            if user.user_id in (c.customer_id, c.submitted_by)
        ]
    return cases


@app.get("/cases/{case_id}")
def get_case(case_id: str, user: User = Depends(get_current_user)):
    case = _get_case_or_404(case_id)
    _check_case_access(case, user)
    return case


@app.get("/cases/{case_id}/report")
def get_report(case_id: str, user: User = Depends(get_current_user)):
    case = _get_case_or_404(case_id)
    _check_case_access(case, user)
    if not case.report:
        raise HTTPException(404, "No report yet; run investigation first")
    return case.report


# ---------------------------------------------------------------------------
# Human review
# ---------------------------------------------------------------------------


@app.get("/review/queue")
def review_queue(user: User = Depends(require_role("analyst", "admin"))):
    return [
        {
            "case_id": c.case_id,
            "customer_id": c.customer_id,
            "transaction_id": c.transaction_id,
            "priority": c.report.priority if c.report else None,
            "recommended_route": (
                c.report.recommended_route if c.report else None
            ),
            "runtime": c.runtime,
        }
        for c in _store().review_queue()
    ]


class DispositionRequest(BaseModel):
    """What the analyst submits; analyst identity comes from auth, never the
    request body."""

    action: Literal["approve", "reject"]
    rationale: str = Field(min_length=5)
    override_route: Optional[ReviewRoute] = None


@app.post("/cases/{case_id}/disposition")
def record_disposition(
    case_id: str,
    body: DispositionRequest,
    user: User = Depends(require_role("analyst")),
):
    case = _get_case_or_404(case_id)
    if case.status != CaseStatus.AWAITING_REVIEW:
        raise HTTPException(
            409, f"Case is {case.status.value}; not awaiting review"
        )
    if not case.runtime:
        raise HTTPException(409, "Case has no investigation runtime")

    disposition = AnalystDisposition(
        analyst_id=user.user_id,
        action=body.action,
        rationale=body.rationale,
        override_route=body.override_route,
    )
    rt = _runtime(case.runtime)
    try:
        updated = rt.resume_after_review(case_id, disposition)
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return updated


# ---------------------------------------------------------------------------
# Audit views
# ---------------------------------------------------------------------------


@app.get("/cases/{case_id}/audit")
def case_audit(
    case_id: str, user: User = Depends(require_role("analyst", "admin"))
):
    _get_case_or_404(case_id)
    return _audit().for_case(case_id)


@app.get("/audit/verify")
def verify_audit(user: User = Depends(require_role("admin"))):
    return {"chain_valid": _audit().verify_chain()}


# ---------------------------------------------------------------------------
# Policy browsing / retrieval demo
# ---------------------------------------------------------------------------


@app.get("/policies/documents")
def policy_documents(user: User = Depends(get_current_user)):
    return app.state.services.policies.documents()


@app.get("/policies/search")
def policy_search(
    q: str = Query(min_length=3),
    user: User = Depends(require_role("analyst", "admin")),
):
    rag = PolicyRAG(app.state.services.policies)
    return rag.retrieve(q)
