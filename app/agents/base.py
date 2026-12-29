from pydantic import BaseModel, Field

from app.agents.contracts import AgentResult, Request, Step
from app.agents.prompts import LANGUAGES, quoted
from app.llm.client import Tool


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


def task_prompt(request: Request, step: Step, previous: list[AgentResult]) -> str:
    parts = [
        f"Current date and time: {request.now:%A, %Y-%m-%d %H:%M} (São Paulo).",
        f"Answer in {LANGUAGES[request.language]}.",
        f"Your task: {step.task}",
        quoted("user_message", request.message),
    ]
    if previous:
        findings = "\n\n".join(f"[{r.agent}, {r.status}] {r.text}" for r in previous)
        parts.append(quoted("findings_from_other_agents", findings))
    return "\n\n".join(parts)
