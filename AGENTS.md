# FinTrust fraud investigation system — agent notes

## Commands
- Tests: `pytest` (from repo root; requires `tests/__init__.py` package layout)
- API: `uvicorn app.main:app --port 8000`
- UI: `streamlit run ui/streamlit_app.py` (needs the API running)

## Conventions
- Python 3.12, pydantic v2 models in `app/models.py` — all schemas flow through
  API, runtimes, audit; keep them the single source of truth.
- Both runtimes must expose `investigate(case)` and
  `resume_after_review(case_id, disposition)`; shared domain logic lives in
  `app/runtimes/common.py` — put logic there (not inside a runtime) so parity
  tests stay meaningful.
- Runtimes may never set `CaseStatus.ROUTED`; only `runtimes/finalize.py`'s
  `apply_disposition` (analyst action) may.
- Evidence services are read-only; every evidence object carries a `source_id`
  that must appear in `report.evidence_ids`.
- Policy retrieval must abstain (`PolicyFindings.abstained`) rather than return
  weak citations.
- Audit events are appended via `AuditLog.record(...)` in every pipeline step.
- Tests isolate state by replacing `app.state.store/audit/services/runtimes`
  (see `tests/conftest.py`); do not rely on module-level store singletons.
- Demo tokens in `app/config.py` (`token-customer-*`, `token-analyst-*`,
  `token-admin`).
