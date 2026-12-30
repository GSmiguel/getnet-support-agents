import asyncio
import logging

from app.agents.base import today
from app.agents.contracts import AgentResult, Request
from app.agents.prompts import LANGUAGES, load, quoted
from app.errors import LLMError
from app.guardrails.output import invented_facts
from app.llm.client import LLM, ModelConfig

logger = logging.getLogger(__name__)


class PersonalityAgent:
    """Merges two or more drafts into one reply, without changing facts.

    A single answer is not rewritten: every rewrite is a chance to change what it means.
    """

    def __init__(self, llm: LLM, config: ModelConfig, model_timeout_s: float):
        self._llm = llm
        self._config = config
        self._model_timeout_s = model_timeout_s

    async def rewrite(self, request: Request, results: list[AgentResult]) -> str:
        draft = "\n\n".join(r.text for r in results)
        drafts = "\n\n".join(f"[{r.agent}, {r.status}]\n{r.text}" for r in results)
        prompt = "\n\n".join(
            [
                today(request),
                f"Write the reply in {LANGUAGES[request.language]}.",
                quoted("user_message", request.message),
                quoted("drafts", drafts),
            ]
        )
        try:
            async with asyncio.timeout(self._model_timeout_s):
                run = await self._llm.run_agent(
                    "personality", self._config, load("personality"), prompt
                )
        except (LLMError, TimeoutError):
            logger.warning("personality.failed_using_draft")
            return draft

        if problems := invented_facts(f"{request.message}\n{draft}", run.text):
            logger.warning("personality.rejected_using_draft", extra={"problems": problems})
            return draft
        return run.text
