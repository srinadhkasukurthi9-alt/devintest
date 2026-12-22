import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.audit import AuditLog
from app.main import app
from app.models import AllegationType, ComplaintSubmission
from app.runtimes import InvestigationServices
from app.store import CaseStore

CUSTOMER = {"Authorization": "Bearer token-customer-1024"}
CUSTOMER_2048 = {"Authorization": "Bearer token-customer-2048"}
CUSTOMER_4096 = {"Authorization": "Bearer token-customer-4096"}
ANALYST = {"Authorization": "Bearer token-analyst-1"}
ADMIN = {"Authorization": "Bearer token-admin"}


@pytest.fixture()
def client():
    """Isolated app state (fresh store + audit log) per test."""
    tmp = Path(tempfile.mkdtemp())
    app.state.store = CaseStore(tmp / "cases.json")
    app.state.audit = AuditLog(tmp / "audit.jsonl")
    app.state.services = InvestigationServices()
    app.state.runtimes = {}
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def reference_submission() -> dict:
    return ComplaintSubmission(
        case_id="BFS-FRD-1001",
        customer_id="CUST-1024",
        transaction_id="TXN-98765",
        complaint_text=(
            "I did not make this ₹45,000 online card payment to QuickCart "
            "Electronics. I was in Bengaluru, but it shows Mumbai."
        ),
        allegation_type=AllegationType.unauthorized,
        reported_location="Bengaluru",
        customer_confirmed=True,
    ).model_dump(mode="json")


def submit_and_investigate(client, submission: dict, runtime: str):
    r = client.post("/cases", json=submission, headers=CUSTOMER)
    assert r.status_code == 201, r.text
    r = client.post(
        f"/cases/{submission['case_id']}/investigate",
        params={"runtime": runtime},
        headers=CUSTOMER,
    )
    assert r.status_code == 200, r.text
    return r.json()
