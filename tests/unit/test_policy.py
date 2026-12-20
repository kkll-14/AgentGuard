import json
from unittest.mock import Mock

import pytest

from agentguard.config import load_policy
from agentguard.harness.budget import Blocked, RunBudget
from agentguard.hooks.engine import Gateway
from agentguard.hooks.pre_tool import decide
from agentguard.schemas import ToolResult
from agentguard.tracing.events import RunLog


@pytest.fixture
def gateway(tmp_path):
    return Gateway(RunBudget(), Mock(), {"src/demo.py"}, load_policy(), RunLog(tmp_path))


@pytest.mark.parametrize(
    "request_data",
    [
        {"tool": "shell", "command": "rm -rf"},
        {"tool": "list_files", "cmd": "list && delete"},
        {"tool": "network", "url": "https://invalid.example"},
        {"tool": "unlisted"},
        {"tool": "read_file", "path": "src/demo.py", "count": 999},
        {"tool": "read_file", "path": "src/demo.py", "start": "3"},
        {"tool": "run_tests", "env": {"PATH": "other"}},
        {"tool": "search_text", "query": "a\nb"},
        {"tool": "search_text", "query": ""},
        {"tool": []},
        None,
        [],
    ],
)
def test_policy_denials(gateway, request_data):
    assert gateway.call(request_data).status == "denied"
    gateway.executor.execute.assert_not_called()
    assert gateway.log.history[-1]["status"] == "denied"
    assert gateway.budget.steps == 1


@pytest.mark.parametrize(
    "name",
    [
        "../file",
        "/etc/file",
        "D:/x",
        "C:x",
        r"\\share\file",
        "src/../x",
        "file:stream",
        ".env",
        "NUL.txt",
        "src/a|b",
        "src/-flags",
        "src/no.py",
    ],
)
def test_paths(gateway, name):
    assert gateway.call({"tool": "read_file", "path": name}).code == "PATH_DENIED"
    gateway.executor.execute.assert_not_called()


def test_policy_can_only_reduce():
    assert decide({"tool": "run_tests"}, set(), set()).request is None
    assert decide({"tool": "shell"}, set(), {"shell"}).request is None


def test_breaker(gateway):
    gateway.executor.execute.side_effect = RuntimeError("private")
    for _ in range(3):
        assert gateway.call({"tool": "list_files"}).status == "fault"
    with pytest.raises(Blocked, match="circuit"):
        gateway.call({"tool": "list_files"})
    assert gateway.executor.execute.call_count == 3


def test_evidence_redacted(gateway):
    gateway.executor.execute.return_value = ToolResult(
        status="ok", code="OK", output="Bearer private_id\npassword=demo"
    )
    result = gateway.call({"tool": "read_file", "path": "src/demo.py"})
    assert "private_id" not in result.output
    assert "demo" not in json.loads((gateway.log.path / "evidence/001.json").read_text())["output"]
    assert [r["event"] for r in gateway.log.history] == ["pre_tool_use", "post_tool_use"]
