import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from app.api.schemas import ChatRequest, ChatResponse, HandoffOut, SourceOut
from app.bootstrap import build_orchestrator, create_anthropic
from app.config import Settings, get_settings
from app.db.pool import create_pool
from app.errors import LLMError
from app.guardrails.messages import text_for
from app.observability import telemetry
from app.rag.embeddings import Embedder

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, client=None, embedder=None, clock=None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        telemetry.setup(settings.log_level, settings.otel_exporter_otlp_endpoint)
        async with create_pool(settings.database_url) as pool:
            app.state.pool = pool
            app.state.orchestrator = build_orchestrator(
                settings,
                pool,
                embedder or Embedder(settings.embedding_model, settings.embedding_cache_dir),
                client or create_anthropic(settings),
                clock,
            )
            yield

    app = FastAPI(title="Getnet Multi-Agent Support", version="0.1.0", lifespan=lifespan)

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
    async def chat(body: ChatRequest, request: Request) -> ChatResponse:
        if len(body.message) > settings.max_message_chars:
            raise HTTPException(413, f"message exceeds {settings.max_message_chars} characters")
        with telemetry.span("chat") as current:
            trace_id = telemetry.current_trace_id()
            try:
                async with asyncio.timeout(settings.request_timeout_s):
                    result = await request.app.state.orchestrator.handle(body.message, body.user_id)
            except (LLMError, TimeoutError) as error:
                logger.error("chat.unavailable", extra={"error": str(error)})
                current.record_exception(error)
                detail = {"message": text_for("unavailable", "pt"), "trace_id": trace_id}
                raise HTTPException(503, detail) from error
            current.set_attribute("chat.status", result.status)
        return ChatResponse(
            response=result.response,
            status=result.status,
            agents_used=result.agents_used,
            sources=[SourceOut(title=s.title, url=s.url) for s in result.sources],
            handoff=HandoffOut(**result.handoff.model_dump()) if result.handoff else None,
            trace_id=trace_id,
        )

    return app
