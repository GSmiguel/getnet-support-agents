"""Executes the Router's plan. The LLM decides what to do; this code decides how."""

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

from app.agents.contracts import AgentName, AgentResult, Request, RoutePlan, Step
from app.agents.personality import PersonalityAgent
from app.agents.router import RouterAgent
from app.errors import LLMRefusal
from app.guardrails import pii
from app.guardrails.messages import text_for
from app.llm.client import Source
from app.observability.telemetry import span
from app.tools.handoff import Handoff

logger = logging.getLogger(__name__)


class Agent(Protocol):
    async def run(
        self, request: Request, step: Step, previous: list[AgentResult]
    ) -> AgentResult: ...


@dataclass
class ChatResult:
    response: str
    status: Literal["ok", "degraded", "blocked"]
    agents_used: list[str]
    sources: list[Source] = field(default_factory=list)
    handoff: Handoff | None = None
    tool_calls: list[str] = field(default_factory=list)


def group_steps(steps: list[Step]) -> list[list[Step]]:
    """Consecutive independent steps share a group and run in parallel."""
    groups: list[list[Step]] = []
    for step in steps:
        if not groups or step.needs_previous_result:
            groups.append([])
        groups[-1].append(step)
    return groups


class Orchestrator:
    def __init__(
        self,
        router: RouterAgent,
        agents: dict[AgentName, Agent],
        personality: PersonalityAgent,
        clock: Callable[[], datetime],
        step_timeout_s: float,
    ):
        self._router = router
        self._agents = agents
        self._personality = personality
        self._clock = clock
        self._step_timeout_s = step_timeout_s

    async def handle(self, message: str, user_id: str) -> ChatResult:
        started = time.perf_counter()
        masked = pii.mask(message)
        request = Request(message=masked.text, user_id=user_id, now=self._clock())
        result = await self._process(request)
        result.response = pii.mask(result.response).text
        logger.info(
            "chat.completed",
            extra={
                "status": result.status,
                "agents": result.agents_used,
                "tools": result.tool_calls,
                "sources": len(result.sources),
                "handoff": result.handoff is not None,
                "masked_input": masked.found,
                "latency_ms": round((time.perf_counter() - started) * 1000),
            },
        )
        return result

    async def _process(self, request: Request) -> ChatResult:
        try:
            with span("router") as current:
                plan = await self._router.route(request)
                current.set_attribute("route.safety", plan.safety)
                current.set_attribute("route.agents", [s.agent for s in plan.steps])
        except LLMRefusal:
            return ChatResult(text_for("unsafe", request.language), "blocked", ["router"])
        request.language = plan.language
        if plan.safety != "ok":
            return ChatResult(text_for(plan.safety, plan.language), "blocked", ["router"])

        results = await self._execute(request, plan)
        answers = [r for r in results if r.text]
        if not answers:
            unavailable = text_for("unavailable", request.language)
            return ChatResult(unavailable, "degraded", ["router", *(r.agent for r in results)])

        drafts = [r for r in answers if r.agent != "escalation"]
        merged = len(drafts) > 1
        if merged:
            with span("personality"):
                body = await self._personality.rewrite(request, drafts)
        else:
            body = "".join(r.text for r in drafts)
        return ChatResult(
            response="\n\n".join(filter(None, [body, *self._notices(request, results)])),
            status="degraded" if any(r.status == "failed" for r in results) else "ok",
            agents_used=[
                "router",
                *dict.fromkeys(r.agent for r in results),
                *(["personality"] if merged else []),
            ],
            sources=list({s.url: s for r in results for s in r.sources}.values()),
            handoff=next((r.handoff for r in results if r.handoff), None),
            tool_calls=[c for r in results for c in r.tool_calls],
        )

    @staticmethod
    def _notices(request: Request, results: list[AgentResult]) -> list[str]:
        """What the customer must know in every case: fixed text, never left to a model."""
        notices = []
        answered = any(r.text and r.agent != "escalation" for r in results)
        if answered and any(r.status == "failed" for r in results):
            notices.append(text_for("partly_unavailable", request.language))
        if handed_over := [r.text for r in results if r.handoff]:
            notices += handed_over
        elif any(r.status == "unresolved" for r in results):
            notices.append(text_for("offer_human", request.language))
        return notices

    async def _execute(self, request: Request, plan: RoutePlan) -> list[AgentResult]:
        # A handoff always goes last, so the human receives what the other agents found.
        steps = [s for s in plan.steps if s.agent != "escalation"]
        escalation = next((s for s in plan.steps if s.agent == "escalation"), None)

        results: list[AgentResult] = []
        for group in group_steps(steps):
            previous = list(results)
            results += await asyncio.gather(
                *(self._run_step(request, step, previous) for step in group)
            )
        if escalation is None and self._needs_human(results):
            escalation = Step(
                agent="escalation",
                task="The support agent could not resolve this. Hand it to a human.",
                knowledge_source=None,
                search_query=None,
                needs_previous_result=True,
            )
        if escalation:
            results.append(await self._run_step(request, escalation, list(results)))
        return results

    @staticmethod
    def _needs_human(results: list[AgentResult]) -> bool:
        """Account problems need a person. An unanswered general question does not."""
        return any(r.agent == "customer_support" and r.status != "answered" for r in results)

    async def _run_step(
        self, request: Request, step: Step, previous: list[AgentResult]
    ) -> AgentResult:
        """One agent failing must not take down the others."""
        with span(f"agent.{step.agent}") as current:
            try:
                async with asyncio.timeout(self._step_timeout_s):
                    result = await self._agents[step.agent].run(request, step, previous)
            except Exception as error:
                current.record_exception(error)
                logger.exception("agent.failed", extra={"agent": step.agent})
                result = AgentResult(step.agent, "failed", "")
            current.set_attribute("agent.status", result.status)
            return result
