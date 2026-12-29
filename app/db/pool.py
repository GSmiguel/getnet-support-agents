from pathlib import Path

from pgvector.psycopg import register_vector_async
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

HERE = Path(__file__).parent


async def _configure(conn: AsyncConnection) -> None:
    await register_vector_async(conn)
    await conn.commit()


def create_pool(database_url: str) -> AsyncConnectionPool:
    """Pool with pgvector types registered. Requires migrations to have run."""
    return AsyncConnectionPool(
        database_url,
        min_size=1,
        max_size=10,
        timeout=5,
        open=False,
        configure=_configure,
        kwargs={"row_factory": dict_row},
    )


async def migrate(database_url: str) -> list[str]:
    applied = []
    async with await AsyncConnection.connect(database_url) as conn:
        await conn.execute("SELECT pg_advisory_xact_lock(72001)")
        await conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY)")
        cursor = await conn.execute("SELECT name FROM schema_migrations")
        done = {row[0] for row in await cursor.fetchall()}
        for path in sorted((HERE / "migrations").glob("*.sql")):
            if path.name not in done:
                await conn.execute(path.read_text())
                await conn.execute("INSERT INTO schema_migrations VALUES (%s)", (path.name,))
                applied.append(path.name)
    return applied


async def seed(database_url: str) -> None:
    async with await AsyncConnection.connect(database_url) as conn:
        await conn.execute((HERE / "seed.sql").read_text())
