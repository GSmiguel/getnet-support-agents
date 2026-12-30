import json

import psycopg
import pytest

from app.db.pool import create_pool, migrate
from app.rag.index import build_index
from app.rag.retriever import Retriever
from tests.fakes import FakeEmbedder


@pytest.fixture
async def retriever(database):
    async with create_pool(database) as pool:
        yield Retriever(pool, FakeEmbedder())


async def test_product_page_outranks_blog(retriever):
    results = await retriever.search("quantas parcelas no crediário")
    assert [r.url.split("/br/")[1] for r in results[:2]] == ["crediario", "blog/crediario"]


async def test_exact_error_code_wins_over_similar_pages(retriever):
    results = await retriever.search("maquininha mostra adq 491 erro de conexão")
    assert results[0].url.endswith("erro-adq-4-91")


async def test_unrelated_query_returns_nothing(retriever):
    assert await retriever.search("xyzzy plugh") == []


async def test_query_syntax_characters_are_safe(retriever):
    await retriever.search("crediário' & | ! :* () --")


async def test_index_is_rebuilt_only_when_something_changed(database_url, database, tmp_path):
    name = "index_state_test"
    with psycopg.connect(database_url, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {name}")
        conn.execute(f"CREATE DATABASE {name}")
    info = psycopg.conninfo.make_conninfo(database_url, dbname=name)
    page = {
        "url": "https://x/br/a",
        "title": "A",
        "locale": "br",
        "doc_type": "help",
        "fetched_at": "2026-01-01",
        "sections": [{"heading": "", "text": "Um texto qualquer."}],
    }
    snapshot = tmp_path / "s.jsonl"
    snapshot.write_text(json.dumps(page))

    assert (await migrate(info))[0] == "001_init.sql"
    assert await migrate(info) == []
    assert await build_index(info, snapshot, FakeEmbedder()) == 1
    assert await build_index(info, snapshot, FakeEmbedder()) is None
    page["sections"][0]["text"] = "Outro texto."
    snapshot.write_text(json.dumps(page))
    assert await build_index(info, snapshot, FakeEmbedder()) == 1


async def test_brazilian_page_outranks_the_global_site(retriever):
    # The /en page matches the words better; the /br page is the one that applies.
    results = await retriever.search("chargeback dispute")
    assert [r.url.split("getnet.net")[1] for r in results[:2]] == [
        "/br/get-ajuda/chargeback",
        "/en/chargeback",
    ]


async def test_one_page_cannot_fill_the_results(retriever):
    results = await retriever.search("split marketplace")
    assert sum(r.url.endswith("/br/split") for r in results) == 2
