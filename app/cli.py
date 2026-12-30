"""Operational commands: python -m app.cli {setup,crawl,index,search,token}."""

import argparse
import asyncio
import logging
from datetime import timedelta
from pathlib import Path
from typing import get_args

from app.api.auth import Role, Tokens
from app.config import get_settings
from app.db.pool import create_pool, migrate, seed
from app.rag.crawler import crawl
from app.rag.embeddings import Embedder
from app.rag.index import build_index
from app.rag.retriever import Retriever


async def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("setup", help="migrate, load demo customers and index the snapshot")
    commands.add_parser("crawl", help="refresh the snapshot from getnet.net")
    commands.add_parser("index", help="force a rebuild of the search index")
    search = commands.add_parser("search", help="inspect retrieval results")
    search.add_argument("query")
    token = commands.add_parser("token", help="issue a token for the demo, as a login would")
    token.add_argument("subject", help="customer user_id, or the operator's name")
    token.add_argument("--role", choices=get_args(Role), default="customer")
    args = parser.parse_args()

    settings = get_settings()
    if args.command == "token":
        ttl = timedelta(minutes=settings.token_ttl_minutes)
        print(Tokens(settings.auth_secret).issue(args.subject, args.role, ttl))
        return

    snapshot = Path(settings.snapshot_path)
    if args.command == "crawl":
        print(f"{await crawl(snapshot)} pages saved to {snapshot}")
        return

    embedder = Embedder(settings.embedding_model, settings.embedding_cache_dir)
    if args.command == "search":
        async with create_pool(settings.database_url) as pool:
            for p in await Retriever(pool, embedder).search(args.query, settings.retrieval_top_k):
                print(f"{p.score:.4f} {p.url}\n       {p.heading}\n       {p.content[:160]!r}")
        return

    if args.command == "setup":
        print("migrations applied:", await migrate(settings.database_url) or "none")
        await seed(settings.database_url)
    count = await build_index(
        settings.database_url, snapshot, embedder, force=args.command == "index"
    )
    print("index already up to date" if count is None else f"{count} chunks indexed")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(main())
