"""Runtime configuration for the FinTrust investigation system.

Everything is driven by environment variables so tests and local runs can
isolate state without touching the module defaults.
"""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
FIXTURE_DIR = BASE_DIR / "data" / "fixtures"

# Mutable state directory (case store + audit log). Overridable for tests.
DATA_DIR = Path(os.environ.get("FRAUD_DATA_DIR", BASE_DIR / "data" / "state"))
AUDIT_LOG_PATH = Path(os.environ.get("FRAUD_AUDIT_PATH", DATA_DIR / "audit_log.jsonl"))
CASE_STORE_PATH = Path(os.environ.get("FRAUD_CASE_STORE", DATA_DIR / "case_store.json"))

# Investigation runtime selection: "langgraph" or "adk"
DEFAULT_RUNTIME = os.environ.get("FRAUD_RUNTIME", "langgraph")

# LLM selection for GenAI intake: "heuristic" (offline default) or "gemini".
LLM_PROVIDER = os.environ.get("FRAUD_LLM_PROVIDER", "heuristic")
GOOGLE_API_KEY = os.environ.get("GOOGLE_API_KEY", "")

# Policy retrieval threshold: below this cosine score the RAG layer abstains.
POLICY_RAG_MIN_SCORE = float(os.environ.get("FRAUD_RAG_MIN_SCORE", "0.05"))
POLICY_RAG_TOP_K = int(os.environ.get("FRAUD_RAG_TOP_K", "4"))

# Amount (INR) above which a dispute is treated as high-value for scoring.
HIGH_AMOUNT_THRESHOLD = float(os.environ.get("FRAUD_HIGH_AMOUNT", "25000"))

# Demo authentication tokens -> user records. Fictional/demo only.
API_TOKENS = {
    "token-customer-1024": {"user_id": "CUST-1024", "role": "customer"},
    "token-customer-2048": {"user_id": "CUST-2048", "role": "customer"},
    "token-customer-4096": {"user_id": "CUST-4096", "role": "customer"},
    "token-analyst-1": {"user_id": "ANALYST-1", "role": "analyst"},
    "token-analyst-2": {"user_id": "ANALYST-2", "role": "analyst"},
    "token-admin": {"user_id": "ADMIN", "role": "admin"},
}
