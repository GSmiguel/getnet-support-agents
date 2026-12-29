"""Downloads the Getnet pages listed in the site's own sitemaps into a snapshot file."""

import asyncio
import json
import logging
import re
from dataclasses import asdict
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from app.rag.parser import parse_page

BASE = "https://www.getnet.net"
LOCALES = ("br", "en")
USER_AGENT = "getnet-support-agents-demo/0.1"
DELAY_S = 0.4
# Bank co-branded landing pages repeat product pages with partner-only prices.
EXCLUDED = re.compile(r"/br/(bancos|landings?|error|obrigado)(/|$)")

logger = logging.getLogger(__name__)


def classify(url: str) -> str:
    path = urlsplit(url).path
    if "/get-ajuda" in path:
        return "help"
    if "/blog" in path:
        return "blog"
    if "/legal" in path:
        return "legal"
    if re.search(r"/(nossas-solucoes|our-solutions|taxas|produtos|maquin)", path):
        return "product"
    return "institutional"


async def crawl(output: Path) -> int:
    async with httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT}, timeout=25, follow_redirects=True
    ) as client:
        robots = RobotFileParser()
        robots.parse((await client.get(f"{BASE}/robots.txt")).raise_for_status().text.splitlines())

        urls: list[str] = []
        for locale in LOCALES:
            xml = (await client.get(f"{BASE}/{locale}/sitemap.xml")).raise_for_status().text
            urls += re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml)
        urls = sorted({u for u in urls if u.startswith(BASE) and not EXCLUDED.search(u)})

        semaphore = asyncio.Semaphore(3)

        async def fetch(url: str) -> dict | None:
            if not robots.can_fetch(USER_AGENT, url):
                return None
            async with semaphore:
                await asyncio.sleep(DELAY_S)
                try:
                    response = (await client.get(url)).raise_for_status()
                except httpx.HTTPError as error:
                    logger.warning("skipped %s: %s", url, error)
                    return None
            page = parse_page(response.text)
            if not page.sections:
                return None
            return {
                "url": url,
                "title": page.title,
                "locale": urlsplit(url).path.split("/")[1],
                "doc_type": classify(url),
                "fetched_at": date.today().isoformat(),
                "sections": [asdict(s) for s in page.sections],
            }

        records = [r for r in await asyncio.gather(*map(fetch, urls)) if r]

    if len(records) < len(urls) * 0.8:
        raise RuntimeError(f"only {len(records)}/{len(urls)} pages fetched; snapshot kept as is")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records))
    return len(records)
