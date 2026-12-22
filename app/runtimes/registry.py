"""Runtime registry: both runtimes sit behind the same interface.

    investigate(case) -> RecommendationReport        (pauses for human review)
    resume_after_review(case_id, disposition) -> CaseRecord
"""
from __future__ import annotations

from typing import Optional

from ..audit import AuditLog
from ..store import CaseStore
from .adk_runtime import AdkRuntime
from .common import InvestigationServices
from .langgraph_runtime import LangGraphRuntime

_RUNTIMES = {"langgraph": LangGraphRuntime, "adk": AdkRuntime}


def runtime_names() -> list[str]:
    return list(_RUNTIMES)


def get_runtime(
    name: str,
    store: Optional[CaseStore] = None,
    audit: Optional[AuditLog] = None,
    services: Optional[InvestigationServices] = None,
):
    try:
        cls = _RUNTIMES[name]
    except KeyError:
        raise ValueError(
            f"Unknown runtime '{name}'. Available: {list(_RUNTIMES)}"
        )
    return cls(store=store, audit=audit, services=services)
