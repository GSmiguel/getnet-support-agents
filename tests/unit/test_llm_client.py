import anthropic
import httpx
import pytest
from pydantic import BaseModel

from app.agents.contracts import RoutePlan
from app.agents.prompts import load
from app.errors import LLMError
from app.llm.client import LLM, ModelConfig, Tool
from tests.fakes import FakeClaude, message, text, tool_use

OPUS = ModelConfig("claude-opus-5-6", "low")


class NoArgs(BaseModel):
    pass


def run(claude, tools=(), config=OPUS):
    return LLM(claude, 100, 3).run_agent("knowledge", config, load("knowledge"), "hi", tools)


@pytest.mark.parametrize("status", [400, 429, 500, 529])
async def test_http_errors_become_llm_errors(status):
    response = httpx.Response(status, request=httpx.Request("POST", "http://x"))
    error = anthropic.APIStatusError("failed", response=response, body=None)
    with pytest.raises(LLMError, match=str(status)):
        await run(FakeClaude(knowledge=[error]))


async def test_truncated_answer_is_not_accepted():
    with pytest.raises(LLMError, match="max_tokens"):
        await run(FakeClaude(knowledge=[message(text("Half an ans"), stop_reason="max_tokens")]))


async def test_empty_answer_is_not_accepted():
    with pytest.raises(LLMError, match="empty"):
        await run(FakeClaude(knowledge=[message(text(" "))]))


async def test_failing_tool_is_reported_to_the_model_as_an_error():
    async def broken(_):
        raise ConnectionError("db down at 10.0.0.1")

    claude = FakeClaude(knowledge=[tool_use("lookup"), message(text("I could not check."))])
    await run(claude, [Tool("lookup", "d", NoArgs, broken)])
    (result,) = claude.tool_results("knowledge")
    assert result["is_error"] is True
    assert "10.0.0.1" not in result["content"]


async def test_unknown_tool_is_reported_to_the_model_as_an_error():
    claude = FakeClaude(knowledge=[tool_use("nope"), message(text("Ok."))])
    await run(claude)
    assert claude.tool_results("knowledge")[0]["is_error"] is True


@pytest.mark.parametrize(
    ("model", "has_fallback"), [("claude-opus-5-6", True), ("claude-haiku-5-5", False)]
)
async def test_effort_and_refusal_fallback_are_sent(model, has_fallback):
    claude = FakeClaude(knowledge=[message(text("Ok."))])
    await run(claude, config=ModelConfig(model, "high"))
    (request,) = claude.requests("knowledge")
    assert request["output_config"]["effort"] == "high"
    assert ("fallbacks" in request) is has_fallback


async def test_structured_output_gives_up_after_two_attempts():
    claude = FakeClaude(router=[message(text("{}")), message(text("not json"))])
    with pytest.raises(LLMError, match="structured"):
        await LLM(claude, 100, 3).structured("router", OPUS, load("router"), "hi", RoutePlan)
    assert len(claude.requests("router")) == 2
