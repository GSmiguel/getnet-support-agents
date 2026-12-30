from app.agents.base import earlier_messages
from app.agents.contracts import Request, RoutePlan
from app.agents.prompts import load, quoted
from app.errors import LLMError
from app.llm.client import LLM, ModelConfig

MAX_STEPS = 3


class RouterAgent:
    """Decides which agents handle a message, in which order. Never answers the user."""

    def __init__(self, llm: LLM, config: ModelConfig):
        self._llm = llm
        self._config = config

    async def route(self, request: Request) -> RoutePlan:
        plan = await self._llm.structured(
            "router",
            self._config,
            load("router"),
            "\n\n".join([*earlier_messages(request), quoted("user_message", request.message)]),
            RoutePlan,
        )
        if plan.safety == "ok" and not plan.steps:
            raise LLMError("router returned no steps")
        plan.steps = plan.steps[:MAX_STEPS]
        return plan
