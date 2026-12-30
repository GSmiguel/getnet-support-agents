"""Retrieval evaluation: no LLM, no API key, no cost. python -m evals.retrieval"""

import argparse
import asyncio
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

from app.config import get_settings
from app.db.pool import create_pool
from app.rag.embeddings import Embedder
from app.rag.retriever import Retriever

# dataset: the known cases, seen while the prompts were written. holdout: questions that were never
# used to change anything. A holdout case that leads to a change moves to dataset.
SPLITS = ("dataset", "holdout")


def load_cases(split: str) -> list[dict]:
    lines = (Path(__file__).parent / f"{split}.jsonl").read_text().splitlines()
    return [json.loads(line) | {"split": split} for line in lines if line]


def rank(urls: list[str], expected: list[str]) -> int | None:
    """Position of the first page that answers the question. Expected pages are exact paths."""
    return next((i for i, u in enumerate(urls, 1) if urlsplit(u).path in expected), None)


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--min-hit5", type=float, default=0, help="exit 1 below this hit@5")
    parser.add_argument("--split", choices=SPLITS, default="dataset")
    args = parser.parse_args()
    settings = get_settings()
    embedder = Embedder(settings.embedding_model, settings.embedding_cache_dir)
    cases = [c for c in load_cases(args.split) if c.get("urls")]
    async with create_pool(settings.database_url) as pool:
        retriever = Retriever(pool, embedder)
        for label, field in (("router query (pt)", "query_pt"), ("raw message", "message")):
            hit1 = hit5 = reciprocal = 0.0
            misses = []
            for case in cases:
                urls = [p.url for p in await retriever.search(case[field], 5)]
                position = rank(urls, case["urls"])
                hit1 += position == 1
                hit5 += position is not None
                reciprocal += 1 / position if position else 0
                if not position:
                    misses.append(f"{case['id']}: got {[u.rsplit('/', 1)[-1] for u in urls]}")
            n = len(cases)
            print(
                f"{label}: n={n} hit@1={hit1 / n:.0%} hit@5={hit5 / n:.0%} mrr={reciprocal / n:.2f}"
            )
            if field == "query_pt" and hit5 / n < args.min_hit5:
                sys.exit(f"hit@5 {hit5 / n:.0%} is below the minimum {args.min_hit5:.0%}")
            for miss in misses:
                print("  miss", miss)


if __name__ == "__main__":
    asyncio.run(main())
