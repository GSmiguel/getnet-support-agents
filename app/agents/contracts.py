"""Messages exchanged between the orchestrator and the agents."""

import asyncio
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.llm.client import Source
from app.tools.handoff import Handoff

AgentName = Literal["knowledge", "customer_support", "escalation"]
Author = Literal["customer", "assistant", "operator"]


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


@dataclass(frozen=True)
class Message:
    author: Author
    text: str


@dataclass
class Request:
    message: str
    user_id: str
    now: datetime
    language: str = "pt"
    history: Sequence[Message] = ()  # earlier messages, oldest first
    conversation_id: UUID | None = None
    shared: bool = False  # whether another agent answers part of the same message
    deadline: float = math.inf  # event loop time by which the current step must have answered

    def time_left(self) -> float:
        return max(0, self.deadline - asyncio.get_running_loop().time())


@dataclass
class AgentResult:
    agent: AgentName
    status: Literal["answered", "unresolved", "failed"]
    text: str
    sources: list[Source] = field(default_factory=list)
    tool_calls: list[str] = field(default_factory=list)
    handoff: Handoff | None = None
