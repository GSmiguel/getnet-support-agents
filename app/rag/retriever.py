from dataclasses import dataclass
from datetime import date

from psycopg_pool import AsyncConnectionPool

from app.rag.chunking import extract_error_codes
from app.rag.embeddings import Embedder

CANDIDATES = 40
RRF_K = 60
MAX_PER_DOCUMENT = 2
MIN_SIMILARITY = 0.35
# Prefer pages that answer customers in Brazil over blog posts and the global site.
TYPE_WEIGHT = {"help": 1.0, "product": 1.0, "institutional": 0.8, "blog": 0.75, "legal": 0.7}
LOCALE_WEIGHT = {"br": 1.0, "en": 0.6}

VECTOR_SQL = """
SELECT chunk_id AS id, 1 - min(embedding <=> %(vector)s) AS similarity
FROM chunk_windows GROUP BY chunk_id ORDER BY similarity DESC LIMIT %(limit)s
"""
# OR semantics: ts_rank_cd already rewards chunks that match more terms.
TEXT_SQL = """
WITH q AS (
    SELECT (replace(plainto_tsquery('portuguese', %(query)s)::text, '&', '|'))::tsquery AS pt,
           (replace(plainto_tsquery('english', %(query)s)::text, '&', '|'))::tsquery AS en
)
SELECT c.id FROM q, chunks c JOIN documents d ON d.id = c.document_id
WHERE (d.locale = 'br' AND c.tsv @@ q.pt) OR (d.locale = 'en' AND c.tsv @@ q.en)
ORDER BY ts_rank_cd(c.tsv, CASE d.locale WHEN 'br' THEN q.pt ELSE q.en END, 1) DESC
LIMIT %(limit)s
"""
FETCH_SQL = """
SELECT c.id, c.heading, c.content, c.error_codes, d.url, d.title, d.locale, d.doc_type, d.fetched_at
FROM chunks c JOIN documents d ON d.id = c.document_id WHERE c.id = ANY(%(ids)s)
"""


@dataclass
class Passage:
    url: str
    title: str
    heading: str
    content: str
    fetched_at: date
    score: float


class Retriever:
    """Hybrid search: vector + Portuguese full text, fused with Reciprocal Rank Fusion."""

    def __init__(self, pool: AsyncConnectionPool, embedder: Embedder):
        self._pool = pool
        self._embedder = embedder

    async def search(self, query: str, top_k: int = 6) -> list[Passage]:
        vector = await self._embedder.embed_query(query)
        codes = extract_error_codes(query)
        async with self._pool.connection() as conn:
            params = {"vector": vector, "query": query, "limit": CANDIDATES}
            by_vector = await (await conn.execute(VECTOR_SQL, params)).fetchall()
            by_text = await (await conn.execute(TEXT_SQL, params)).fetchall()
            by_code = []
            if codes:
                sql = "SELECT id FROM chunks WHERE error_codes && %s"
                by_code = await (await conn.execute(sql, (codes,))).fetchall()

            scores: dict[int, float] = {}
            relevant = [r for r in by_vector if r["similarity"] >= MIN_SIMILARITY]
            for ranking in (relevant, by_text):
                for rank, row in enumerate(ranking):
                    scores[row["id"]] = scores.get(row["id"], 0) + 1 / (RRF_K + rank + 1)
            for row in by_code:  # an exact error code beats any similarity
                scores[row["id"]] = scores.get(row["id"], 0) + 1
            if not scores:
                return []
            rows = await (await conn.execute(FETCH_SQL, {"ids": list(scores)})).fetchall()

        for row in rows:
            row["score"] = (
                scores[row["id"]] * TYPE_WEIGHT[row["doc_type"]] * LOCALE_WEIGHT[row["locale"]]
            )
        passages, per_document = [], {}
        for row in sorted(rows, key=lambda r: r["score"], reverse=True):
            if per_document.get(row["url"], 0) >= MAX_PER_DOCUMENT:
                continue
            per_document[row["url"]] = per_document.get(row["url"], 0) + 1
            fields = ("url", "title", "heading", "content", "fetched_at", "score")
            passages.append(Passage(**{f: row[f] for f in fields}))
            if len(passages) == top_k:
                break
        return passages
