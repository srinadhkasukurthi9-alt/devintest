# FinTrust Bank — AI-Powered Fraud Investigation & Dispute Resolution

A fictional, fully-offline demo of an **explainable, human-governed** investigation
system for card-payment and digital-transfer disputes. GenAI organizes evidence and
recommends a review route; **only an authorized analyst makes consequential
decisions** — the system never refunds, freezes, or issues a final fraud verdict.

All case records and policies are synthetic training data.

## Architecture

```
Customer complaint (Streamlit UI / REST)
        │
        ▼
FastAPI  ── auth (roles) ── case store ── audit log (append-only, hash-chained)
        │
        ▼
GenAI intake ── constrained JSON extraction (heuristic or Gemini)
        │
        ▼
┌─────────────────────── Orchestration (pick one) ────────────────────────┐
│ LangGraph: StateGraph + checkpointer + interrupt() human-review gate    │
│ Google ADK: SequentialAgent coordinator + specialized agents +          │
│             application-level approval gate                             │
└─────────────────────────────────────────────────────────────────────────┘
        │   specialist steps: intake → evidence → risk → policy → report
        ▼
Read-only evidence services (transactions, devices, auth, history)
Policy RAG (TF-IDF index, versioned citations, explicit abstention)
        │
        ▼
Analyst approves / rejects route  →  disposition + immutable audit events
```

Both runtimes implement the same interface and share the same tool functions,
so parity tests compare their normalized outputs on identical fixtures:

```python
runtime.investigate(case)                       # → RecommendationReport (pauses)
runtime.resume_after_review(case_id, disposition)  # → final CaseRecord
```

### LangGraph vs Google ADK — implementation comparison

| Aspect | LangGraph runtime | Google ADK runtime |
|---|---|---|
| Orchestration model | `StateGraph` over a typed `InvestigationState` (intake → evidence → risk → policy → report → review → finalize) | `SequentialAgent` coordinator running specialized `BaseAgent` subclasses sharing session state |
| State / checkpoint | `MemorySaver` checkpointer per `thread_id = case_id`; state inspected via `get_state().next` | `InMemorySessionService`; session id stored on `case.checkpoint_ref` |
| Human-review gate | Framework-level `interrupt()` inside a graph node; resumed with `Command(resume=disposition)` | Application-level gate: coordinator stops after the reporting agent; a separate `FinalizeAgent` run is triggered by the analyst disposition |
| Agent granularity | Graph nodes wrap the shared tool functions | Named agents (`intake_agent`…`report_agent`) emit `state_delta` events |
| Resume on restart | Lost checkpoint → clean 409 "re-run the investigation" | Lost session → clean 409 "re-run the investigation" |
| Parity | Identical normalized `RecommendationReport` on identical fixtures (see `tests/test_parity.py`) | |

The comparison shows LangGraph gives a *native* pause/resume primitive while
ADK composes the same semantics from agent runs + session state — the
application-level gate both implement is what the governance model requires.

## Layout

```
app/
  main.py               FastAPI: cases, investigate, review queue, disposition, audit, policies
  models.py             Shared pydantic schemas (case, evidence, report, disposition, audit)
  security.py           Demo bearer-token auth + role checks (customer/analyst/admin)
  store.py              JSON case store            audit.py  hash-chained append-only audit log
  genai/                llm.py (heuristic|gemini) · intake.py (constrained extraction) · rag.py
  services/             Read-only evidence + policy services over fixtures
  runtimes/             common.py (shared tools) · langgraph_runtime.py · adk_runtime.py
  data/fixtures/        Synthetic transactions, devices, auth events, history, policies
ui/streamlit_app.py     Portal: submit complaint, status, analyst queue, audit, policy search
tests/                  API lifecycle, LangGraph↔ADK parity, GenAI/RAG tests
```

## Quick start

```bash
pip install -r requirements.txt
pytest                                   # 17 tests: lifecycle, parity, RAG
uvicorn app.main:app --port 8000         # API  (docs at /docs)
streamlit run ui/streamlit_app.py        # UI
```

## Demo walkthrough (reference case BFS-FRD-1001)

