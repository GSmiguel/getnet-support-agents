import asyncio
import logging

from app.agents.base import given, task_prompt
from app.agents.contracts import AgentResult, Request, Step
from app.agents.prompts import load
from app.errors import LLMError
from app.guardrails.messages import text_for
from app.guardrails.output import unsupported_figures, without_figures
from app.llm.client import LLM, ModelConfig, Tool
from app.observability.telemetry import current_trace_id
from app.tools.handoff import Handoff, HandoffArgs, HandoffQueue

logger = logging.getLogger(__name__)


class EscalationAgent:
    """Hands the conversation to a human with a useful summary.

    The model writes the ticket. The message to the customer is fixed text.
    """

    def __init__(self, llm: LLM, config: ModelConfig, queue: HandoffQueue, model_timeout_s: float):
        self._llm = llm
        self._config = config
        self._queue = queue
        self._model_timeout_s = model_timeout_s

    async def run(self, request: Request, step: Step, previous: list[AgentResult]) -> AgentResult:
        handoff: Handoff | None = None
        known = given(request, previous)

        automatic = f"Encaminhamento automático. Mensagem do cliente: {request.message}"

        async def create(args: HandoffArgs) -> str:
            nonlocal handoff
            if handoff is None:
                # The operator acts on this summary, so it follows the same rule as a reply.
                if figures := unsupported_figures(args.summary, known):
                    logger.warning("escalation.figures_cut", extra={"figures": figures})
                    args.summary = without_figures(args.summary, figures) or automatic
                if args.category == "fraud":
                    args.priority = "urgent"
                handoff = await self._queue.create(request.user_id, args, current_trace_id())
            return handoff.model_dump_json()

        tool = Tool(
            "create_handoff",
            "Open a ticket for a human operator. Call it exactly once.",
            HandoffArgs,
            create,
            final=True,
        )
        calls = []
        try:
            async with asyncio.timeout(self._model_timeout_s):
                run = await self._llm.run_agent(
                    "escalation",
                    self._config,
                    load("escalation"),
                    task_prompt(request, step, previous),
                    [tool],
                )
            calls = run.tool_calls
        except (LLMError, TimeoutError):
            logger.warning("escalation.llm_failed")

        # Reaching a human must not depend on the model cooperating.
        if handoff is None:
            args = HandoffArgs(category="other", priority="high", summary=automatic)
            handoff = await self._queue.create(request.user_id, args, current_trace_id())
        text = text_for("handoff", request.language).format(protocol=handoff.protocol)
        if handoff.category == "fraud":
            text += " " + text_for("fraud_advice", request.language)
        return AgentResult("escalation", "answered", text, tool_calls=calls, handoff=handoff)
