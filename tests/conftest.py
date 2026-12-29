import asyncio
import json
import logging
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import psycopg
import pytest

from app.api.main import create_app
from app.config import Settings
from app.db.pool import migrate, seed
from app.rag.index import build_index
from tests.fakes import FakeEmbedder

NOW = datetime(2026, 12, 29, 10, 0, tzinfo=ZoneInfo("America/Sao_Paulo"))  # a Tuesday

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
            "locale": "br",
            "doc_type": doc_type,
            "fetched_at": "2026-12-29",
            "sections": [{"heading": title, "text": body}],
        }
        for url, title, doc_type, body in PAGES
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
    return run


@pytest.fixture
def chat(database, sql):
    """Send a message through the real HTTP app with a scripted Claude."""

    async def send(claude, message="hello", user_id="cliente1988", **overrides):
        settings = Settings(_env_file=None, database_url=database, **overrides)
        app = create_app(settings, claude, FakeEmbedder(), clock=lambda: NOW)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                return await client.post("/chat", json={"message": message, "user_id": user_id})

    return send


def pytest_unconfigure():
    # pgserver logs from an atexit hook, after pytest has closed the captured streams.
    logging.raiseExceptions = False
