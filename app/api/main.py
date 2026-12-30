import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from app.api import operator
from app.api.auth import Identity, Tokens, customer
from app.api.limits import RateLimiter
from app.api.schemas import ChatRequest, ChatResponse, HandoffOut, MessageOut, SourceOut
from app.bootstrap import build_orchestrator, create_anthropic
from app.config import Settings, get_settings
from app.conversations.service import ChatService
from app.conversations.store import Conversations
from app.db.pool import create_pool
from app.errors import ConversationExpired, ConversationNotFound, LLMError
from app.guardrails.messages import text_for
from app.observability import telemetry
from app.rag.embeddings import Embedder
from app.tools.handoff import HandoffQueue

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, client=None, embedder=None, clock=None) -> FastAPI:
    settings = settings or get_settings()
    tokens = Tokens(settings.auth_secret)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        telemetry.setup(settings.log_level, settings.otel_exporter_otlp_endpoint)
        async with create_pool(settings.database_url) as pool:
            app.state.pool = pool
            app.state.limiter = RateLimiter(pool, settings.rate_limit_per_minute)
            app.state.queue = HandoffQueue(pool)
            app.state.conversations = Conversations(
                pool, settings.conversation_ttl_hours, settings.conversation_retention_days
            )
            orchestrator = build_orchestrator(
                settings,
                pool,
                embedder or Embedder(settings.embedding_model, settings.embedding_cache_dir),
                client or create_anthropic(settings),
                clock,
            )
            app.state.chat = ChatService(app.state.conversations, app.state.queue, orchestrator)
            yield

    app = FastAPI(title="Getnet Multi-Agent Support", version="0.1.0", lifespan=lifespan)
    app.state.tokens = tokens
    app.include_router(operator.router)

    @app.get("/health", summary="Is the process up?")
    async def health() -> dict:
        return {"status": "ok"}

    @app.get("/ready", summary="Can it answer? Checks the database and the search index")
    async def ready(request: Request) -> JSONResponse:
        try:
            async with request.app.state.pool.connection() as conn:
                row = await (await conn.execute("SELECT count(*) AS n FROM chunks")).fetchone()
            chunks = row["n"]
        except Exception:
            logger.exception("ready.failed")
            chunks = 0
        return JSONResponse(
            {"ready": chunks > 0, "indexed_chunks": chunks}, status_code=200 if chunks else 503
        )

    @app.post("/chat")
    async def chat(
        body: ChatRequest, request: Request, caller: Annotated[Identity, Depends(customer)]
    ) -> ChatResponse:
        if body.user_id != caller.sub:
            raise HTTPException(403, "user_id is not the customer this token was issued to")
        if len(body.message) > settings.max_message_chars:
            raise HTTPException(413, f"message exceeds {settings.max_message_chars} characters")
        state = request.app.state
        conversation = None
        with telemetry.span("chat") as current:
            trace_id = telemetry.current_trace_id()
            try:
                if wait := await state.limiter.seconds_to_wait(caller.sub):
                    headers = {"Retry-After": str(wait)}
                    raise HTTPException(429, "too many requests", headers=headers)
                conversation = await (
                    state.conversations.resume(caller.sub, body.conversation_id)
                    if body.conversation_id
                    else state.conversations.start(caller.sub)
                )
                async with asyncio.timeout(settings.request_timeout_s):
                    result = await state.chat.reply(conversation, body.message)
            except ConversationNotFound as error:
                raise HTTPException(404, "no such conversation") from error
            except ConversationExpired as error:
                raise HTTPException(
                    410, "conversation expired: send the message without conversation_id"
                ) from error
            except (LLMError, TimeoutError, psycopg.Error) as error:
                logger.error("chat.unavailable", extra={"error": str(error)})
                current.record_exception(error)
                detail = {
                    "message": text_for(
                        "unavailable", conversation.language if conversation else "pt"
                    ),
                    "trace_id": trace_id,
                    "conversation_id": str(conversation.id) if conversation else None,
                }
                raise HTTPException(503, detail) from error
            current.set_attribute("chat.status", result.status)
        return ChatResponse(
            response=result.response,
            status=result.status,
            agents_used=result.agents_used,
            sources=[SourceOut(title=s.title, url=s.url) for s in result.sources],
            handoff=HandoffOut(**result.handoff.model_dump()) if result.handoff else None,
            trace_id=trace_id,
            conversation_id=conversation.id,
        )

    @app.get(
        "/conversations/{conversation_id}/messages",
        summary="Read a conversation, including what a human answered",
    )
    async def read_messages(
        conversation_id: UUID,
        request: Request,
        caller: Annotated[Identity, Depends(customer)],
        after: int = 0,
    ) -> list[MessageOut]:
        try:
            messages = await request.app.state.conversations.owned_messages(
                caller.sub, conversation_id, after
            )
        except ConversationNotFound as error:
            raise HTTPException(404, "no such conversation") from error
        return [MessageOut.of(m) for m in messages]

    return app
