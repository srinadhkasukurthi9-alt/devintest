"""Shared domain models for the fraud investigation system.

These schemas are the contract between the API layer, the GenAI layer, both
investigation runtimes (LangGraph and Google ADK) and the audit trail. All
records are fictional training data.
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    import uuid

    return f"{prefix}-{uuid.uuid4().hex[:12].upper()}"


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class AllegationType(str, Enum):
    unauthorized = "unauthorized"
    duplicate = "duplicate"
    suspicious_payment = "suspicious_payment"
    unknown = "unknown"


class ReviewRoute(str, Enum):
    """Review routes an analyst can approve. None of these move money or make
    a final fraud decision - they only route the case for further work."""

    escalate_full_fraud_review = "escalate_full_fraud_review"
    route_to_dispute_ops = "route_to_dispute_ops"
    request_customer_verification = "request_customer_verification"
    standard_dispute_processing = "standard_dispute_processing"
    manual_review_insufficient_evidence = "manual_review_insufficient_evidence"


class Priority(str, Enum):
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"


class CaseStatus(str, Enum):
    INTAKE = "INTAKE"
    INVESTIGATING = "INVESTIGATING"
    AWAITING_REVIEW = "AWAITING_REVIEW"
    ROUTED = "ROUTED"
    RETURNED_FOR_ANALYSIS = "RETURNED_FOR_ANALYSIS"


class DeviceStatus(str, Enum):
    recognized = "recognized"
    unrecognized = "unrecognized"
    unknown = "unknown"


class AuthStatus(str, Enum):
    confirmed = "confirmed"
    pending = "pending"
    failed = "failed"
    unavailable = "unavailable"


# ---------------------------------------------------------------------------
# Intake
# ---------------------------------------------------------------------------


class ComplaintSubmission(BaseModel):
    """What a customer submits through the banking portal / chatbot."""

    case_id: str = Field(min_length=1)
    customer_id: str = Field(min_length=1)
    transaction_id: str = Field(min_length=1)
    complaint_text: str = Field(min_length=5)
    allegation_type: AllegationType = AllegationType.unknown
    reported_location: Optional[str] = None
    customer_confirmed: bool = False
    channel: Optional[str] = None


class IntakeExtraction(BaseModel):
    """Constrained output of the GenAI complaint intake step."""

    allegation_category: AllegationType
    summary: str
    structured_facts: dict[str, Any] = Field(default_factory=dict)
    unknown_fields: list[str] = Field(default_factory=list)
    validation_flags: list[str] = Field(default_factory=list)
    model: str = "heuristic-intake-v1"


# ---------------------------------------------------------------------------
# Evidence
# ---------------------------------------------------------------------------


class TransactionRecord(BaseModel):
    transaction_id: str
    customer_id: str
    amount: float
    currency: str = "INR"
    channel: str
    merchant: str
    location: Optional[str] = None
    timestamp: str
    status: str
    device_fingerprint: Optional[str] = None


class TransactionEvidence(BaseModel):
    found: bool
    transaction: Optional[TransactionRecord] = None
    source_id: str


class DeviceEvidence(BaseModel):
    status: DeviceStatus
    fingerprint: Optional[str] = None
    detail: str = ""
    source_id: str


class AuthEvidence(BaseModel):
    status: AuthStatus
    method: Optional[str] = None
    events: list[dict[str, Any]] = Field(default_factory=list)
    detail: str = ""
    source_id: str


class DisputeHistoryEntry(BaseModel):
    case_id: str
    transaction_id: str
    allegation_type: str
    outcome: str
    filed_at: str


class HistoryEvidence(BaseModel):
    customer_id: str
    prior_disputes: list[DisputeHistoryEntry] = Field(default_factory=list)
    source_id: str

    @property
    def count(self) -> int:
        return len(self.prior_disputes)


class EvidenceBundle(BaseModel):
    transaction: TransactionEvidence
    device: DeviceEvidence
    auth: AuthEvidence
    history: HistoryEvidence
    collected_source_ids: list[str] = Field(default_factory=list)


class RiskAssessment(BaseModel):
    """Indicators and contradictions. Never a final fraud verdict."""

    indicators: list[str] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Policy retrieval
# ---------------------------------------------------------------------------


class PolicyCitation(BaseModel):
    doc_id: str
    version: str
    section: str
    chunk_id: str
    passage: str
    score: float


class PolicyFindings(BaseModel):
    citations: list[PolicyCitation] = Field(default_factory=list)
    abstained: bool = False
    abstain_reason: Optional[str] = None
    query: str = ""


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


class RecommendationReport(BaseModel):
    """Normalized, evidence-backed recommendation. `human_review_required` is
    always True: the runtime recommends a route, an analyst decides."""

    recommended_route: ReviewRoute
    priority: Priority
    rationale: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    policy_citations: list[PolicyCitation] = Field(default_factory=list)
    policy_abstained: bool = False
    human_review_required: bool = True
    generated_by: str
    generated_at: datetime = Field(default_factory=utcnow)


class AnalystDisposition(BaseModel):
    """The consequential decision - made only by an authorized analyst."""

    analyst_id: str
    action: Literal["approve", "reject"]
    rationale: str
    override_route: Optional[ReviewRoute] = None
    decided_at: datetime = Field(default_factory=utcnow)


# ---------------------------------------------------------------------------
# Case record & audit
# ---------------------------------------------------------------------------


class CaseRecord(BaseModel):
    case_id: str
    customer_id: str
    transaction_id: str
    submission: ComplaintSubmission
    submitted_by: Optional[str] = None  # authenticated user who filed the case
    status: CaseStatus = CaseStatus.INTAKE
    runtime: Optional[str] = None
    intake: Optional[IntakeExtraction] = None
    evidence: Optional[EvidenceBundle] = None
    risk: Optional[RiskAssessment] = None
    policy_findings: Optional[PolicyFindings] = None
    report: Optional[RecommendationReport] = None
    disposition: Optional[AnalystDisposition] = None
    final_route: Optional[ReviewRoute] = None
    checkpoint_ref: Optional[str] = None  # langgraph thread / adk session id
    audit_event_ids: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class AuditEvent(BaseModel):
    event_id: str
    ts: datetime
    case_id: str
    actor: str
    event_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    prev_hash: str = ""
    hash: str = ""
