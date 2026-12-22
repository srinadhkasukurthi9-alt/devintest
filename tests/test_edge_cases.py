"""Edge-case coverage: guards, restart semantics, reinvestigation, bad input."""
import pytest

from app.main import app
from app.runtimes import get_runtime
from tests.conftest import ADMIN, ANALYST, CUSTOMER, CUSTOMER_2048, submit_and_investigate


def test_duplicate_case_rejected(client, reference_submission):
    client.post("/cases", json=reference_submission, headers=CUSTOMER)
    r = client.post("/cases", json=reference_submission, headers=CUSTOMER)
    assert r.status_code == 409


def test_case_not_found(client):
    assert client.get("/cases/NOPE", headers=ANALYST).status_code == 404
    assert client.post(
        "/cases/NOPE/investigate", headers=ANALYST
    ).status_code == 404
    assert client.post(
        "/cases/NOPE/disposition",
        json={"action": "approve", "rationale": "no case"},
        headers=ANALYST,
    ).status_code == 404


def test_unknown_runtime_rejected(client, reference_submission):
    client.post("/cases", json=reference_submission, headers=CUSTOMER)
    r = client.post(
        "/cases/BFS-FRD-1001/investigate",
        params={"runtime": "bogus"},
        headers=CUSTOMER,
    )
    assert r.status_code == 400


def test_investigate_while_investigating_blocked(client, reference_submission):
    client.post("/cases", json=reference_submission, headers=CUSTOMER)
    case = app.state.store.get("BFS-FRD-1001")
    from app.models import CaseStatus

    case.status = CaseStatus.INVESTIGATING
    app.state.store.save(case)
    r = client.post("/cases/BFS-FRD-1001/investigate", headers=CUSTOMER)
    assert r.status_code == 409


def test_customer_cannot_investigate_other_customers_case(
    client, reference_submission
):
    client.post("/cases", json=reference_submission, headers=CUSTOMER)
    r = client.post("/cases/BFS-FRD-1001/investigate", headers=CUSTOMER_2048)
    assert r.status_code == 403


def test_admin_cannot_record_disposition(client, reference_submission):
    """Only the analyst role decides - admins may view, not decide."""
    submit_and_investigate(client, reference_submission, "langgraph")
    r = client.post(
        "/cases/BFS-FRD-1001/disposition",
        json={"action": "approve", "rationale": "admin override"},
        headers=ADMIN,
    )
    assert r.status_code == 403


@pytest.mark.parametrize("runtime", ["langgraph", "adk"])
def test_resume_with_lost_runtime_state_returns_409(
    client, reference_submission, runtime
):
    """Simulates a server restart: a fresh runtime instance has no
    checkpoint/session for the paused case - resume must fail cleanly."""
    submit_and_investigate(client, reference_submission, runtime)
    app.state.runtimes[runtime] = get_runtime(
        runtime,
        store=app.state.store,
        audit=app.state.audit,
        services=app.state.services,
    )
    r = client.post(
        "/cases/BFS-FRD-1001/disposition",
        json={"action": "approve", "rationale": "resume after restart"},
        headers=ANALYST,
    )
    assert r.status_code == 409
    assert "re-run the investigation" in r.json()["detail"].lower() or \
        "checkpoint" in r.json()["detail"].lower() or \
        "session" in r.json()["detail"].lower()


@pytest.mark.parametrize("runtime", ["langgraph", "adk"])
def test_reinvestigation_after_rejection(client, reference_submission, runtime):
    """Analyst rejects -> case returns for analysis -> re-investigate ->
    approve -> routed. The full rework loop must work on both runtimes."""
    submit_and_investigate(client, reference_submission, runtime)
    r = client.post(
        "/cases/BFS-FRD-1001/disposition",
        json={"action": "reject", "rationale": "incomplete evidence"},
        headers=ANALYST,
    )
    assert r.json()["status"] == "RETURNED_FOR_ANALYSIS"

    res = client.post(
        "/cases/BFS-FRD-1001/investigate",
        params={"runtime": runtime},
        headers=CUSTOMER,
    )
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "AWAITING_REVIEW"

    r = client.post(
        "/cases/BFS-FRD-1001/disposition",
        json={"action": "approve", "rationale": "satisfied on second pass"},
        headers=ANALYST,
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ROUTED"


def test_override_route_applied(client, reference_submission):
    submit_and_investigate(client, reference_submission, "adk")
    r = client.post(
        "/cases/BFS-FRD-1001/disposition",
        json={
            "action": "approve",
            "rationale": "agree with risk, different destination",
            "override_route": "request_customer_verification",
        },
        headers=ANALYST,
    )
    assert r.status_code == 200
    assert r.json()["final_route"] == "request_customer_verification"


def test_missing_transaction_routes_to_manual_review(client):
    sub = {
        "case_id": "BFS-FRD-9001",
        "customer_id": "CUST-1024",
        "transaction_id": "TXN-DOES-NOT-EXIST",
        "complaint_text": "Unauthorized ₹5,000 charge on my account.",
        "allegation_type": "unauthorized",
        "reported_location": "Bengaluru",
    }
    res = submit_and_investigate(client, sub, "langgraph")
    assert res["report"]["recommended_route"] == (
        "manual_review_insufficient_evidence"
    )


def test_submission_validation(client):
    base = {
        "case_id": "BFS-FRD-9002",
        "customer_id": "CUST-1024",
        "transaction_id": "TXN-98765",
        "complaint_text": "I did not make this payment.",
    }
    for missing in ("case_id", "customer_id", "transaction_id",
                    "complaint_text"):
        body = {k: v for k, v in base.items() if k != missing}
        assert client.post(
            "/cases", json=body, headers=CUSTOMER
        ).status_code == 422, missing
    # empty strings also rejected
    for field in ("case_id", "customer_id", "transaction_id"):
        body = {**base, field: ""}
        assert client.post(
            "/cases", json=body, headers=CUSTOMER
        ).status_code == 422, field
    # too-short complaint
    body = {**base, "complaint_text": "bad"}
    assert client.post("/cases", json=body, headers=CUSTOMER).status_code == 422


def test_disposition_requires_rationale(client, reference_submission):
    submit_and_investigate(client, reference_submission, "langgraph")
    assert client.post(
        "/cases/BFS-FRD-1001/disposition",
        json={"action": "approve", "rationale": "ok"},
        headers=ANALYST,
    ).status_code == 422
    assert client.post(
        "/cases/BFS-FRD-1001/disposition",
        json={"action": "maybe", "rationale": "bad action"},
        headers=ANALYST,
    ).status_code == 422


def test_bearer_scheme_case_insensitive(client):
    r = client.get("/cases", headers={"Authorization": "bearer token-customer-1024"})
    assert r.status_code == 200
