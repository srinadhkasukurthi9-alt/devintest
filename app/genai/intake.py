"""GenAI complaint intake: extract constrained facts from complaint text.

The extractor produces a schema-validated IntakeExtraction: allegation
category, structured facts, a short summary, unknown fields and input
validation flags. It never decides fraud and flags anything it cannot verify.
"""
from __future__ import annotations

from ..models import AllegationType, ComplaintSubmission, IntakeExtraction
from .llm import get_llm

_PROMPT = """You are the FinTrust complaint intake assistant.
Extract the customer's allegation into the required JSON schema:
- allegation_category: unauthorized | duplicate | suspicious_payment | unknown
- structured_facts: verifiable facts explicitly stated (amounts, locations, channel)
- unknown_fields: facts needed for investigation that are not stated
- validation_flags: inconsistencies between declared type and text
Do not infer facts that are not stated. Do not decide fraud."""


def extract_complaint(submission: ComplaintSubmission) -> IntakeExtraction:
    llm = get_llm()
    context = {
        "case_id": submission.case_id,
        "customer_id": submission.customer_id,
        "transaction_id": submission.transaction_id,
        "complaint_text": submission.complaint_text,
        "allegation_type": submission.allegation_type.value,
        "reported_location": submission.reported_location,
        "customer_confirmed": submission.customer_confirmed,
    }
    try:
        raw = llm.complete_json(_PROMPT, context)
    except Exception:
        # Provider outage/parse failure: fall back to the deterministic
        # extractor so intake never blocks case creation.
        from .llm import HeuristicLLM

        llm = HeuristicLLM()
        raw = llm.complete_json(_PROMPT, context)

    category = raw.get("allegation_category", "unknown")
    try:
        allegation = AllegationType(category)
    except ValueError:
        allegation = AllegationType.unknown

    facts = raw.get("structured_facts", {}) or {}
    summary_bits = [
        f"Allegation: {allegation.value}",
        f"Transaction: {submission.transaction_id}",
    ]
    if facts.get("claimed_amount"):
        summary_bits.append(f"Claimed amount: INR {facts['claimed_amount']:,.0f}")
    if submission.reported_location:
        summary_bits.append(f"Reported location: {submission.reported_location}")
    summary = "; ".join(summary_bits)

    return IntakeExtraction(
        allegation_category=allegation,
        summary=summary,
        structured_facts=facts,
        unknown_fields=raw.get("unknown_fields", []) or [],
        validation_flags=raw.get("validation_flags", []) or [],
        model=llm.name,
    )
