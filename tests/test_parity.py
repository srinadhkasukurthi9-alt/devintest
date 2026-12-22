"""Parity tests: LangGraph and ADK runtimes must produce the same normalized
recommendation on the same fixtures."""
import tempfile
from pathlib import Path

import pytest

from app.audit import AuditLog
from app.genai.intake import extract_complaint
from app.models import AnalystDisposition, CaseRecord, ComplaintSubmission
from app.runtimes import InvestigationServices, get_runtime
from app.store import CaseStore

CASES = [
    ComplaintSubmission.model_validate(s)
    for s in [
        {
            "case_id": "BFS-FRD-1001", "customer_id": "CUST-1024",
            "transaction_id": "TXN-98765",
            "complaint_text": "I did not make this ₹45,000 online card "
                              "payment. I was in Bengaluru, not Mumbai.",
            "allegation_type": "unauthorized",
            "reported_location": "Bengaluru",
        },
        {
            "case_id": "BFS-FRD-1002", "customer_id": "CUST-2048",
            "transaction_id": "TXN-55501",
            "complaint_text": "I was charged twice at CityFuel Station - "
                              "duplicate debit of ₹1,250.",
            "allegation_type": "duplicate",
            "reported_location": "Pune",
        },
        {
            "case_id": "BFS-FRD-1003", "customer_id": "CUST-3072",
            "transaction_id": "TXN-77700",
            "complaint_text": "Suspicious UPI payment of ₹2,000 I want "
                              "reviewed.",
            "allegation_type": "suspicious_payment",
            "reported_location": "Chennai",
        },
        {
            "case_id": "BFS-FRD-1004", "customer_id": "CUST-4096",
            "transaction_id": "TXN-88811",
            "complaint_text": "Unauthorized ₹82,000 charge while I was asleep "
                              "in Delhi.",
            "allegation_type": "unauthorized",
            "reported_location": "Delhi",
        },
    ]
]


@pytest.fixture()
def env():
    tmp = Path(tempfile.mkdtemp())
    return (
        CaseStore(tmp / "cases.json"),
        AuditLog(tmp / "audit.jsonl"),
        InvestigationServices(),
    )


def normalized(report):
    """The fields both runtimes must agree on."""
    return {
        "route": report.recommended_route.value,
        "priority": report.priority.value,
        "evidence_ids": sorted(report.evidence_ids),
        "citations": sorted(c.chunk_id for c in report.policy_citations),
        "abstained": report.policy_abstained,
        "human_review_required": report.human_review_required,
    }


@pytest.mark.parametrize("submission", CASES, ids=[c.case_id for c in CASES])
def test_runtime_parity(env, submission):
    store, audit, services = env
    intake = extract_complaint(submission)

    results = {}
    for name in ("langgraph", "adk"):
        case = CaseRecord(
            case_id=submission.case_id,
            customer_id=submission.customer_id,
            transaction_id=submission.transaction_id,
            submission=submission,
            intake=intake,
        )
        store.create(case)
        report = get_runtime(
            name, store=store, audit=audit, services=services
        ).investigate(case)
        results[name] = normalized(report)
        # allow the next runtime to create the same case fresh
        store._cases.pop(case.case_id)

    assert results["langgraph"] == results["adk"], (
        f"{submission.case_id}: {results['langgraph']} != {results['adk']}"
    )


def test_reference_case_expected_outcome(env):
    store, audit, services = env
    sub = CASES[0]
    case = CaseRecord(
        case_id=sub.case_id, customer_id=sub.customer_id,
        transaction_id=sub.transaction_id, submission=sub,
        intake=extract_complaint(sub),
    )
    store.create(case)
    rt = get_runtime("langgraph", store=store, audit=audit, services=services)
    report = rt.investigate(case)
    assert report.recommended_route.value == "escalate_full_fraud_review"
    assert report.priority.value == "P1"
    stored = store.get(sub.case_id)
    assert set(stored.risk.indicators) >= {
        "location_mismatch", "unrecognized_device",
        "authentication_pending", "high_amount",
    }
    updated = rt.resume_after_review(
        sub.case_id,
        AnalystDisposition(
            analyst_id="ANALYST-1", action="approve",
            rationale="Matches escalation policy",
        ),
    )
    assert updated.status.value == "ROUTED"
