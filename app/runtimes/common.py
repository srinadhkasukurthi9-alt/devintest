"""Shared investigation pipeline used by both runtimes.

These are the "approved read-only tool" functions the specialist agents call:
evidence collection, risk reconciliation, policy retrieval and normalized
report construction. Keeping the domain logic here (and the orchestration in
each runtime) is what makes LangGraph-vs-ADK parity meaningful: the same
tools, orchestrated two different ways.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .. import config
from ..genai.intake import extract_complaint
from ..genai.rag import PolicyRAG
from ..models import (
    AllegationType,
    AuthEvidence,
    AuthStatus,
    CaseRecord,
    DeviceEvidence,
    DeviceStatus,
    EvidenceBundle,
    HistoryEvidence,
    IntakeExtraction,
    PolicyFindings,
    Priority,
    RecommendationReport,
    ReviewRoute,
    RiskAssessment,
    TransactionEvidence,
)
from ..services import (
    AuthService,
    DeviceService,
    HistoryService,
    PolicyService,
    TransactionService,
)


@dataclass
class InvestigationServices:
    """Container for the approved read-only services and GenAI components."""

    transactions: TransactionService = field(default_factory=TransactionService)
    devices: DeviceService = field(default_factory=DeviceService)
    auth: AuthService = field(default_factory=AuthService)
    history: HistoryService = field(default_factory=HistoryService)
    policies: PolicyService = field(default_factory=PolicyService)

    @property
    def rag(self) -> PolicyRAG:
        return PolicyRAG(self.policies)


# ---------------------------------------------------------------------------
# Step 1 - intake (GenAI extraction into constrained schema)
# ---------------------------------------------------------------------------


def run_intake(case: CaseRecord) -> IntakeExtraction:
    if case.intake is not None:
        return case.intake
    return extract_complaint(case.submission)


# ---------------------------------------------------------------------------
# Step 2 - evidence collection (read-only tools)
# ---------------------------------------------------------------------------


def _safe(call, fallback):
    """Run a read-only tool call; on outage return the fallback evidence
    object so the investigation degrades to 'missing evidence' instead of
    crashing. The failure is visible via the fallback's detail field."""
    try:
        return call()
    except Exception as e:
        if "detail" in fallback.model_fields:
            fallback.detail = (
                f"{fallback.detail} [service error: {type(e).__name__}]"
            ).strip()
        return fallback


def collect_evidence(
    case: CaseRecord, services: InvestigationServices
) -> EvidenceBundle:
    sub = case.submission
    short_txn = sub.transaction_id.removeprefix("TXN-")

    txn_ev = _safe(
        lambda: services.transactions.get_transaction(sub.transaction_id),
        TransactionEvidence(found=False, source_id=f"EVD-TXN-{short_txn}"),
    )
    fingerprint = txn_ev.transaction.device_fingerprint if txn_ev.transaction else None
    device_ev = _safe(
        lambda: services.devices.check_device(sub.customer_id, fingerprint),
        DeviceEvidence(
            status=DeviceStatus.unknown,
            detail="device service unavailable",
            source_id=f"EVD-DEV-{sub.customer_id}",
        ),
    )
    auth_ev = _safe(
        lambda: services.auth.get_auth_evidence(sub.transaction_id),
        AuthEvidence(
            status=AuthStatus.unavailable,
            detail="auth service unavailable",
            source_id=f"EVD-AUTH-{short_txn}",
        ),
    )
    hist_ev = _safe(
        lambda: services.history.get_history(sub.customer_id),
        HistoryEvidence(
            customer_id=sub.customer_id,
            prior_disputes=[],
            source_id=f"EVD-HIST-{sub.customer_id}",
        ),
    )
    return EvidenceBundle(
        transaction=txn_ev,
        device=device_ev,
        auth=auth_ev,
        history=hist_ev,
        collected_source_ids=[
            txn_ev.source_id, device_ev.source_id, auth_ev.source_id, hist_ev.source_id
        ],
    )


# ---------------------------------------------------------------------------
# Step 3 - risk indicators, contradictions, missing evidence (no verdict)
# ---------------------------------------------------------------------------


