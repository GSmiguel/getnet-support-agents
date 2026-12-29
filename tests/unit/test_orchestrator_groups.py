from app.agents.contracts import Step
from app.orchestrator.service import group_steps
from tests.fakes import step


def test_independent_steps_share_a_group_and_dependent_ones_wait():
    steps = [
        Step(**s)
        for s in (
            step("customer_support"),
            step("knowledge"),
            step("knowledge", after=True),
        )
    ]
    assert [len(g) for g in group_steps(steps)] == [2, 1]
