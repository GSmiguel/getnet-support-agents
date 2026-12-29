import logging

from app.agents.contracts import AgentResult, Request
from app.agents.prompts import LANGUAGES, load, quoted
from app.errors import LLMError
from app.guardrails.output import invented_facts
from app.llm.client import LLM, ModelConfig

logger = logging.getLogger(__name__)


class PersonalityAgent:
    """Merges the agents' drafts into one reply in Getnet's voice, without changing facts."""

    def __init__(self, llm: LLM, config: ModelConfig):
        self._llm = llm
        self._config = config

    async def rewrite(self, request: Request, results: list[AgentResult]) -> str:
        draft = "\n\n".join(r.text for r in results)
        drafts = "\n\n".join(f"[{r.agent}, {r.status}]\n{r.text}" for r in results)
        prompt = "\n\n".join(
            [
                f"Write the reply in {LANGUAGES[request.language]}.",
                quoted("user_message", request.message),
                quoted("drafts", drafts),
            ]
        )
        try:
            run = await self._llm.run_agent(
                "personality", self._config, load("personality"), prompt
            )
        except LLMError:
            logger.warning("personality.failed_using_draft")
            return draft

        problems = invented_facts(f"{request.message}\n{draft}", run.text)
        problems += [
            r.handoff.protocol for r in results if r.handoff and r.handoff.protocol not in run.text
        ]
        if problems:
            logger.warning("personality.rejected_using_draft", extra={"problems": problems})
            return draft
        return run.text
