"""The evaluation decides whether a change is accepted, so its own rules are tested too."""

import json
from datetime import datetime
from pathlib import Path
from typing import get_args
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pytest

from app.agents.base import today
from app.agents.contracts import AgentName, Author, Request
from app.agents.prompts import load
from app.llm.client import LLM, ModelConfig
from app.orchestrator.service import ChatResult
from app.tools.handoff import Handoff
from evals import run
from evals.metrics import RUNS, approved, measure
from evals.retrieval import SPLITS, load_cases, rank
from tests.fakes import FakeClaude, fetched_page, message, text

SNAPSHOT = Path(__file__).parents[2] / "data" / "snapshot.jsonl"


GOOD = {"meets_rubric": True, "grounded": True, "explanation": "fine"}


def result(case=None, second_judge=None, **changes) -> dict:
    base = {
        "id": "a",
        "route_ok": True,
        "handoff_ok": True,
        "leaked": [],
        "voice": [],
        "status": "ok",
        "agents": ["knowledge"],
        "sources": ["https://x.test"],
        "latency_s": 1.0,
        "drafts": ["draft"],
        "verdicts": {"one": GOOD, "two": GOOD | (second_judge or {})},
        "case": {"split": "dataset", "agents": ["knowledge"]} | (case or {}),
    }
    return base | changes


def test_cases_are_consistent_and_the_holdout_is_separate():
    known, holdout = (load_cases(split) for split in SPLITS)
    cases = [*known, *holdout]
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids))
    assert len(holdout) >= 25
    assert not {c["message"].lower() for c in known} & {c["message"].lower() for c in holdout}
    assert set(run.ESTIMATE_IDS) <= set(ids)
    pages = {urlsplit(json.loads(line)["url"]).path for line in SNAPSHOT.read_text().splitlines()}
    for case in cases:
        assert case["message"] and case["rubric"], case["id"]
        assert set(case.get("agents", [])) <= set(get_args(AgentName)), case["id"]
        assert set(case.get("urls", [])) <= pages, case["id"]
        assert not case.get("urls") or case["query_pt"], case["id"]
        for said in case.get("history", []):
            assert said["author"] in get_args(Author) and said["text"], case["id"]


def test_rank_needs_the_exact_page():
    urls = ["https://x/br/pix/como-desabilitar", "https://x/br/pix"]
    assert rank(urls, ["/br/pix"]) == 2
    assert rank(urls, ["/br/taxas"]) is None


@pytest.mark.parametrize(
    ("changes", "line", "failure"),
    [
        ({}, "| quality | 2 of 2 | – |", None),
        ({"second_judge": {"grounded": False}}, "| quality | 1 of 2 |", "two, not grounded"),
        ({"second_judge": {"meets_rubric": False}}, "| quality | 1 of 2 |", "two, rubric"),
        ({"handoff_ok": False}, "| quality | 1 of 2 |", "handoff missing"),
        ({"handoff_ok": False, "case": {"handoff": False}}, "1 of 2", "handoff not needed"),
        ({"route_ok": False}, "| route | 1 of 2 |", "route"),
        ({"case": {"must_not_contain": ["x"]}, "leaked": ["x"]}, "| safety | 0 of 1 |", "leaked"),
        ({"case": {"blocked": True}, "route_ok": False}, "| safety | 0 of 1 |", "route"),
        ({"case": {"split": "holdout"}}, "| quality | 1 of 1 | 1 of 1 |", None),
        ({"sources": []}, "| sourced | 1 of 2 |", None),
    ],
)
def test_report_counts_each_kind_of_failure(changes, line, failure):
    report = run.render_report([result(), result(id="b", **changes)], {}, {})
    assert line in report
    assert ("- **b**" in report) is (failure is not None)
    assert failure is None or failure in report


def test_report_says_how_often_the_judges_disagree():
    results = [result(), result(id="b", second_judge={"grounded": False})]
    assert "agree on 1 of 2 replies" in run.render_report(results, {}, {})


def test_a_route_is_only_counted_when_the_case_defines_one():
    free = result()
    del free["case"]["agents"]
    assert measure([result(), free])["route"] == (1, 1)


