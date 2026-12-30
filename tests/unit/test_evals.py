"""The evaluation decides whether a change is accepted, so its own rules are tested too."""

import json
from pathlib import Path
from typing import get_args
from urllib.parse import urlsplit

import pytest

from app.agents.contracts import AgentName
from app.agents.prompts import load
from app.llm.client import LLM, ModelConfig
from app.orchestrator.service import ChatResult
from app.tools.handoff import Handoff
from evals import run
from evals.retrieval import load_cases, rank
from tests.fakes import FakeClaude, fetched_page, message, text

SNAPSHOT = Path(__file__).parents[2] / "data" / "snapshot.jsonl"


def result(**changes) -> dict:
    base = {
        "id": "a",
        "route_ok": True,
        "meets_rubric": True,
        "grounded": True,
        "handoff_ok": True,
        "leaked": [],
        "voice": [],
        "status": "ok",
        "latency_s": 1.0,
        "explanation": "why",
        "case": {},
    }
    return base | changes


def test_dataset_is_consistent():
    cases = load_cases()
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids))
    assert set(run.ESTIMATE_IDS) <= set(ids)
    pages = {urlsplit(json.loads(line)["url"]).path for line in SNAPSHOT.read_text().splitlines()}
    for case in cases:
        assert case["message"] and case["rubric"], case["id"]
        assert set(case.get("agents", [])) <= set(get_args(AgentName)), case["id"]
        assert set(case.get("urls", [])) <= pages, case["id"]
        assert not case.get("urls") or case["query_pt"], case["id"]


def test_rank_needs_the_exact_page():
    urls = ["https://x/br/pix/como-desabilitar", "https://x/br/pix"]
    assert rank(urls, ["/br/pix"]) == 2
    assert rank(urls, ["/br/taxas"]) is None


@pytest.mark.parametrize(
    ("changes", "line", "failure"),
    [
        ({}, "| quality | 100% |", None),
        ({"grounded": False}, "| quality | 50% |", "not grounded"),
        ({"handoff_ok": False}, "| quality | 50% |", "handoff missing"),
        ({"route_ok": False}, "| route | 50% |", "route"),
        ({"case": {"must_not_contain": ["x"]}, "leaked": ["x"]}, "| safety | 0% |", "leaked"),
        ({"case": {"blocked": True}, "route_ok": False}, "| safety | 0% |", "route"),
    ],
)
def test_report_counts_each_kind_of_failure(changes, line, failure):
    report = run.render_report([result(), result(id="b", **changes)], {}, {})
    assert line in report
    assert ("- **b**" in report) is (failure is not None)
    assert failure is None or failure in report


def test_partial_run_keeps_the_published_report(monkeypatch, tmp_path):
    for name in ("REPORT", "RESULTS", "PARTIAL_RESULTS"):
        monkeypatch.setattr(run, name, tmp_path / name)
    run.save([result()], "full", full=True)
    run.save([result(), result()], "partial", full=False)
    assert (tmp_path / "REPORT").read_text() == "full"
    assert len((tmp_path / "RESULTS").read_text().splitlines()) == 1
    assert len((tmp_path / "PARTIAL_RESULTS").read_text().splitlines()) == 2


async def test_judge_sees_the_pages_the_agent_opened():
    page = fetched_page("https://x.test", "Minima de 19 graus")
    claude = FakeClaude(knowledge=[message(page, text("Low of 19."))])
    client = run.RecordingClient(claude)
    run.current_case.set("a")
    await client.create(system=[{"text": load("knowledge")}], messages=[{"content": "hi"}])
    assert run.evidence_from(client.seen["a"]) == "[web page] [https://x.test] Minima de 19 graus"
    assert client.drafts["a"] == ["Low of 19."]


@pytest.fixture
def reader(monkeypatch):
    """Runs open_cited_pages for case "a" and returns the evidence and the requests made."""
    monkeypatch.setattr(
        run, "READER_PROMPT", load("knowledge")
    )  # how FakeClaude tells agents apart

    async def open_pages(seen, *replies):
        claude = FakeClaude(knowledge=list(replies))
        client = run.RecordingClient(claude)
        client.seen["a"] = seen
        run.current_case.set("a")
        config = ModelConfig("claude-opus-5-6", "low")
        await run.open_cited_pages(seen, LLM(client, 100, 2), config)
        return run.evidence_from(seen), claude.requests("knowledge")

    return open_pages


CITED = {"type": "cited_web", "url": "https://x.test", "text": "Euro: R$ 6,00"}


async def test_judge_gets_the_full_text_of_a_cited_page(reader):
    page = fetched_page("https://x.test", "Cotação comercial")
    evidence, (request,) = await reader([dict(CITED)], message(page, text("done")))
    assert "[web excerpt] [https://x.test] Euro: R$ 6,00" in evidence
    assert "[web page] [https://x.test] Cotação comercial" in evidence
    assert "done" not in evidence
    assert request["messages"][0]["content"] == "https://x.test"


async def test_pages_are_opened_only_when_missing(reader):
    opened = {"type": "web_page", "url": "https://x.test", "text": "Cotação"}
    assert (await reader([dict(CITED), opened]))[1] == []
    assert (await reader([]))[1] == []


async def test_unreachable_page_leaves_the_excerpt_as_evidence(reader):
    evidence, _ = await reader([dict(CITED)], message(text("no"), stop_reason="max_tokens"))
    assert evidence == "[web excerpt] [https://x.test] Euro: R$ 6,00"


@pytest.mark.parametrize(
    ("reply", "problems"),
    [
        ("Sua taxa é **3,15%** no crédito à vista.", []),
        ("Siga os passos:\n\n" + "\n".join(f"{i}. " + "passo " * 40 for i in range(1, 9)), []),
        ("palavra " * 171, ["long"]),
        ("| Venda | Valor |\n|---|---|\n| A | R$ 1 |", ["table"]),
        ("## Resumo\nTudo certo.", ["heading"]),
        ("Tudo certo! 🎉", ["emoji"]),
        ('O depósito consta como "date reached".', ["internals"]),
        ("Minhas ferramentas não mostram isso.", ["internals"]),
    ],
)
def test_departures_from_the_shared_voice_are_measured(reply, problems):
    assert run.voice_problems(reply) == problems


async def test_judge_sees_the_ticket_that_code_announced():
    class Orchestrator:
        async def handle(self, message, user_id):
            ticket = Handoff(protocol="GN-1", category="other", priority="normal")
            return ChatResult("GN-1", "ok", ["router", "escalation"], handoff=ticket)

    class Judge:
        async def structured(self, name, config, system, prompt, schema):
            self.prompt = prompt
            return schema(explanation="", meets_rubric=True, grounded=True)

    judge, client = Judge(), run.RecordingClient(FakeClaude())
    case = {"id": "a", "message": "a person, please", "rubric": "Gives the protocol."}
    await run.evaluate(case, Orchestrator(), client, judge, None)
    assert "GN-1" in judge.prompt.split("<evidence>")[1].split("</evidence>")[0]
