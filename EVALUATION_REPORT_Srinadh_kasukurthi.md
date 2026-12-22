#### GEN-AI Case Study – Executive Summary Report

This submission implements the FinTrust Bank AI-assisted fraud investigation
system as a working, dual-runtime Python application. All mandatory components
are present: a Streamlit presentation layer, a FastAPI microservice layer with
authentication/authorization and persistence, a GenAI knowledge layer
(constrained complaint extraction + policy RAG with citations and abstention),
two interchangeable agentic runtimes (LangGraph and Google ADK) behind one
interface, four read-only evidence tools, an enforced analyst decision gate,
an append-only hash-chained audit trail, and a pytest suite (41 tests,
all passing at evaluation time). The reference case `BFS-FRD-1001` was
executed end-to-end on **both** runtimes producing identical normalized
recommendations (`escalate_full_fraud_review`, priority `P1`).

Completeness check result: **PASS — submission is complete; detailed scoring
proceeds.**

#### Details of Submission

- Participant: Srinadh Kasukurthi
- Case Study: AI-Powered Banking Fraud Investigation and Dispute Resolution
- Date: 2026-12-22
- Overall Score: 86 / 100
- Grade: Good
- Status: Pass

#### Evaluation Summary Table

| Submission Complete (Yes/No) | Business Understanding | Architecture Quality | Agent Design Quality | Workflow & Orchestration | GenAI & Policy RAG | Explainability, Audit & Human Governance | API, Security & Testing | Devin Workflow | Implementation Readiness | Score (out of 100) | Key Remarks |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Yes | 9/10 | 13/15 | 13/15 | 13/15 | 7/10 | 14/15 | 9/10 | 4/5 | 4/5 | 86 | Both runtimes execute the same case end-to-end with parity tests proving identical normalized reports. Human gate is technically enforced (LangGraph `interrupt()` + `Command(resume)`, ADK application-level gate, analyst-only endpoint). 4 read-only evidence tools, versioned policy citations, explicit abstention, hash-chained audit with `/audit/verify`. Deductions: default GenAI path is a deterministic heuristic stand-in rather than a prompted LLM (Gemini adapter present but unexercised); TF-IDF retrieval rather than neural embeddings; checkpoints/sessions are in-memory (restart forces re-investigation, handled cleanly with 409); specialist agents are thin deterministic wrappers over shared tool functions; MCP adapters not used (optional); static demo tokens. |

#### Final Recommendations for Participant

**Strengths to Highlight**

- **Enforced human governance, not policy-by-convention.** No code path can
  reach `ROUTED` without an analyst disposition: LangGraph pauses on a real
  `interrupt()` resumed only via `Command(resume=…)`; ADK splits the pipeline
  across two agent runs gated by the disposition endpoint, which additionally
  requires the `analyst` role. There are no refund/freeze/verdict operations
  anywhere in the codebase (`app/models.py` routes are review destinations only).
- **Genuine dual-runtime parity.** `app/runtimes/common.py` holds shared tool
  functions; `tests/test_parity.py` proves identical route, priority, evidence
  IDs and citations across LangGraph and ADK on 4 fixture cases.
- **Auditability.** Append-only JSONL audit log with a SHA-256 hash chain and a
  `/audit/verify` endpoint; every pipeline step records actor, event type,
  evidence IDs and citations.
- **Graceful degradation.** Evidence/policy outages degrade to missing-evidence
  routing or explicit abstention rather than crashing (`_safe` fallbacks in
  `app/runtimes/common.py`); missing transaction →
  `manual_review_insufficient_evidence`; policy abstention cites POL-REV-004 §3.
- **Strong test suite for the rubric's scenarios:** unauthorized, duplicate
  (confirmed and contradicted), suspicious payment, missing policy corpus,
  service outage, prompt injection, access control, parity, edge cases —
  41 tests passing.
- **Explainable output:** `RecommendationReport` carries indicator-level
  rationale, evidence source IDs (`EVD-*`), policy citations with
  doc/version/section/chunk, and `human_review_required=True` always.

**Areas for Improvement**

- **Real LLM in the default path.** `HeuristicLLM` is a deterministic
  stand-in — necessary for offline parity but it means the declared extraction
  prompt is not actually executed. Exercise the Gemini adapter
  (`FRAUD_LLM_PROVIDER=gemini`) or another approved LLM and demonstrate the
  same constrained-JSON contract producing equal-or-better extraction quality.
- **Neural embeddings for policy RAG.** The TF-IDF cosine index
  (`app/genai/rag.py`) is honest and deterministic but is not embedding-based
  retrieval; swap `_score` for an embedding model + vector store to satisfy the
  "embeddings and vector search/RAG" requirement more literally.
- **Durability of pause state.** `MemorySaver` checkpoints and ADK
  `InMemorySessionService` are lost on restart (resume correctly degrades to a
  clean 409). A durable checkpointer (e.g. Postgres/Redis saver) and a
  persistent ADK session service would make the human gate survive restarts.
- **Agent autonomy.** Specialist agents/nodes wrap deterministic tool
  functions; there is no LLM-driven reasoning inside the agents. If richer
  agentic behavior is intended, give agents an LLM with tool access while
  keeping the deterministic tool layer as the source of truth.
- **Production-grade auth.** Static bearer tokens (`app/config.py`) are
  documented as demo-only; integrate real identity (OIDC/JWT) for any
  deployment claim.
- **MCP/FastMCP adapters** (optional per spec) are not implemented — acceptable,
  but wiring one read-only service through MCP would demonstrate the optional
  capability.

**Learning Outcomes Demonstrated**

- Agentic orchestration design in two distinct frameworks (state-graph with
  checkpoints/native interrupt vs. coordinator + specialist agents with
  session state and an application-level approval gate).
- Human-in-the-loop governance implemented as a technical control, not a
  process promise.
- Policy-grounded RAG with citation and abstention discipline.
- Audit engineering (append-only, hash-chained, verifiable event trail).
- Test engineering: parity testing across runtimes, scenario/negative testing
  (outage, injection, missing corpus), and RBAC enforcement tests.
- Use of Devin AI for controlled engineering: assignment documentation,
  iterative reviewed commits, defect discovery and resolution
  (`docs/DEVIN_WORKFLOW.md`, `git log`).

**Final Verdict on Solution Quality**

A **complete, working, well-governed** implementation of the case study: both
runtimes execute the same synthetic case end-to-end, the human decision gate
is enforced in code, evidence is cited and auditable, and the failure modes
(missing evidence, missing policy, service outage, injection) degrade safely.
The main gaps versus a top-tier submission are the absence of a real LLM in
the exercised path and embedding-based retrieval — both are explicitly
documented design trade-offs made for offline determinism rather than
oversights, but they cost marks under this rubric. With a real LLM wired in
and durable checkpoints, this would sit solidly in the Excellent band.