def assess_risk(
    case: CaseRecord,
    evidence: EvidenceBundle,
    services: InvestigationServices,
) -> RiskAssessment:
    sub = case.submission
    indicators: list[str] = []
    contradictions: list[str] = []
    missing: list[str] = []
    notes: list[str] = []

    txn = evidence.transaction.transaction
    allegation = (
        case.intake.allegation_category if case.intake else sub.allegation_type
    )

    if not evidence.transaction.found or txn is None:
        missing.append("transaction_record")
        notes.append("Transaction not found in ledger; investigation limited")
    else:
        # location mismatch
        if (
            sub.reported_location
            and txn.location
            and sub.reported_location.strip().lower() != txn.location.strip().lower()
        ):
            indicators.append("location_mismatch")
            notes.append(
                f"Customer-reported location '{sub.reported_location}' differs "
                f"from transaction location '{txn.location}'"
            )
        # high amount
        if txn.amount >= config.HIGH_AMOUNT_THRESHOLD:
            indicators.append("high_amount")
        # duplicate-pair detection
        if allegation == AllegationType.duplicate:
            dups = services.transactions.find_duplicates(txn)
            if dups:
                indicators.append("duplicate_pair_confirmed")
                notes.append(
                    "Matching transaction(s): "
                    + ", ".join(d.transaction_id for d in dups)
                )
            else:
                contradictions.append(
                    "duplicate_alleged_but_no_matching_transaction"
                )
                missing.append("merchant_or_receipt_confirmation")

    # device
    if evidence.device.status == DeviceStatus.unrecognized:
        indicators.append("unrecognized_device")
    elif evidence.device.status == DeviceStatus.unknown:
        missing.append("device_fingerprint")

    # authentication evidence
    if evidence.auth.status == AuthStatus.failed:
        indicators.append("authentication_failed")
    elif evidence.auth.status == AuthStatus.pending:
        indicators.append("authentication_pending")
        missing.append("authentication_evidence")
    elif evidence.auth.status == AuthStatus.unavailable:
        missing.append("authentication_evidence")

    # history
    if evidence.history.count >= 2:
        indicators.append("repeat_dispute_filer")
    elif evidence.history.count == 1:
        notes.append("Customer has one prior dispute on record")

    # customer-verified confirmations may contradict the claim
    confirmations = services.history.get_verified_confirmations(sub.customer_id)
    for conf in confirmations:
        if conf.get("type") == "location_confirmation" and sub.reported_location:
            notes.append(f"Verified confirmation on record: {conf.get('detail')}")

    # intake-level validation flags become notes
    if case.intake:
        for flag in case.intake.validation_flags:
            notes.append(f"Intake flag: {flag}")

    return RiskAssessment(
        indicators=indicators,
        contradictions=contradictions,
        missing_evidence=missing,
        notes=notes,
    )


# ---------------------------------------------------------------------------
# Step 4 - policy retrieval (RAG with citations / explicit abstention)
# ---------------------------------------------------------------------------

_POLICY_TERMS = {
    "unauthorized": "unauthorized card transaction escalation fraud review",
    "duplicate": "duplicate payment charged twice dispute operations chargeback",
    "suspicious_payment": "suspicious payment unknown merchant dispute handling",
    "location_mismatch": "geographic consistency customer location transaction location",
    "unrecognized_device": "device recognition unrecognized device risk indicator",
    "authentication_failed": "failed authentication weak fallback escalation",
    "authentication_pending": "pending authentication missing evidence",
    "high_amount": "high value dispute priority",
    "repeat_dispute_filer": "prior dispute history",
    "duplicate_pair_confirmed": "duplicate detection matching transaction",
}


