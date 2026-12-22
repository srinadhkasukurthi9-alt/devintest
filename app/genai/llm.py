"""LLM abstraction for the GenAI layer.

Default is a deterministic `HeuristicLLM` so the system is fully testable
offline with reproducible outputs (required for LangGraph/ADK parity tests).
If `FRAUD_LLM_PROVIDER=gemini` and `GOOGLE_API_KEY` is set, a Gemini adapter
is used instead; both implement the same constrained-JSON contract.
"""
from __future__ import annotations

import json
from typing import Any, Optional

from .. import config


class BaseLLM:
    name = "base"

    def complete_json(self, prompt: str, context: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError


class HeuristicLLM(BaseLLM):
    """Deterministic rule-based extractor standing in for an approved LLM.

    Produces the same constrained JSON shape a prompted model would, so the
    rest of the pipeline (validation, abstention, citations) is exercised
    identically in tests and demos.
    """

    name = "heuristic-intake-v1"

    def complete_json(self, prompt: str, context: dict[str, Any]) -> dict[str, Any]:
        # The heuristic extractor operates directly on context; the prompt is
        # accepted to keep the interface identical to a real LLM call.
        return extract_facts(context)


class GeminiLLM(BaseLLM):
    name = "gemini-intake"

    def __init__(self):
        from google import genai  # provided by google-adk dependency chain

        self._client = genai.Client(api_key=config.GOOGLE_API_KEY)

    def complete_json(self, prompt: str, context: dict[str, Any]) -> dict[str, Any]:
        response = self._client.models.generate_content(
            model="gemini-2.0-flash",
            contents=prompt + "\n\nINPUT:\n" + json.dumps(context),
            config={"response_mime_type": "application/json"},
        )
        return json.loads(response.text)


def get_llm() -> BaseLLM:
    if config.LLM_PROVIDER == "gemini" and config.GOOGLE_API_KEY:
        try:
            return GeminiLLM()
        except Exception:
            pass
    return HeuristicLLM()


# ---------------------------------------------------------------------------
# Deterministic fact extraction used by HeuristicLLM
# ---------------------------------------------------------------------------

import re

_CITIES = [
    "bengaluru", "bangalore", "mumbai", "delhi", "chennai", "pune",
    "hyderabad", "kolkata", "dubai", "singapore",
]

_ALLEGATION_KEYWORDS = {
    "unauthorized": [
        "unauthorized", "unauthorised", "did not make", "didn't make",
        "not my transaction", "never made", "fraudulent", "stolen card",
        "i did not authorize", "not done by me",
    ],
    "duplicate": [
        "duplicate", "charged twice", "double charged", "debited twice",
        "two charges", "billed twice",
    ],
    "suspicious_payment": [
        "suspicious", "unknown merchant", "don't recognize",
        "do not recognize", "strange payment", "unfamiliar",
    ],
}

_AMOUNT_RE = re.compile(
    r"(?:₹|inr|rs\.?|rupees)\s*([0-9][0-9,]*(?:\.[0-9]+)?)", re.IGNORECASE
)


def _detect_allegation(text: str) -> Optional[str]:
    t = text.lower()
    for category, keywords in _ALLEGATION_KEYWORDS.items():
        if any(k in t for k in keywords):
            return category
    return None


def _extract_amount(text: str) -> Optional[float]:
    m = _AMOUNT_RE.search(text)
    if not m:
        return None
    return float(m.group(1).replace(",", ""))


def _extract_locations(text: str) -> list[str]:
    t = text.lower()
    found = []
    for city in _CITIES:
        if city in t:
            found.append("Bengaluru" if city == "bangalore" else city.title())
    return list(dict.fromkeys(found))


def extract_facts(context: dict[str, Any]) -> dict[str, Any]:
    """Return the constrained-JSON extraction dict for a complaint context."""
    text: str = context.get("complaint_text", "")
    declared: str = context.get("allegation_type", "unknown")

    detected = _detect_allegation(text)
    category = detected or (declared if declared != "unknown" else "unknown")

    facts: dict[str, Any] = {}
    amount = _extract_amount(text)
    if amount is not None:
        facts["claimed_amount"] = amount
    locations = _extract_locations(text)
    if locations:
        facts["mentioned_locations"] = locations
    for kw, ch in [("upi", "upi_transfer"), ("card", "card"), ("online", "online")]:
        if kw in text.lower():
            facts.setdefault("mentioned_channel", ch)

    unknowns: list[str] = []
    if amount is None:
        unknowns.append("claimed_amount")
    if not context.get("reported_location") and not locations:
        unknowns.append("customer_reported_location")
    if "merchant" not in text.lower():
        unknowns.append("merchant_confirmation")
    if not context.get("customer_confirmed"):
        unknowns.append("verified_customer_confirmation")

    flags: list[str] = []
    if detected and declared not in ("unknown", detected):
        flags.append("allegation_type_conflict")
    if not context.get("transaction_id"):
        flags.append("missing_transaction_reference")
    if not str(context.get("case_id", "")).startswith("BFS-"):
        flags.append("nonstandard_case_id")

    return {
        "allegation_category": category,
        "structured_facts": facts,
        "unknown_fields": unknowns,
        "validation_flags": flags,
    }
