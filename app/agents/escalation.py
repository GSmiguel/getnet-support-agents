import asyncio
import logging

from app.agents.base import given, task_prompt
from app.agents.contracts import AgentResult, Request, Step
from app.agents.prompts import load, quoted
from app.errors import LLMError
from app.guardrails.messages import text_for
from app.guardrails.output import unsupported_figures, without_figures
from app.llm.client import LLM, ModelConfig, Tool
from app.observability.telemetry import current_trace_id
from app.tools.handoff import FollowUpArgs, Handoff, HandoffArgs, HandoffQueue

logger = logging.getLogger(__name__)

MAX_SUMMARY_CHARS = 2000  # of each ticket that is not closed


class EscalationAgent:
    """Hands the conversation to a human with a useful summary.

    The model writes the ticket. The message to the customer is fixed text.
    """

    def __init__(self, llm: LLM, config: ModelConfig, queue: HandoffQueue):
        self._llm = llm
        self._config = config
        self._queue = queue

    async def run(self, request: Request, step: Step, previous: list[AgentResult]) -> AgentResult:
        handoff: Handoff | None = None
        # The operator needs what the customer said earlier too, as something the customer said.
        known = [*given(request, previous), *(m.text for m in request.history)]
        prompt = task_prompt(request, step, previous)

        # Told what the operator already has, the model can add only what is new.
        tickets = {t.protocol: t for t in await self._queue.not_closed(request.user_id)}
        if tickets:
            summaries = [
                f"[{t.protocol}, {t.category}, {t.status}] {t.summary[:MAX_SUMMARY_CHARS]}"
                for t in tickets.values()
            ]
            known += summaries
            prompt += "\n\n" + quoted("open_tickets", "\n\n".join(summaries))

        automatic = f"Encaminhamento automático. Mensagem do cliente: {request.message}"

        async def open_ticket(args: HandoffArgs) -> Handoff:
            continued = tickets.get(getattr(args, "continues", None))
            if continued and args.category == "fraud" and continued.category != "fraud":
                continued = None  # it must not disappear inside a ticket about something else
            return await self._queue.create(
                request.user_id,
                args,
                current_trace_id(),
                request.conversation_id,
                continued.protocol if continued else None,
            )

        async def create(args: HandoffArgs) -> str:
            nonlocal handoff
            if handoff is None:
                # The operator acts on this summary, so it follows the same rule as a reply.
                if figures := unsupported_figures(args.summary, known):
                    logger.warning("escalation.figures_cut", extra={"figures": figures})
                    args.summary = without_figures(args.summary, figures) or automatic
                if args.category == "fraud":
                    args.priority = "urgent"
                handoff = await open_ticket(args)
            return handoff.model_dump_json()

        tool = Tool(
            "create_handoff",
            "Open a ticket for a human operator. Call it exactly once.",
            FollowUpArgs if tickets else HandoffArgs,
            create,
            final=True,
        )
        calls = []
        try:
            # Half the time, so that code can still open the ticket if the model does not.
            async with asyncio.timeout(request.time_left() / 2):
                run = await self._llm.run_agent(
                    "escalation",
                    self._config,
                    load("escalation"),
                    prompt,
                    [tool],
                )
            calls = run.tool_calls
        except (LLMError, TimeoutError):
            logger.warning("escalation.llm_failed")

        # Reaching a human must not depend on the model cooperating.
        if handoff is None:
            args = HandoffArgs(category="other", priority="high", summary=automatic)
            handoff = await open_ticket(args)
        text = text_for("handoff", request.language).format(protocol=handoff.protocol)
        if handoff.category == "fraud":
            text += " " + text_for("fraud_advice", request.language)
        return AgentResult("escalation", "answered", text, tool_calls=calls, handoff=handoff)