def retrieve_policies(
    case: CaseRecord,
    risk: RiskAssessment,
    services: InvestigationServices,
) -> PolicyFindings:
    allegation = (
        case.intake.allegation_category if case.intake else case.submission.allegation_type
    )
    terms = [_POLICY_TERMS.get(allegation.value, "dispute handling")]
    for ind in risk.indicators:
        if ind in _POLICY_TERMS:
            terms.append(_POLICY_TERMS[ind])
    terms.append("human review audit trail analyst approval")
    query = " ".join(terms)
    try:
        return services.rag.retrieve(query)
    except Exception as e:
        # Policy index outage: abstain explicitly rather than guess or crash.
        return PolicyFindings(
            citations=[],
            abstained=True,
            abstain_reason=f"Policy retrieval unavailable: {type(e).__name__}: {e}",
            query=query,
        )


# ---------------------------------------------------------------------------
# Step 5 - normalized report (route + priority + evidence IDs; no verdict)
# ---------------------------------------------------------------------------

_INDICATOR_WEIGHTS = {
    "location_mismatch": 2,
    "unrecognized_device": 2,
    "authentication_failed": 3,
    "authentication_pending": 1,
    "high_amount": 1,
    "repeat_dispute_filer": 1,
    "duplicate_pair_confirmed": 1,
}


def _decide_route(
    case: CaseRecord,
    evidence: EvidenceBundle,
    risk: RiskAssessment,
) -> tuple[ReviewRoute, list[str]]:
    sub = case.submission
    allegation = (
        case.intake.allegation_category if case.intake else sub.allegation_type
    )
    ind = set(risk.indicators)
    rationale: list[str] = []

    if "transaction_record" in risk.missing_evidence:
        rationale.append("Transaction record not found in ledger")
        return ReviewRoute.manual_review_insufficient_evidence, rationale

    strong = {"authentication_failed"} & ind or (
        {"unrecognized_device", "location_mismatch"} <= ind
    )
    if strong:
        rationale.append(
            "Multiple independent risk indicators present "
            f"({', '.join(sorted(ind))}) -> escalation per POL-DISP-001 S2"
        )
        return ReviewRoute.escalate_full_fraud_review, rationale

    if allegation == AllegationType.duplicate and "duplicate_pair_confirmed" in ind:
        rationale.append(
            "Duplicate allegation supported by a matching settled transaction "
            "pair -> dispute operations per POL-DUP-003 S1"
        )
        return ReviewRoute.route_to_dispute_ops, rationale

    if risk.missing_evidence or "authentication_pending" in ind:
        rationale.append(
            "Evidence incomplete "
            f"({', '.join(risk.missing_evidence)}) -> customer verification "
            "required before disposition per POL-DISP-001 S3"
        )
        return ReviewRoute.request_customer_verification, rationale

    rationale.append("No escalation indicators; standard dispute processing")
    return ReviewRoute.standard_dispute_processing, rationale


def _priority(evidence: EvidenceBundle, risk: RiskAssessment) -> Priority:
    score = sum(_INDICATOR_WEIGHTS.get(i, 0) for i in risk.indicators)
    if score >= 5:
        return Priority.P1
    if score >= 2:
        return Priority.P2
    return Priority.P3


def build_report(
    case: CaseRecord,
    evidence: EvidenceBundle,
    risk: RiskAssessment,
    findings: PolicyFindings,
    runtime_name: str,
) -> RecommendationReport:
    route, rationale = _decide_route(case, evidence, risk)
    rationale.extend(
        f"Indicator observed: {i}" for i in risk.indicators
    )
    for c in risk.contradictions:
        rationale.append(f"Contradiction noted: {c}")
    if findings.abstained:
        rationale.append(f"Policy retrieval abstained: {findings.abstain_reason}")
    rationale.append(
        "Recommendation is advisory only; an authorized analyst must approve "
        "or reject the route (POL-REV-004 S1)."
    )

    evidence_ids = list(evidence.collected_source_ids)
    if case.intake:
        evidence_ids.append(f"GENAI-INTAKE-{case.case_id}")

    return RecommendationReport(
        recommended_route=route,
        priority=_priority(evidence, risk),
        rationale=rationale,
        evidence_ids=evidence_ids,
        policy_citations=findings.citations,
        policy_abstained=findings.abstained,
        human_review_required=True,
        generated_by=runtime_name,
    )
