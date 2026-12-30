import hashlib
import json
from pathlib import Path

from pgvector.psycopg import register_vector_async
from psycopg import AsyncConnection

from app.rag import chunking, fees, parser
from app.rag.chunking import chunk_sections, windows
from app.rag.embeddings import Embedder
from app.rag.parser import Section

FTS_CONFIG = {"br": "portuguese", "en": "english"}


def fingerprint(snapshot: Path, model: str) -> str:
    digest = hashlib.sha256(snapshot.read_bytes())
    digest.update(model.encode())
    for module in (chunking, fees, parser):
        digest.update(Path(module.__file__).read_bytes())
    return digest.hexdigest()


async def build_index(
    database_url: str, snapshot: Path, embedder: Embedder, force: bool = False
) -> int | None:
    """Rebuild the index in one transaction. Returns None if it is already up to date."""
    current = fingerprint(snapshot, embedder.name)
    async with await AsyncConnection.connect(database_url) as conn:
        await register_vector_async(conn)
        cursor = await conn.execute("SELECT fingerprint FROM index_state")
        row = await cursor.fetchone()
        if row and row[0] == current and not force:
            return None

        records = [json.loads(line) for line in snapshot.read_text().splitlines() if line]
        rows, seen = [], set()
        for record in records:
            sections = [Section(**s) for s in record["sections"]]
            chunks = []
            for chunk in chunk_sections(record["title"], sections):
                if chunk.content not in seen:  # the site repeats product cards on many pages
                    seen.add(chunk.content)
                    chunks.append(chunk)
            rows.append((record, chunks))

        texts = [w for r, chunks in rows for c in chunks for w in windows(r["title"], c)]
        vectors = iter(embedder.embed(texts))

        await conn.execute("DELETE FROM documents")
        count = 0
        for record, chunks in rows:
            cursor = await conn.execute(
                "INSERT INTO documents (url, title, locale, doc_type, fetched_at) "
                "VALUES (%(url)s, %(title)s, %(locale)s, %(doc_type)s, %(fetched_at)s) "
                "RETURNING id",
                record,
            )
            (document_id,) = await cursor.fetchone()
            for ordinal, chunk in enumerate(chunks):
                config = FTS_CONFIG[record["locale"]]
                cursor = await conn.execute(
                    "INSERT INTO chunks (document_id, ordinal, heading, content, error_codes, tsv)"
                    " VALUES (%s, %s, %s, %s, %s,"
                    " setweight(to_tsvector(%s::regconfig, %s), 'A') ||"
                    " to_tsvector(%s::regconfig, %s)) RETURNING id",
                    (
                        document_id,
                        ordinal,
                        chunk.heading,
                        chunk.content,
                        chunk.error_codes,
                        config,
                        f"{record['title']} {chunk.heading}",
                        config,
                        chunk.content,
                    ),
                )
                (chunk_id,) = await cursor.fetchone()
                async with conn.cursor() as cur:
                    await cur.executemany(
                        "INSERT INTO chunk_windows VALUES (%s, %s)",
                        [(chunk_id, next(vectors)) for _ in windows(record["title"], chunk)],
                    )
                count += 1
        await conn.execute("DELETE FROM index_state")
        await conn.execute("INSERT INTO index_state (fingerprint) VALUES (%s)", (current,))
    return count
