from datetime import datetime

import pytest

from app.agents.contracts import Request
from app.agents.router import MAX_STEPS, RouterAgent
from app.errors import LLMError
from app.llm.client import LLM, ModelConfig
from tests.fakes import FakeClaude, plan, step


def route(reply):
    router = RouterAgent(LLM(FakeClaude(router=[reply]), 100, 1), ModelConfig("m", "low"))
    return router.route(Request("hi", "cliente1988", datetime(2026, 12, 29)))


async def test_plan_is_cut_to_the_maximum_number_of_steps():
    assert len((await route(plan(*[step("knowledge")] * 5))).steps) == MAX_STEPS


async def test_plan_without_steps_is_an_error_unless_blocked():
    with pytest.raises(LLMError, match="no steps"):
        await route(plan())
    assert (await route(plan(safety="unsafe"))).steps == []
