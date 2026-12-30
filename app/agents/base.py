import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta

from pydantic import BaseModel, Field

from app.agents.contracts import AgentResult, Request, Step
from app.agents.prompts import LANGUAGES, load, quoted
from app.errors import LLMError
from app.guardrails.messages import text_for
from app.guardrails.output import unsupported_figures, without_figures
from app.llm.client import LLM, AgentRun, ModelConfig, Tool

logger = logging.getLogger(__name__)


class UnresolvedArgs(BaseModel):
    reason: str = Field(description="What is missing, in one sentence.")


class Unresolved:
    """Lets an agent state explicitly that it could not solve the request."""

    def __init__(self) -> None:
        self.reason: str | None = None

    async def _report(self, args: UnresolvedArgs) -> str:
        self.reason = args.reason
        return "Recorded. Now tell the user what you did find and what you could not confirm."

    def tool(self) -> Tool:
        return Tool(
            "report_unresolved",
            "Call this before answering when your sources or tools do not contain what the user "
            "needs, so that the system can offer a human. Do not call it for partial details "
            "the user did not ask for.",
            UnresolvedArgs,
            self._report,
        )


def today(request: Request) -> str:
    return f"Current date and time: {request.now:%A, %Y-%m-%d %H:%M} (São Paulo)."


def task_prompt(request: Request, step: Step, previous: list[AgentResult]) -> str:
    parts = [
        today(request),
        f"Answer in {LANGUAGES[request.language]}.",
        f"Your task: {step.task}",
        quoted("user_message", request.message),
    ]
    if previous:
        findings = "\n\n".join(f"[{r.agent}, {r.status}] {r.text}" for r in previous)
        parts.append(quoted("findings_from_other_agents", findings))
    return "\n\n".join(parts)


def given(request: Request, previous: list[AgentResult] = ()) -> list[str]:
    """What an agent knows before using any tool: the message, today's date, earlier findings."""
    days = [f"{request.now + timedelta(days=d):%Y-%m-%d %-d %-m}" for d in range(-1, 3)]
    return [request.message, f"{request.now:%H:%M}", *days, *(r.text for r in previous)]


async def keep_to_sources(
    agent: str,
    answer: str,
    known: list[str],
    language: str,
    revise: Callable[[list[str]], Awaitable[AgentRun]],
    timeout_s: float,
) -> str:
    """No figure reaches the customer unless a source has it. This does not rely on the prompt.

    The model gets one chance to correct the answer. A figure still without a source is cut, and
    the customer is told that something is missing. Returns "" when nothing is left.
    """
    figures = unsupported_figures(answer, known)
    if not figures:
        return answer
    logger.warning("agent.unsupported_figures", extra={"agent": agent, "figures": figures})
    try:
        async with asyncio.timeout(timeout_s):
            revised = await revise(figures)
        answer, known = revised.text, [*known, *revised.excerpts]
    except (LLMError, TimeoutError):
        logger.warning("agent.revision_failed", extra={"agent": agent})
    if remaining := unsupported_figures(answer, known):
        logger.warning("agent.figures_cut", extra={"agent": agent, "figures": remaining})
        if answer := without_figures(answer, remaining):
            answer += "\n\n" + text_for("partly_unconfirmed", language)
    return answer


async def rewrite_from(
    llm: LLM, agent: str, config: ModelConfig, prompt: str, answer: str, data: list[str], figures
) -> AgentRun:
    """Ask for the answer again, showing the data and the figures that are not in it."""
    content = "\n\n".join(
        [
            "Write the final version of this answer, in the same language. These figures are not "
            f"in the data below: {', '.join(figures)}. Someone calculated, estimated or assumed "
            "them. Remove them and whatever depends on them. If the data states the figure for "
            "the same thing, use it exactly as written. Say what could not be confirmed, and add "
            "no other facts.",
            quoted("answer", answer),
            quoted("data", "\n".join(data) or "none"),
        ]
    )
    return await llm.run_agent(agent, config, load(prompt), content)
