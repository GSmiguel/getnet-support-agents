import json

import httpx
import pytest

from app.rag import crawler

PAGE = "<html><title>T</title><body><h1>H</h1><p>Um texto qualquer.</p></body></html>"


@pytest.fixture
def site(monkeypatch):
    """Serves a fake getnet.net and records which pages were requested."""
    client = httpx.AsyncClient
    requested: list[str] = []

    def serve(pages: list[str], broken: int = 0, robots: str = "User-agent: *\nDisallow: /br/x"):
        def reply(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path == "/robots.txt":
                return httpx.Response(200, text=robots)
            if path.endswith("sitemap.xml"):
                listed = pages if path.startswith("/br/") else []
                urls = "".join(f"<url><loc>{crawler.BASE}{p}</loc></url>" for p in listed)
                return httpx.Response(200, text=f"<urlset>{urls}</urlset>")
            requested.append(path)
            return httpx.Response(500 if path in pages[:broken] else 200, text=PAGE)

        transport = httpx.MockTransport(reply)
        monkeypatch.setattr(
            crawler.httpx, "AsyncClient", lambda **kw: client(transport=transport, **kw)
        )
        monkeypatch.setattr(crawler, "DELAY_S", 0)
        return requested

    return serve


async def test_only_allowed_pages_are_saved(site, tmp_path):
    allowed = [f"/br/get-ajuda/{i}" for i in range(9)]
    requested = site([*allowed, "/br/x", "/br/bancos/a", "/br/obrigado"])
    output = tmp_path / "data" / "snapshot.jsonl"
    assert await crawler.crawl(output) == 9
    assert sorted(requested) == allowed
    record = json.loads(output.read_text().splitlines()[0])
    assert (record["locale"], record["doc_type"]) == ("br", "help")
    assert record["sections"] == [{"heading": "H", "text": "Um texto qualquer."}]


async def test_incomplete_crawl_keeps_the_previous_snapshot(site, tmp_path):
    site([f"/br/{i}" for i in range(10)], broken=3)
    output = tmp_path / "snapshot.jsonl"
    output.write_text("previous")
    with pytest.raises(RuntimeError, match="7/10"):
        await crawler.crawl(output)
    assert output.read_text() == "previous"


@pytest.mark.parametrize(
    ("path", "kind"),
    [
        ("/br/get-ajuda/pix", "help"),
        ("/br/recursos/institucional/blog/pix", "blog"),
        ("/br/legal/termos", "legal"),
        ("/br/taxas", "product"),
        ("/en/our-solutions/x", "product"),
        ("/br/sobre", "institutional"),
    ],
)
def test_page_types(path, kind):
    assert crawler.classify(crawler.BASE + path) == kind
