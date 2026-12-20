import json
from unittest.mock import Mock

import pytest

from agentguard.harness.budget import RunBudget
from agentguard.harness.state import RunState
from agentguard.hooks.post_tool import record
from agentguard.models.router import Router
from agentguard.review import review
from agentguard.schemas import ToolResult
from agentguard.tracing.events import RunLog

REF = "evidence/001.json"


@pytest.fixture
def case(tmp_path):
    log = RunLog(tmp_path)
    log.emit("private", note="MAIN_ONLY_9876")
    record(
        log,
        1,
        "read_file",
        ToolResult(
            status="ok", code="OK", output="app.log:1:ERROR sample\nBearer fake_key\n" + "context" * 100
        ),
        3,
    )
    state = RunState(
        status="findings_found", findings=[REF + " · app.log:1:ERROR sample"], advice="核对异常栈"
    )
    router = Router("strong", log, RunBudget(), Mock(), {"strong": "planner", "light": "reader"})
    router.client.history = ["MAIN_ONLY_9876"]
    return log, state, router


def verdict(kind="pass", ref=REF):
    data = {"verdict": kind, "evidence_refs": [ref], "reasons": {ref: "文件位置与记录一致"}, "gaps": []}
    return "judge", json.dumps(data), {"prompt_tokens": 200, "completion_tokens": 50}


def test_independent_payload_and_one_supplement(case):
    log, state, router = case
    client = Mock()
    client.complete.side_effect = [verdict("insufficient_evidence"), verdict()]
    review(*case, client=client, model="judge")
    assert state.review == "pass"
    assert router.usage.spent == 500
    router.client.complete.assert_not_called()
    assert client.complete.call_count == 2
    first, second = client.complete.call_args_list
    assert len(first.args[2]) < len(second.args[2])
    assert "MAIN_ONLY_9876" not in str(client.complete.call_args_list)
    assert "fake_key" not in str(client.complete.call_args_list)
    task = json.loads(first.args[2])["task"]
    assert set(task) == {"task_id", "objective", "criteria", "claims", "evidence_refs", "limits"}
    assert task["evidence_refs"] == [REF]
    assert task["claims"][-1].endswith("核对异常栈")
    assert (log.path / "agent-card.json").is_file()


def test_refuse_third_round(case):
    client = Mock()
    client.complete.return_value = verdict("insufficient_evidence")
    review(*case, client=client, model="judge")
    assert client.complete.call_count == 2
    assert case[1].review == "insufficient_evidence"


@pytest.mark.parametrize(
    "reply",
    [
        verdict(ref="../invalid"),
        ("judge", '{"verdict":"pass"}', {}),
        ("judge", '{"verdict":"pass","evidence_refs":["evidence/001.json"],"reasons":{}}', {}),
        ("judge", "not-json", {}),
    ],
)
def test_bad_judge(case, reply):
    client = Mock()
    client.complete.return_value = reply
    review(*case, client=client, model="judge")
    assert case[1].review == "insufficient_evidence"


def test_missing_evidence(case):
    log, state, _ = case
    (log.path / REF).write_text("tamper", encoding="utf-8")
    client = Mock()
    review(*case, client=client, model="judge")
    assert state.status == "incomplete" and state.review != "pass"
    client.complete.assert_not_called()


def test_no_review_model(case):
    client = Mock()
    review(*case, client=client, model="planner")
    assert case[1].review == "not_reviewed"
    client.complete.assert_not_called()


def test_unknown_claim(case):
    case[1].findings = ["evidence/999.json · 不存在"]
    client = Mock()
    review(*case, client=client, model="judge")
    assert case[1].review == "insufficient_evidence"
    client.complete.assert_not_called()


def test_revise(case):
    client = Mock()
    client.complete.return_value = verdict("revise")
    review(*case, client=client, model="judge")
    assert case[1].review == "revise"


def test_offline_never_calls_configured_reviewer(case):
    log, state, router = case
    router.profile = "offline"
    client = Mock()
    review(log, state, router, client=client, model="judge")
    client.complete.assert_not_called()
    assert state.review == "not_reviewed"
