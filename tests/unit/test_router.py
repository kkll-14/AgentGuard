from unittest.mock import Mock

import pytest

from agentguard.harness.budget import RunBudget
from agentguard.models.client import ModelFailure
from agentguard.models.router import Router
from agentguard.tracing.events import RunLog


@pytest.fixture
def router(tmp_path):
    return Router(
        "routed", RunLog(tmp_path), RunBudget(), Mock(), {"light": "small", "strong": "large"}
    )


def test_routes(router):
    router.client.complete.side_effect = lambda m, *args: (
        m,
        "ok",
        {"prompt_tokens": 11, "completion_tokens": 3},
    )
    for role in ("plan", "extract", "repair"):
        assert router.ask(role, "规则", "Bearer demo_secret") == "ok"
    assert [c["actual"] for c in router.usage.calls] == ["large", "small", "large"]
    assert router.usage.spent == 42
    assert "demo_secret" not in str(router.client.complete.call_args_list)


def test_retry_once(router):
    router.client.complete.side_effect = [OSError(), ("large", "ok", {}), OSError()]
    assert router.ask("extract", "rule", "data") == "ok"
    with pytest.raises(ModelFailure):
        router.ask("extract", "rule", "data")
    assert [c["route"] for c in router.usage.calls] == ["light", "strong", "strong"]
    assert router.usage.calls[0]["status"] == "failed"
    assert router.usage.spent > 0


def test_model_limit(router):
    router.usage.max_tokens = 30
    with pytest.raises(ModelFailure, match="MODEL_BUDGET"):
        router.ask("plan", "rule", "data")
    router.client.complete.assert_not_called()


def test_wrong_identity(router):
    router.client.complete.return_value = ("other", "data", {})
    with pytest.raises(ModelFailure):
        router.ask("plan", "rule", "data")
    assert router.usage.calls[0]["actual"] == "other"


def test_interrupted_usage(router):
    router.prices = {m: {"input": "2", "output": "4", "cached": "1"} for m in ("small", "large")}
    usage = {"prompt_tokens": 10, "completion_tokens": 4, "prompt_tokens_details": {"cached_tokens": 2}}
    router.client.complete.side_effect = [("small", None, usage), ("large", "ok", usage)]
    assert router.ask("extract", "rule", "data") == "ok"
    assert [r["status"] for r in router.usage.calls] == ["failed", "ok"]
    assert router.usage.cost == "0.000068"
