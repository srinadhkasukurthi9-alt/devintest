# Devin AI Engineering Workflow

This document records how **Devin AI** was used as the engineering assistant
for this project — the assignment given, the work performed, and the review
evidence. Per the case study, Devin operates **outside** the investigation
runtime: it writes and tests the supporting banking API and services but is
never part of the runtime decision path.

## Assignment given to Devin

> Build the FinTrust fraud investigation system end to end: a FastAPI
> case-management service, GenAI complaint intake + policy RAG, read-only
> evidence services over synthetic fixtures, two interchangeable agentic
> runtimes (LangGraph and Google ADK) behind one interface, an enforced
> analyst decision gate, an append-only audit trail, a Streamlit portal, and
> a pytest suite including LangGraph↔ADK parity tests.

**Constraints imposed:** human-governed output only (no automatic refunds,
freezes, or fraud verdicts); read-only evidence tools; policy citations with
doc/version/section/chunk; explicit abstention; deterministic offline
operation (no external API keys required for tests).

## Work performed and reviewed

Each change was implemented, executed against the test suite and/or live API,
and committed separately — see `git log`:

| Commit | Scope |
|---|---|
| `8c03c28` | Initial full system: API, models, GenAI, both runtimes, services, UI, 17 tests |
| `ce235f9` | Fix: `st.secrets` startup crash → env-based API base URL |
| `f0499f0` | Fix: complaint form Customer ID bound to persona (403 avoidance) |
| `5bd5e83` | Edge-case hardening + 15 tests: concurrent-investigation guard, lost-checkpoint resume → 409, ADK duplicate-session bug, input validation, outage fallbacks |
| `8a6de5e` | Relax filing rule per product request: file for any customer, `submitted_by` auditability |
| `fb24801` | UX: guide users to the analyst review queue |
| (pending) | Scenario tests for rubric: service outage, policy abstention, prompt injection, duplicate detection |

## Review evidence

- **Code review / debugging performed by Devin:** found and fixed real defects
  during development — ADK `create_session` `AlreadyExistsError` on
  re-investigation, `None` session on resume after restart, pydantic missing
  field errors, checkpointer serde allowlist.
- **Test evidence:** `pytest` — 41 tests passing
  (`tests/test_api.py`, `test_edge_cases.py`, `test_genai.py`,
  `test_parity.py`, `test_scenarios.py`).
- **Live verification:** full lifecycle exercised over HTTP with `curl`
  (submit → investigate → queue → disposition → audit verify, chain valid).

## Boundary maintained

Devin's role is strictly the Review/Audit/Engineering layer: API changes,
testing, debugging and code review. No investigation decision is delegated to
Devin; the analyst gate (`disposition` endpoint, `interrupt()`/approval gate
in the runtimes) is unchanged by any Devin-produced change.
