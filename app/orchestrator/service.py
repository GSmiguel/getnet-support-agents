"""Executes the Router's plan. The LLM decides what to do; this code decides how."""

import asyncio
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from app.agents.contracts import (
    AgentName,
    AgentResult,
    Message,
    Request,
    RoutePlan,
    Step,
)
from app.agents.personality import PersonalityAgent
from app.agents.router import RouterAgent
from app.errors import LLMError, LLMRefusal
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
    status: Literal["ok", "degraded", "blocked", "with_human"]
    agents_used: list[str]
    sources: list[Source] = field(default_factory=list)
    handoff: Handoff | None = None
    tool_calls: list[str] = field(default_factory=list)
    language: str = "pt"


@dataclass(frozen=True)
class TimeLimits:
    """Seconds. Limits that only bound each part add up to more than the customer waits, so every
    step also respects what is left of the request."""

    router_s: float
    step_s: float
    closing_s: float
    total_s: float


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
        limits: TimeLimits,
    ):
        self._router = router
        self._agents = agents
        self._personality = personality
        self._clock = clock
        self._limits = limits

    async def handle(
        self,
        message: str,
        user_id: str,
        history: Sequence[Message] = (),
        conversation_id: UUID | None = None,
    ) -> ChatResult:
        started = time.perf_counter()
        masked = pii.mask_input(message)
        request = Request(
            message=masked.text,
            user_id=user_id,
            now=self._clock(),
            history=history,
            conversation_id=conversation_id,
        )
        result = await self._process(request)
        result.response = pii.mask(result.response).text
        result.language = request.language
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
        end = asyncio.get_running_loop().time() + self._limits.total_s
        try:
            with span("router") as current:
                async with asyncio.timeout(self._limits.router_s):
                    plan = await self._router.route(request)
                current.set_attribute("route.safety", plan.safety)
                current.set_attribute("route.agents", [s.agent for s in plan.steps])
        except LLMRefusal:
            return ChatResult(text_for("unsafe", request.language), "blocked", ["router"])
        except TimeoutError as error:
            raise LLMError("the router timed out") from error
        request.language = plan.language
        if plan.safety != "ok":
            return ChatResult(text_for(plan.safety, plan.language), "blocked", ["router"])

        results = await self._execute(request, plan, end)
        answers = [r for r in results if r.text]
        if not answers:
            unavailable = text_for("unavailable", request.language)
            return ChatResult(unavailable, "degraded", ["router", *(r.agent for r in results)])

        drafts = [r for r in answers if r.agent != "escalation"]
        merged = len(drafts) > 1
        if merged:
            with span("personality"):
                soon = asyncio.get_running_loop().time() + self._limits.closing_s
                last = replace(request, deadline=min(end, soon))
                body = await self._personality.rewrite(last, drafts)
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

    def _time_for_step(self, end: float, keep: float) -> float:
        left = end - asyncio.get_running_loop().time() - keep
        return max(0, min(self._limits.step_s, left))

    @staticmethod
    def _findings_for(step: Step, results: list[AgentResult]) -> list[AgentResult]:
        """Account data goes only to a step that needs it, and never to one that searches the web:
        what an agent has read can end up in a search query."""
        if not step.needs_previous_result or step.knowledge_source == "web":
            return []
        return list(results)

    async def _execute(self, request: Request, plan: RoutePlan, end: float) -> list[AgentResult]:
        # A handoff always goes last, so the human receives what the other agents found.
        steps = [s for s in plan.steps if s.agent != "escalation"]
        escalation = next((s for s in plan.steps if s.agent == "escalation"), None)

        results: list[AgentResult] = []
        part = replace(request, shared=len(steps) > 1)
        for group in group_steps(steps):
            limit = self._time_for_step(end, keep=self._limits.closing_s)
            results += await asyncio.gather(
                *(
                    self._run_step(part, step, self._findings_for(step, results), limit)
                    for step in group
                )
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
            # Part of the closing time is left for merging the drafts.
            limit = self._time_for_step(end, keep=self._limits.closing_s / 3)
            results.append(await self._run_step(request, escalation, list(results), limit))
        return results

    @staticmethod
    def _needs_human(results: list[AgentResult]) -> bool:
        """Account problems need a person. An unanswered general question does not."""
        return any(r.agent == "customer_support" and r.status != "answered" for r in results)

    async def _run_step(
        self, request: Request, step: Step, previous: list[AgentResult], limit: float
    ) -> AgentResult:
        """One agent failing must not take down the others."""
        # The agent is told to finish earlier than it is stopped, so it can return what it has.
        request = replace(request, deadline=asyncio.get_running_loop().time() + limit * 0.9)
        with span(f"agent.{step.agent}") as current:
            try:
                async with asyncio.timeout(limit):
                    result = await self._agents[step.agent].run(request, step, previous)
            except Exception as error:
                current.record_exception(error)
                logger.exception("agent.failed", extra={"agent": step.agent})
                result = AgentResult(step.agent, "failed", "")
            current.set_attribute("agent.status", result.status)
            return result
