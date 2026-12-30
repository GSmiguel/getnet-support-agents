from datetime import datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field

from app.agents.contracts import Author
from app.conversations.store import StoredMessage


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, examples=["Can I sell through WhatsApp?"])
    user_id: str = Field(pattern=r"^[\w.@-]{1,64}$", examples=["cliente1988"])
    conversation_id: UUID | None = Field(
        default=None, description="From an earlier reply, to continue it. Empty starts a new one."
    )


class SourceOut(BaseModel):
    title: str
    url: str


class HandoffOut(BaseModel):
    protocol: str
    category: str
    priority: str


class ChatResponse(BaseModel):
    response: str
    status: Literal["ok", "degraded", "blocked", "with_human"]
    agents_used: list[str]
    sources: list[SourceOut]
    handoff: HandoffOut | None
    trace_id: str
    conversation_id: UUID


class MessageOut(BaseModel):
    id: int
    author: Author
    text: str
    created_at: datetime

    @classmethod
    def of(cls, message: StoredMessage) -> Self:
        return cls(**vars(message))


class TicketOut(HandoffOut):
    status: str
    user_id: str
    summary: str
    operator: str | None
    resolution: str | None
    trace_id: str | None
    created_at: datetime


class TicketDetailOut(TicketOut):
    messages: list[MessageOut]


class OperatorReplyIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class CloseIn(BaseModel):
    resolution: str = Field(min_length=1, max_length=2000, description="Not shown to the customer.")
