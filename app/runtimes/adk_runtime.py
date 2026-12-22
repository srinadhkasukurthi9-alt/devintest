"""Google ADK investigation runtime.

A SequentialAgent coordinator runs specialized custom agents
(intake -> evidence -> risk -> policy -> report) sharing session state.
Human review is an application-level approval gate: the investigation run
stops after the reporting agent; a separate FinalizeAgent run (on the same
session, same shared state) is invoked only when an authorized analyst
records a disposition. No LLM calls are required - agents wrap approved
read-only tool functions, which keeps outputs deterministic and comparable
with the LangGraph runtime.
"""
from __future__ import annotations

import asyncio
from typing import Any, Optional

from google.adk.agents import BaseAgent, SequentialAgent
from google.adk.events import Event, EventActions
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import ConfigDict

from ..audit import AuditLog
from ..models import (
    AnalystDisposition,
    CaseRecord,
    CaseStatus,
    RecommendationReport,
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

RUNTIME_NAME = "adk"
APP_NAME = "fintrust_investigation"


class _StepAgent(BaseAgent):
    """Custom ADK agent wrapping one approved tool step of the pipeline."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    step: str = ""
    services: Any = None
    store: Any = None
    audit: Any = None

    async def _run_async_impl(self, ctx):
        state = ctx.session.state
        case = CaseRecord.model_validate(state["case"])
        delta: dict[str, Any] = {}
        aid = case.case_id
        audit = self.audit

        if self.step == "intake":
            intake = run_intake(case)
            case.intake = intake
            delta["intake"] = intake.model_dump(mode="json")
            audit.record(aid, RUNTIME_NAME, "intake.completed", {
                "allegation_category": intake.allegation_category.value,
                "validation_flags": intake.validation_flags,
                "model": intake.model})

        elif self.step == "evidence":
            evidence = collect_evidence(case, self.services)
            case.evidence = evidence
            delta["evidence"] = evidence.model_dump(mode="json")
            audit.record(aid, RUNTIME_NAME, "evidence.collected",
                         {"source_ids": evidence.collected_source_ids})

        elif self.step == "risk":
            risk = assess_risk(case, case.evidence, self.services)
            case.risk = risk
            delta["risk"] = risk.model_dump(mode="json")
            audit.record(aid, RUNTIME_NAME, "risk.assessed", {
                "indicators": risk.indicators,
                "contradictions": risk.contradictions,
                "missing_evidence": risk.missing_evidence})

        elif self.step == "policy":
            findings = retrieve_policies(case, case.risk, self.services)
            case.policy_findings = findings
            delta["findings"] = findings.model_dump(mode="json")
            audit.record(
                aid, RUNTIME_NAME,
                "policy.abstained" if findings.abstained else "policy.retrieved",
                {"query": findings.query,
                 "citations": [c.chunk_id for c in findings.citations],
                 "abstain_reason": findings.abstain_reason})

        elif self.step == "report":
            report = build_report(
                case, case.evidence, case.risk, case.policy_findings, RUNTIME_NAME
            )
            case.report = report
            case.status = CaseStatus.AWAITING_REVIEW
            case.checkpoint_ref = ctx.session.id
            self.store.save(case)
            delta["report"] = report.model_dump(mode="json")
            audit.record(aid, RUNTIME_NAME, "report.generated", {
                "recommended_route": report.recommended_route.value,
                "priority": report.priority.value,
                "evidence_ids": report.evidence_ids,
                "policy_citations": [c.chunk_id for c in report.policy_citations]})
            audit.record(aid, RUNTIME_NAME, "review.requested",
                         {"queue": "human_review", "report_generated_by": RUNTIME_NAME})

        delta["case"] = case.model_dump(mode="json")
        yield Event(
            invocation_id=ctx.invocation_id,
            author=self.name,
            actions=EventActions(state_delta=delta),
        )


class _FinalizeAgent(BaseAgent):
    """Applies the analyst disposition. Runs only after human approval."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    store: Any = None
    audit: Any = None

    async def _run_async_impl(self, ctx):
        state = ctx.session.state
        case = CaseRecord.model_validate(state["case"])
        disposition = AnalystDisposition.model_validate(state["disposition"])
        case = apply_disposition(case, disposition, self.audit, actor=RUNTIME_NAME)
        self.store.save(case)
        yield Event(
            invocation_id=ctx.invocation_id,
            author=self.name,
            actions=EventActions(
                state_delta={"case": case.model_dump(mode="json")}
            ),
        )


class AdkRuntime:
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
        self._sessions = InMemorySessionService()

        def mk(step: str) -> _StepAgent:
            return _StepAgent(
                name=f"{step}_agent",
                step=step,
                services=self.services,
                store=self.store,
                audit=self.audit,
            )

        coordinator = SequentialAgent(
            name="investigation_coordinator",
            description=(
                "Runs the FinTrust investigation pipeline: intake, evidence, "
                "risk, policy retrieval and normalized reporting, then pauses "
                "for the application-level human approval gate."
            ),
            sub_agents=[
                mk("intake"), mk("evidence"), mk("risk"), mk("policy"), mk("report")
            ],
        )
        self._investigate_runner = Runner(
            agent=coordinator,
            app_name=APP_NAME,
            session_service=self._sessions,
        )
        self._finalize_runner = Runner(
            agent=_FinalizeAgent(
                name="disposition_finalize_agent",
                store=self.store,
                audit=self.audit,
            ),
            app_name=APP_NAME,
            session_service=self._sessions,
        )

    async def _drain(self, runner: Runner, user_id: str, session_id: str,
                     state_delta: dict | None = None):
        msg = types.Content(
            role="user", parts=[types.Part(text="run")]
        )
        async for _ in runner.run_async(
            user_id=user_id, session_id=session_id,
            new_message=msg, state_delta=state_delta,
        ):
            pass

    def investigate(self, case: CaseRecord) -> RecommendationReport:
        # A unique session per run allows re-investigation of a case that was
        # returned for analysis (create_session rejects duplicate ids).
        import uuid

        session_id = f"{case.case_id}-{uuid.uuid4().hex[:8]}"

        async def go():
            await self._sessions.create_session(
                app_name=APP_NAME,
                user_id="investigation-system",
                session_id=session_id,
                state={"case": case.model_dump(mode="json")},
            )
            await self._drain(
                self._investigate_runner, "investigation-system", session_id
            )
            session = await self._sessions.get_session(
                app_name=APP_NAME, user_id="investigation-system",
                session_id=session_id,
            )
            return RecommendationReport.model_validate(session.state["report"])

        return asyncio.run(go())

    def resume_after_review(
        self, case_id: str, disposition: AnalystDisposition
    ) -> CaseRecord:
        case = self.store.get(case_id)
        if not case:
            raise RuntimeError(f"Case {case_id} not found")
        session_id = case.checkpoint_ref or case_id

        async def go():
            session = await self._sessions.get_session(
                app_name=APP_NAME, user_id="investigation-system",
                session_id=session_id,
            )
            if session is None:
                raise RuntimeError(
                    "ADK session not found for this case. Sessions are "
                    "in-memory and may have been lost on restart; re-run "
                    "the investigation."
                )
            await self._drain(
                self._finalize_runner,
                user_id="investigation-system",
                session_id=session_id,
                state_delta={"disposition": disposition.model_dump(mode="json")},
            )
            session = await self._sessions.get_session(
                app_name=APP_NAME, user_id="investigation-system",
                session_id=session_id,
            )
            return CaseRecord.model_validate(session.state["case"])

        return asyncio.run(go())