`CUST-1024` disputes `TXN-98765`: a ₹45,000 online card payment. Customer reports
being in **Bengaluru**; the transaction is associated with **Mumbai**; the device
is **unrecognized**; authentication evidence is **pending**.

```bash
# 1. Customer submits the complaint (intake extraction runs automatically)
curl -X POST localhost:8000/cases \
  -H "Authorization: Bearer token-customer-1024" -H "Content-Type: application/json" \
  -d '{"case_id":"BFS-FRD-1001","customer_id":"CUST-1024","transaction_id":"TXN-98765",
       "complaint_text":"I did not make this ₹45,000 online card payment. I was in Bengaluru, not Mumbai.",
       "allegation_type":"unauthorized","reported_location":"Bengaluru"}'

# 2. Run the investigation on either runtime
curl -X POST "localhost:8000/cases/BFS-FRD-1001/investigate?runtime=langgraph" \
  -H "Authorization: Bearer token-customer-1024"
#    → AWAITING_REVIEW, recommended_route=escalate_full_fraud_review, priority=P1
#    (indicators: location_mismatch, unrecognized_device, authentication_pending, high_amount)

# 3. Analyst works the queue and records the consequential decision
curl localhost:8000/review/queue -H "Authorization: Bearer token-analyst-1"
curl -X POST localhost:8000/cases/BFS-FRD-1001/disposition \
  -H "Authorization: Bearer token-analyst-1" -H "Content-Type: application/json" \
  -d '{"action":"approve","rationale":"Indicators corroborate unauthorized claim"}'

# 4. Audit trail
curl localhost:8000/cases/BFS-FRD-1001/audit -H "Authorization: Bearer token-analyst-1"
curl localhost:8000/audit/verify            -H "Authorization: Bearer token-admin"
```

Demo tokens (`app/config.py`): `token-customer-1024`, `token-customer-2048`,
`token-customer-4096`, `token-analyst-1`, `token-analyst-2`, `token-admin`.

Any authenticated user may file a complaint for any customer ID; the filer's
identity is stored as `submitted_by` on the case and in the `case.created`
audit event. Customers can view cases they own *or* filed; all other access
rules are unchanged.

## Governance & guardrails

- **Human-in-the-loop by construction.** LangGraph pauses on `interrupt()` inside
  the graph; ADK stops after the reporting agent. Neither runtime can reach a
  routed state without `resume_after_review` being called with an analyst
  disposition — and the API only accepts dispositions from the `analyst` role.
- **Advisory output only.** `RecommendationReport.human_review_required` is
  always `True`; risk assessment emits indicators/contradictions/missing evidence,
  never a fraud verdict. Routes are review destinations, not money movement.
- **Abstention.** Policy RAG returns an explicit `abstain_reason` when no passage
  clears the relevance threshold (POL-REV-004 §3); missing transaction records
  route to `manual_review_insufficient_evidence`.
- **Auditability.** Every step writes a hash-chained event (`/audit/verify`
  detects tampering): evidence source IDs, policy citations, the report, the
  review request, and the analyst disposition with rationale.

## Configuration (env vars)

| Var | Default | Purpose |
|---|---|---|
| `FRAUD_RUNTIME` | `langgraph` | Default runtime for `/investigate` |
| `FRAUD_LLM_PROVIDER` | `heuristic` | `gemini` uses `GOOGLE_API_KEY` via google-genai |
| `FRAUD_DATA_DIR` / `FRAUD_AUDIT_PATH` / `FRAUD_CASE_STORE` | `app/data/state/` | State locations |
| `FRAUD_RAG_MIN_SCORE` / `FRAUD_RAG_TOP_K` | `0.05` / `4` | Retrieval abstention + depth |
| `FRAUD_HIGH_AMOUNT` | `25000` | High-value dispute threshold (INR) |

## Notes & limitations

- The heuristic "LLM" is a deterministic stand-in so outputs are reproducible for
  parity testing; set `FRAUD_LLM_PROVIDER=gemini` + `GOOGLE_API_KEY` to use a real
  model through the same constrained-JSON contract.
- Runtime instances are cached in-process: LangGraph checkpoints and ADK sessions
  are in-memory, so a server restart cannot resume a paused case (a durable
  checkpointer / session service would fix this in production).
- Auth is demonstrative, not production-grade.
