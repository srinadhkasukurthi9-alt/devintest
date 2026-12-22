"""GenAI layer tests: constrained intake extraction and RAG abstention."""
from app.genai.intake import extract_complaint
from app.genai.rag import PolicyRAG
from app.models import AllegationType, ComplaintSubmission


def _sub(text, **kw):
    return ComplaintSubmission(
        case_id=kw.pop("case_id", "BFS-FRD-2001"),
        customer_id="CUST-1024",
        transaction_id="TXN-98765",
        complaint_text=text,
        **kw,
    )


def test_intake_extracts_unauthorized():
    ex = extract_complaint(
        _sub(
            "I did not make this ₹45,000 online card payment. "
            "I was in Bengaluru.",
            allegation_type=AllegationType.unauthorized,
            reported_location="Bengaluru",
        )
    )
    assert ex.allegation_category == AllegationType.unauthorized
    assert ex.structured_facts["claimed_amount"] == 45000.0
    assert "Bengaluru" in ex.structured_facts["mentioned_locations"]


def test_intake_detects_duplicate_from_text():
    ex = extract_complaint(_sub("I was charged twice for the same purchase."))
    assert ex.allegation_category == AllegationType.duplicate


def test_intake_flags_type_conflict():
    ex = extract_complaint(
        _sub(
            "I did not make this payment, it is not mine.",
            allegation_type=AllegationType.duplicate,
        )
    )
    assert "allegation_type_conflict" in ex.validation_flags


def test_intake_records_unknowns():
    ex = extract_complaint(_sub("Something is wrong with my account."))
    assert "claimed_amount" in ex.unknown_fields
    assert "customer_reported_location" in ex.unknown_fields


def test_rag_returns_cited_passages():
    findings = PolicyRAG().retrieve(
        "unauthorized card transaction unrecognized device escalation"
    )
    assert not findings.abstained
    assert findings.citations
    for c in findings.citations:
        assert c.doc_id and c.version and c.section and c.chunk_id


def test_rag_abstains_when_nothing_relevant():
    findings = PolicyRAG().retrieve("zebra quantum pastry marsupial")
    assert findings.abstained is True
    assert findings.citations == []
    assert findings.abstain_reason
