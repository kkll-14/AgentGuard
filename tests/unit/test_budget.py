import pytest

from agentguard.harness.budget import Blocked, RunBudget


def test_steps_and_denied():
    b = RunBudget(clock=lambda: 0.0)
    for _ in range(12):
        b.begin()
        b.finish("denied")
    with pytest.raises(Blocked, match="steps"):
        b.begin()


def test_breaker_denial_neutral():
    b = RunBudget(clock=lambda: 0.0)
    for status in ("fault", "fault", "denied", "fault"):
        b.begin()
        b.finish(status)
    with pytest.raises(Blocked, match="circuit"):
        b.begin()


def test_resets_and_deadline():
    t = [0.0]
    b = RunBudget(clock=lambda: t[0])
    for status in ("fault", "fault", "ok", "fault", "fault", "tests", "fault", "fault"):
        b.begin()
        b.finish(status)
    assert not b.breaker.open
    t[0] = 180.0
    with pytest.raises(Blocked, match="time"):
        b.begin()


def test_pairing():
    budget = RunBudget()
    with pytest.raises(Blocked, match="idle"):
        budget.finish("ok")
    budget.begin()
    with pytest.raises(Blocked, match="busy"):
        budget.begin()
