from psycopg_pool import AsyncConnectionPool

from app.agents.base import Unresolved, given, keep_to_sources, rewrite_from, task_prompt
from app.agents.contracts import AgentResult, Request, Step
from app.agents.prompts import load
from app.guardrails.messages import text_for
from app.llm.client import LLM, ModelConfig
from app.tools.customer import CustomerTools


class CustomerSupportAgent:
    """Answers questions about the customer's own account, sales, deposits and terminals."""

    def __init__(self, llm: LLM, config: ModelConfig, pool: AsyncConnectionPool):
        self._llm = llm
        self._config = config
        self._pool = pool

    async def run(self, request: Request, step: Step, previous: list[AgentResult]) -> AgentResult:
        unresolved = Unresolved()
        tools = CustomerTools(self._pool, request.user_id, request.now).tools()
        run = await self._llm.run_agent(
            "customer_support",
            self._config,
            load("support"),
            task_prompt(request, step, previous),
            [*tools, unresolved.tool()],
        )
        known = [*given(request, previous), *run.evidence]
        answer = await keep_to_sources(
            "customer_support",
            run.text,
            known,
            request,
            lambda figures: rewrite_from(
                self._llm, "customer_support", self._config, "support", run.text, known, figures
            ),
        )
        return AgentResult(
            "customer_support",
            "unresolved" if unresolved.reason or not answer else "answered",
            answer or text_for("unconfirmed", request.language),
            run.sources,
            run.tool_calls,
        )
