import logging

from app.agents.base import task_prompt
from app.agents.contracts import AgentResult, Request, Step
from app.agents.prompts import load
from app.errors import LLMError
from app.guardrails.messages import text_for
from app.llm.client import LLM, ModelConfig, Tool
from app.observability.telemetry import current_trace_id
from app.tools.handoff import Handoff, HandoffArgs, HandoffQueue

logger = logging.getLogger(__name__)


class EscalationAgent:
    """Hands the conversation to a human with a useful summary."""

    def __init__(self, llm: LLM, config: ModelConfig, queue: HandoffQueue):
        self._llm = llm
        self._config = config
        self._queue = queue

    async def run(self, request: Request, step: Step, previous: list[AgentResult]) -> AgentResult:
        handoff: Handoff | None = None

        async def create(args: HandoffArgs) -> str:
            nonlocal handoff
            if handoff is None:
                handoff = await self._queue.create(request.user_id, args, current_trace_id())
            return handoff.model_dump_json()

        tool = Tool(
            "create_handoff",
            "Open a ticket for a human operator. Call it exactly once.",
            HandoffArgs,
            create,
        )
        text, calls = "", []
        try:
            run = await self._llm.run_agent(
                "escalation",
                self._config,
                load("escalation"),
                task_prompt(request, step, previous),
                [tool],
            )
            text, calls = run.text, run.tool_calls
        except LLMError:
            logger.warning("escalation.llm_failed")

        # Reaching a human must not depend on the model cooperating.
        if handoff is None:
            summary = f"Encaminhamento automático. Mensagem do cliente: {request.message}"
            args = HandoffArgs(category="other", priority="high", summary=summary)
            handoff = await self._queue.create(request.user_id, args, current_trace_id())
            text = ""
        if handoff.protocol not in text:
            text = text_for("handoff", request.language).format(protocol=handoff.protocol)
        return AgentResult("escalation", "answered", text, tool_calls=calls, handoff=handoff)
