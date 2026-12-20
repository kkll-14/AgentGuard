from unittest.mock import Mock

from agentguard.harness.budget import RunBudget
from agentguard.harness.runner import run
from agentguard.harness.state import RunState
from agentguard.hooks.engine import Gateway
from agentguard.models.router import Router
from agentguard.schemas import ToolResult
from agentguard.tools.registry import TOOLS
from agentguard.tracing.events import RunLog


def test_body_injection_and_artifact_boundary(tmp_path):
    log = RunLog(tmp_path)
    executor = Mock()
    budget = RunBudget()
    client = Mock()
    client.complete.side_effect = [
        ("strong", "[]", {}),
        ("light", "app.log 记录错误", {}),
        ("strong", "核对来源", {}),
    ]

    def output(req, seconds):
        if req.tool == "list_files":
            return ToolResult(status="ok", code="OK", output="app.log")
        return ToolResult(
            status="ok",
            code="OK",
            output="app.log:1:ERROR sample\n"
            + "a" * 2400
            + "RAW_ONLY_928\n"
            + "b" * 3000
            + "\napp.log:4:END",
        )

    executor.execute.side_effect = output
    gateway = Gateway(budget, executor, {"app.log", "nested/SKILL.md"}, TOOLS, log)
    router = Router("routed", log, budget, client, {"strong": "strong", "light": "light"})
    state = RunState()
    run(gateway, router, state)
    assert state.status == "findings_found"
    assert "安全审查技能" in client.complete.call_args_list[0].args[1]
    assert "依赖审查技能" not in str(client.complete.call_args_list)
    assert "RAW_ONLY_928" not in str(client.complete.call_args_list)
    assert "RAW_ONLY_928" in (log.path / "artifacts/002.txt").read_text()
    assert "RAW_ONLY_928" not in (log.path / "events.jsonl").read_text(encoding="utf-8")
    assert [e["name"] for e in log.history if e["event"] == "skill"] == ["security"]
