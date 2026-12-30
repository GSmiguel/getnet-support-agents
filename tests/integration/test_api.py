import psycopg
import pytest

from app.db.pool import migrate
from tests.conftest import http_client


@pytest.fixture
async def empty_database(database_url):
    """Migrated, but with no search index."""
    name = "empty_test"
    with psycopg.connect(database_url, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {name}")
        conn.execute(f"CREATE DATABASE {name}")
    url = psycopg.conninfo.make_conninfo(database_url, dbname=name)
    await migrate(url)
    return url


async def test_ready_when_the_index_exists(database):
    async with http_client(database) as client:
        response = await client.get("/ready")
    assert response.status_code == 200
    assert response.json()["indexed_chunks"] > 0


async def test_not_ready_without_an_index_but_still_healthy(empty_database):
    async with http_client(empty_database) as client:
        ready, health = await client.get("/ready"), await client.get("/health")
    assert (ready.status_code, ready.json()["ready"]) == (503, False)
    assert health.status_code == 200
