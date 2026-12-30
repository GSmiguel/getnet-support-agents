import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import psycopg
import pytest

from app.api.auth import Tokens
from app.api.main import create_app
from app.config import Settings
from app.db.pool import migrate, seed
from app.rag.index import build_index
from tests.fakes import FakeClaude, FakeEmbedder

NOW = datetime(2026, 12, 29, 10, 0, tzinfo=ZoneInfo("America/Sao_Paulo"))  # a Tuesday
SECRET = "test-secret-with-at-least-32-characters"

PAGES = [
    (
        "https://www.getnet.net/br/crediario",
        "Crediário",
        "product",
        "O crediário permite parcelar em até 48x. O prazo varia com o emissor do cartão.",
    ),
    (
        "https://www.getnet.net/br/get-ajuda/erros/erro-adq-1-19",
        "Erro ADQ 1-19: Erro de conexão",
        "help",
        "Clique na tecla de Função. Insira o número 59.",
    ),
    (
        "https://www.getnet.net/br/get-ajuda/erros/erro-adq-4-91",
        "Erro ADQ 4-91: Erro na aprovação da venda",
        "help",
        "Clique na tecla de Função. Insira o número 38.",
    ),
    (
        "https://www.getnet.net/br/blog/crediario",
        "Blog sobre crediário",
        "blog",
        "O crediário permite parcelar em até 48x com o emissor do cartão.",
    ),
    (
        "https://www.getnet.net/br/get-ajuda/chargeback",
        "Chargeback",
        "help",
        "Chargeback: o portador contesta uma compra.",
    ),
    ("https://www.getnet.net/en/chargeback", "Chargeback", "help", "Chargeback dispute."),
    (
        "https://www.getnet.net/br/split",
        "Split",
        "product",
        # Long enough to become four chunks of the same page.
        *(f"Split marketplace {i}. " + f"Texto de apoio {i}. " * 25 for i in range(4)),
    ),
]


@pytest.fixture(scope="session")
def database_url(tmp_path_factory):
    """TEST_DATABASE_URL (CI service container), or an embedded Postgres with pgvector."""
    if url := os.getenv("TEST_DATABASE_URL"):
        yield url
        return
    import pgserver

    server = pgserver.get_server(tmp_path_factory.mktemp("pg"), cleanup_mode="stop")
    yield server.get_uri()
    server.cleanup()


@pytest.fixture(scope="session")
def database(database_url, tmp_path_factory):
    snapshot = tmp_path_factory.mktemp("data") / "snapshot.jsonl"
    records = [
        {
            "url": url,
            "title": title,
            "locale": url.split("/")[3],
            "doc_type": doc_type,
            "fetched_at": "2026-12-29",
            "sections": [{"heading": title, "text": body} for body in bodies],
        }
        for url, title, doc_type, *bodies in PAGES
    ]
    snapshot.write_text("\n".join(json.dumps(r) for r in records))

    async def prepare():
        await migrate(database_url)
        await seed(database_url)
        await build_index(database_url, snapshot, FakeEmbedder(), force=True)

    asyncio.run(prepare())
    return database_url


@pytest.fixture
def sql(database):
    def run(query: str, *params):
        with psycopg.connect(database, autocommit=True) as conn:
            cursor = conn.execute(query, params)
            return cursor.fetchall() if cursor.description else None

    run("DELETE FROM handoffs")
    run("DELETE FROM rate_limits")
    run("DELETE FROM conversations")
    return run


@asynccontextmanager
async def http_client(database_url, claude=None, **overrides):
    """The real HTTP app with a scripted Claude."""
    defaults = {"auth_secret": SECRET, "rate_limit_per_minute": 10_000}
    settings = Settings(_env_file=None, database_url=database_url, **defaults | overrides)
    app = create_app(settings, claude or FakeClaude(), FakeEmbedder(), clock=lambda: NOW)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


def bearer(subject, role="customer", ttl=timedelta(minutes=5), secret=SECRET) -> dict:
    return {"Authorization": f"Bearer {Tokens(secret).issue(subject, role, ttl)}"}


@pytest.fixture
def chat(database, sql):
    """Send one message and return the HTTP response."""

    async def send(
        claude,
        message="hello",
        user_id="cliente1988",
        conversation_id=None,
        headers=None,
        **overrides,
    ):
        headers = bearer(user_id or "nobody") if headers is None else headers
        async with http_client(database, claude, **overrides) as client:
            body = {"message": message, "user_id": user_id, "conversation_id": conversation_id}
            return await client.post("/chat", json=body, headers=headers)

    return send


def pytest_unconfigure():
    # pgserver logs from an atexit hook, after pytest has closed the captured streams.
    logging.raiseExceptions = False
