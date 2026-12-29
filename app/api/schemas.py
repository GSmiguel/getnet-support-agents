from typing import Literal

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, examples=["Can I sell through WhatsApp?"])
    user_id: str = Field(pattern=r"^[\w.@-]{1,64}$", examples=["cliente1988"])


class SourceOut(BaseModel):
    title: str
    url: str


class HandoffOut(BaseModel):
    protocol: str
    category: str
    priority: str


class ChatResponse(BaseModel):
    response: str
    status: Literal["ok", "degraded", "blocked"]
    agents_used: list[str]
    sources: list[SourceOut]
    handoff: HandoffOut | None
    trace_id: str
