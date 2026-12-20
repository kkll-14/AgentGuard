import json
from hashlib import sha256

import pytest

from agentguard import artifacts
from agentguard.hooks.post_tool import record
from agentguard.report import verify_evidence
from agentguard.schemas import ToolResult
from agentguard.tracing.events import RunLog


@pytest.mark.parametrize(
    "content,unload",
    [("a" * 2048, False), ("a" * 2049, True), ("中" * 682 + "ab", False), ("中" * 683, True)],
)
def test_utf8_threshold(tmp_path, content, unload):
    log = RunLog(tmp_path)
    result = ToolResult(status="ok", code="OK", output=content)
    record(log, 1, "read_file", result, 2)
    evidence = json.loads((log.path / "evidence/001.json").read_text(encoding="utf-8"))
    assert bool(evidence["artifact"]) == unload
    assert len(result.output.encode()) <= 2048
    assert verify_evidence(log)
    if unload:
        meta = evidence["artifact"]
        assert sha256(content.encode()).hexdigest() == meta["sha256"]
        assert meta["bytes"] == len(content.encode())
        (log.path / meta["ref"]).write_text("tampered", encoding="utf-8")
        assert not verify_evidence(log)


def test_limits_preview_and_redaction(tmp_path, monkeypatch):
    log = RunLog(tmp_path)
    monkeypatch.setattr(artifacts, "MAX_ITEM", 3001)
    monkeypatch.setattr(artifacts, "MAX_RUN", 4000)
    for step in [1, 2, 3]:
        result = ToolResult(
            status="ok", code="OK", output="token=private-canary\nERROR expected\n" + "中" * 2049
        )
        record(log, step, "read_file", result, 2)
        assert result.truncated
        if step == 1:
            assert "ERROR expected" in result.output
    files = list((log.path / "artifacts").glob("*.txt"))
    assert sum(p.stat().st_size for p in files) <= 4000
    assert all("private-canary" not in p.read_text(encoding="utf-8") for p in files)
    assert verify_evidence(log)
