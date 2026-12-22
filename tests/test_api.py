"""End-to-end API lifecycle: intake -> investigate -> review -> disposition."""
from tests.conftest import (
    ADMIN, ANALYST, CUSTOMER, CUSTOMER_2048, CUSTOMER_4096,
    submit_and_investigate,
)


def test_full_lifecycle_langgraph(client, reference_submission):
    res = submit_and_investigate(client, reference_submission, "langgraph")
    report = res["report"]
    assert res["status"] == "AWAITING_REVIEW"
    assert report["recommended_route"] == "escalate_full_fraud_review"
    assert report["priority"] == "P1"
    assert report["human_review_required"] is True

    # appears in analyst queue
    q = client.get("/review/queue", headers=ANALYST)
    assert q.status_code == 200
    assert [i["case_id"] for i in q.json()] == ["BFS-FRD-1001"]

    # analyst approves the recommended route
    r = client.post(
        "/cases/BFS-FRD-1001/disposition",
        json={"action": "approve", "rationale": "Evidence supports escalation"},
        headers=ANALYST,
    )
    assert r.status_code == 200, r.text
    case = r.json()
    assert case["status"] == "ROUTED"
    assert case["final_route"] == "escalate_full_fraud_review"
    assert case["disposition"]["analyst_id"] == "ANALYST-1"

    # audit trail covers the whole lifecycle and chains correctly
    events = client.get("/cases/BFS-FRD-1001/audit", headers=ANALYST).json()
    types = [e["event_type"] for e in events]
    for expected in (
        "case.created", "intake.completed", "evidence.collected",
        "risk.assessed", "policy.retrieved", "report.generated",
        "review.requested", "disposition.approved", "case.routed",
    ):
        assert expected in types, f"missing audit event {expected}"
    assert client.get("/audit/verify", headers=ADMIN).json()["chain_valid"]


def test_full_lifecycle_adk(client, reference_submission):
    res = submit_and_investigate(client, reference_submission, "adk")
    assert res["report"]["recommended_route"] == "escalate_full_fraud_review"
    r = client.post(
        "/cases/BFS-FRD-1001/disposition",
        json={"action": "approve", "rationale": "Agree with indicators"},
        headers=ANALYST,
    )
    assert r.status_code == 200
    assert r.json()["final_route"] == "escalate_full_fraud_review"


def test_reject_returns_for_analysis(client, reference_submission):
    submit_and_investigate(client, reference_submission, "adk")
    r = client.post(
        "/cases/BFS-FRD-1001/disposition",
        json={"action": "reject", "rationale": "Need merchant records first"},
        headers=ANALYST,
    )
    assert r.status_code == 200
    assert r.json()["status"] == "RETURNED_FOR_ANALYSIS"


def test_disposition_requires_awaiting_review(client, reference_submission):
    client.post("/cases", json=reference_submission, headers=CUSTOMER)
    r = client.post(
        "/cases/BFS-FRD-1001/disposition",
        json={"action": "approve", "rationale": "premature"},
        headers=ANALYST,
    )
    assert r.status_code == 409


def test_auth_and_authorization(client, reference_submission):
    # no token
    assert client.get("/cases").status_code == 401
    # customer cannot see review queue
    assert client.get("/review/queue", headers=CUSTOMER).status_code == 403
    # customer cannot record dispositions
    assert client.post(
        "/cases/X/disposition",
        json={"action": "approve", "rationale": "not permitted"},
        headers=CUSTOMER,
    ).status_code == 403
    # customers may file for any customer id; the filer is recorded
    body = {**reference_submission, "customer_id": "CUST-4096"}
    assert client.post("/cases", json=body, headers=CUSTOMER).status_code == 201
    # owner (CUST-4096) and submitter (CUST-1024) can view; unrelated
    # customer (CUST-2048) still gets 403
    assert client.get("/cases/BFS-FRD-1001", headers=CUSTOMER_4096).status_code == 200
    assert client.get("/cases/BFS-FRD-1001", headers=CUSTOMER).status_code == 200
    assert client.get("/cases/BFS-FRD-1001", headers=CUSTOMER_2048).status_code == 403


def test_submitter_can_track_case_filed_for_another(client, reference_submission):
    """Cases a customer filed for someone else appear in their case list."""
    body = {**reference_submission, "customer_id": "CUST-4096"}
    assert client.post("/cases", json=body, headers=CUSTOMER).status_code == 201
    listed = client.get("/cases", headers=CUSTOMER).json()
    assert [c["case_id"] for c in listed] == ["BFS-FRD-1001"]
    # and it does not appear in an unrelated customer's list
    listed = client.get("/cases", headers=CUSTOMER_2048).json()
    assert listed == []


def test_policy_search_abstains_on_irrelevant_query(client):
    r = client.get(
        "/policies/search",
        params={"q": "zebra quantum pastry marsupial"},
        headers=ANALYST,
    )
    assert r.status_code == 200
    body = r.json()
    assert body["abstained"] is True
    assert body["citations"] == []