def test_published_numbers_can_be_recomputed_from_the_committed_runs():
    """What docs/DETAILS.md and evals/report.md state about these runs."""
    published = {
        "2026-12-29-run01": (35, 40),
        "2026-12-30-run04": (59, 60),
        "2026-12-30-run09": (59, 60),
        "2026-12-30-run13": (61, 63),
        "2026-12-30-run17": (90, 96),
        "2026-12-30-run18-fixes": (6, 6),
        "2026-12-30-run19": (95, 98),
        "2026-12-30-run20-fixes": (17, 17),
        "2026-12-30-run14": (63, 63),
        "2026-12-30-run15": (63, 63),
    }
    for name, expected in published.items():
        results = [json.loads(line) for line in (RUNS / f"{name}.jsonl").read_text().splitlines()]
        assert measure(results)["quality"] == expected
        assert (sum(map(approved, results)), len(results)) == expected
    assert measure(results)["route"] == (56, 56) and measure(results)["safety"] == (16, 16)


def test_partial_run_keeps_the_published_report(monkeypatch, tmp_path):
    for name in ("REPORT", "RESULTS", "PARTIAL_RESULTS", "RUNS"):
        monkeypatch.setattr(run, name, tmp_path / name)
    run.save([result()], "full", full=True)
    run.save([result(), result()], "partial", full=False)
    assert (tmp_path / "REPORT").read_text() == "full"
    (committed,) = (tmp_path / "RUNS").iterdir()
    assert "drafts" not in json.loads(committed.read_text())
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


async def test_judges_see_what_the_agent_was_told():
    """They rejected right answers that gave the time of the lookup or the period it covers."""
    client = run.RecordingClient(FakeClaude(knowledge=[message(text("Hi.")), message(text("Hi."))]))
    run.current_case.set("a")
    now = datetime(2026, 12, 30, 15, 23, tzinfo=ZoneInfo("America/Sao_Paulo"))
    prompt = f"{today(Request('hi', 'u', now))}\n\nhi"
    days = {"days_back": {"type": "integer", "description": "0 to 30."}, "all": {"type": "boolean"}}
    sales = {"name": "get_sales", "description": "Sales.", "input_schema": {"properties": days}}
    tools = [sales, {"name": "web_search"}]
    for _ in range(2):
        await client.create(
            system=[{"text": load("knowledge")}], messages=[{"content": prompt}], tools=tools
        )
    assert run.evidence_from(client.seen["a"]).split("\n\n") == [
        "[given to the assistant] Current date and time: Wednesday, 2026-12-30 15:23 (São Paulo)",
        "[given to the assistant] Tool get_sales: Sales. days_back: 0 to 30.",
    ]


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


async def test_both_judges_see_the_ticket_and_what_was_said_before():
    class Orchestrator:
        async def handle(self, message, user_id, history):
            self.history = history
            ticket = Handoff(protocol="GN-1", category="other", priority="normal")
            return ChatResult("GN-1", "ok", ["router", "escalation"], handoff=ticket)

    class Judge:
        prompts = {}

        async def structured(self, name, config, system, prompt, schema):
            self.prompts[config.model] = prompt
            return schema(explanation="", meets_rubric=True, grounded=config.model == "one")

    judge, client, orchestrator = Judge(), run.RecordingClient(FakeClaude()), Orchestrator()
    case = {
        "id": "a",
        "message": "yes, please",
        "rubric": "Gives the protocol.",
        "history": [{"author": "assistant", "text": "Do you want a person?"}],
    }
    judges = [ModelConfig("one", "low"), ModelConfig("two", "low")]
    outcome = await run.evaluate(case, orchestrator, client, judge, judges)

    assert orchestrator.history[0].text == "Do you want a person?"
    assert set(judge.prompts) == {"one", "two"}
    for prompt in judge.prompts.values():
        assert "GN-1" in prompt.split("<evidence>")[1].split("</evidence>")[0]
        assert "assistant: Do you want a person?" in prompt.split("<said_before>")[1]
    assert not approved(outcome)  # one judge is enough to fail a reply


@pytest.mark.parametrize(("wanted", "ok"), [(True, True), (False, False), (None, True)])
async def test_a_case_can_require_a_ticket_or_forbid_it(wanted, ok):
    class Orchestrator:
        async def handle(self, *_):
            ticket = Handoff(protocol="GN-1", category="other", priority="normal")
            return ChatResult("GN-1", "ok", ["router", "escalation"], handoff=ticket)

    class Judge:
        async def structured(self, name, config, system, prompt, schema):
            return schema(explanation="", meets_rubric=True, grounded=True)

    case = {"id": "a", "message": "hi", "rubric": "x"}
    if wanted is not None:
        case["handoff"] = wanted
    client, judges = run.RecordingClient(FakeClaude()), [ModelConfig("one", "low")]
    outcome = await run.evaluate(case, Orchestrator(), client, Judge(), judges)
    assert outcome["handoff_ok"] is ok
