"""LangGraph investigation runtime.

An explicit state graph:

    intake -> evidence -> risk -> policy -> report -> [HUMAN REVIEW interrupt]
          -> finalize -> END

State is checkpointed (MemorySaver) so the graph can pause at the
human-review interrupt and be resumed later by an analyst disposition via
`Command(resume=...)`. The graph recommends a route only - the analyst makes
the consequential decision.
"""
from __future__ import annotations

from typing import Any, Optional, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from ..audit import AuditLog
from ..models import (
    AnalystDisposition,
    CaseRecord,
    CaseStatus,
    EvidenceBundle,
    IntakeExtraction,
    PolicyFindings,
    RecommendationReport,
    RiskAssessment,
)
from ..store import CaseStore
from .common import (
    InvestigationServices,
    assess_risk,
    build_report,
    collect_evidence,
    retrieve_policies,
    run_intake,
)
from .finalize import apply_disposition

RUNTIME_NAME = "langgraph"


class InvestigationState(TypedDict, total=False):
    case: CaseRecord
    intake: IntakeExtraction
    evidence: EvidenceBundle
    risk: RiskAssessment
    findings: PolicyFindings
    report: RecommendationReport
    disposition: dict[str, Any]


class LangGraphRuntime:
    name = RUNTIME_NAME

    def __init__(
        self,
        store: Optional[CaseStore] = None,
        audit: Optional[AuditLog] = None,
        services: Optional[InvestigationServices] = None,
    ):
        self.store = store or CaseStore()
        self.audit = audit or AuditLog()
        self.services = services or InvestigationServices()
        serde = JsonPlusSerializer(
            allowed_msgpack_modules=[
                ("app.models", name)
                for name in (
                    "AllegationType", "CaseStatus", "CaseRecord",
                    "IntakeExtraction", "DeviceStatus", "AuthStatus",
                    "EvidenceBundle", "RiskAssessment", "PolicyFindings",
                    "ReviewRoute", "Priority", "RecommendationReport",
                    "TransactionEvidence", "DeviceEvidence", "AuthEvidence",
                    "HistoryEvidence", "TransactionRecord", "PolicyCitation",
                    "DisputeHistoryEntry", "ComplaintSubmission",
                    "AnalystDisposition",
                )
            ]
        )
        self._checkpointer = MemorySaver(serde=serde)
        self._graph = self._build_graph()

    # -- graph construction -------------------------------------------------

    def _build_graph(self):
        g = StateGraph(InvestigationState)
        g.add_node("intake", self._intake_node)
        g.add_node("evidence", self._evidence_node)
        g.add_node("risk", self._risk_node)
        g.add_node("policy", self._policy_node)
        g.add_node("report", self._report_node)
        g.add_node("human_review", self._human_review_node)
        g.add_node("finalize", self._finalize_node)

        g.add_edge(START, "intake")
        g.add_edge("intake", "evidence")
        g.add_edge("evidence", "risk")
        g.add_edge("risk", "policy")
        g.add_edge("policy", "report")
        g.add_edge("report", "human_review")
        g.add_edge("human_review", "finalize")
        g.add_edge("finalize", END)
        return g.compile(checkpointer=self._checkpointer)

    @staticmethod
    def _config(case_id: str) -> dict:
        return {"configurable": {"thread_id": case_id}}

    # -- nodes --------------------------------------------------------------

    def _intake_node(self, state: InvestigationState) -> dict:
        case = state["case"]
        intake = run_intake(case)
        self.audit.record(
            case.case_id, RUNTIME_NAME, "intake.completed",
            {"allegation_category": intake.allegation_category.value,
             "validation_flags": intake.validation_flags,
             "model": intake.model},
        )
        return {"intake": intake}

    def _evidence_node(self, state: InvestigationState) -> dict:
        case = state["case"]
        evidence = collect_evidence(case, self.services)
        self.audit.record(
            case.case_id, RUNTIME_NAME, "evidence.collected",
            {"source_ids": evidence.collected_source_ids},
        )
        return {"evidence": evidence}

    def _risk_node(self, state: InvestigationState) -> dict:
        case = state["case"]
        risk = assess_risk(case, state["evidence"], self.services)
        self.audit.record(
            case.case_id, RUNTIME_NAME, "risk.assessed",
            {"indicators": risk.indicators,
             "contradictions": risk.contradictions,
             "missing_evidence": risk.missing_evidence},
        )
        return {"risk": risk}

    def _policy_node(self, state: InvestigationState) -> dict:
        case = state["case"]
        findings = retrieve_policies(case, state["risk"], self.services)
        self.audit.record(
            case.case_id, RUNTIME_NAME,
            "policy.abstained" if findings.abstained else "policy.retrieved",
            {"query": findings.query,
             "citations": [c.chunk_id for c in findings.citations],
             "abstain_reason": findings.abstain_reason},
        )
        return {"findings": findings}

    def _report_node(self, state: InvestigationState) -> dict:
        case = state["case"]
        case.intake = state["intake"]
        case.evidence = state["evidence"]
        case.risk = state["risk"]
        case.policy_findings = state["findings"]
        report = build_report(
            case, case.evidence, case.risk, case.policy_findings, RUNTIME_NAME
        )
        case.report = report
        case.status = CaseStatus.AWAITING_REVIEW
        case.checkpoint_ref = case.case_id  # langgraph thread id
        self.store.save(case)
        self.audit.record(
            case.case_id, RUNTIME_NAME, "report.generated",
            {"recommended_route": report.recommended_route.value,
             "priority": report.priority.value,
             "evidence_ids": report.evidence_ids,
             "policy_citations": [c.chunk_id for c in report.policy_citations]},
        )
        self.audit.record(
            case.case_id, RUNTIME_NAME, "review.requested",
            {"queue": "human_review", "report_generated_by": RUNTIME_NAME},
        )
        return {"report": report}

    def _human_review_node(self, state: InvestigationState) -> dict:
        """Pause the graph until an authorized analyst supplies a disposition."""
        report = state["report"]
        decision = interrupt(
            {
                "kind": "human_review_required",
                "case_id": state["case"].case_id,
                "recommended_route": report.recommended_route.value,
                "priority": report.priority.value,
            }
        )
        return {"disposition": decision}

    def _finalize_node(self, state: InvestigationState) -> dict:
        case = self.store.get(state["case"].case_id) or state["case"]
        disposition = AnalystDisposition.model_validate(state["disposition"])
        case = apply_disposition(case, disposition, self.audit, actor=RUNTIME_NAME)
        self.store.save(case)
        return {"case": case}

    # -- public interface ---------------------------------------------------

    def investigate(self, case: CaseRecord) -> RecommendationReport:
        """Run the graph up to the human-review interrupt. Returns the report."""
        config = self._config(case.case_id)
        if self._graph.get_state(config).next:
            raise RuntimeError(
                "Investigation already paused awaiting human review; "
                "resume it with an analyst disposition instead."
            )
        result = self._graph.invoke({"case": case}, config)
        return result["report"]

    def resume_after_review(
        self, case_id: str, disposition: AnalystDisposition
    ) -> CaseRecord:
        """Resume the paused graph with the analyst's disposition."""
        config = self._config(case_id)
        snapshot = self._graph.get_state(config)
        if not snapshot.next:
            raise RuntimeError(
                "No pending human-review interrupt for this case. The "
                "checkpoint may have been lost (checkpoints are in-memory); "
                "re-run the investigation."
            )
        result = self._graph.invoke(
            Command(resume=disposition.model_dump(mode="json")),
            config,
        )
        return result["case"]
