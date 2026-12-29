"""Messages exchanged between the orchestrator and the agents."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.llm.client import Source
from app.tools.handoff import Handoff

AgentName = Literal["knowledge", "customer_support", "escalation"]


class Step(BaseModel):
    agent: AgentName
    task: str = Field(description="What this agent must find out or do, in one sentence.")
    knowledge_source: Literal["getnet", "web"] | None = Field(
        description="Knowledge steps only: 'getnet' for Getnet topics, 'web' for general or live "
        "information. Null for other agents."
    )
    search_query: str | None = Field(
        description="Knowledge steps only: search keywords. In Brazilian Portuguese for 'getnet'."
    )
    needs_previous_result: bool = Field(
        description="True if this step can only start after the earlier steps finish."
    )


class RoutePlan(BaseModel):
    language: Literal["pt", "en", "es"] = Field(description="Language the user wrote in.")
    safety: Literal["ok", "unsafe", "prompt_injection", "out_of_scope"]
    steps: list[Step] = Field(description="1 to 3 steps, or empty when safety is not 'ok'.")


@dataclass
class Request:
    message: str
    user_id: str
    now: datetime
    language: str = "pt"


@dataclass
class AgentResult:
    agent: AgentName
    status: Literal["answered", "unresolved", "failed"]
    text: str
    sources: list[Source] = field(default_factory=list)
    tool_calls: list[str] = field(default_factory=list)
    handoff: Handoff | None = None
