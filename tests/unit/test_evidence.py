import hashlib
import json

from agentguard.hooks.post_tool import record
from agentguard.report import verify_evidence
from agentguard.schemas import ToolResult
from agentguard.tracing.events import RunLog


def test_mixed_origin_and_tamper(tmp_path):
    log = RunLog(tmp_path)
    record(log, 1, "list_files", ToolResult(status="ok", code="OK"), 4)
    assert verify_evidence(log)
    path = log.path / "evidence/001.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["origin"] = "docker"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert not verify_evidence(log)
    log.history[-1]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    assert not verify_evidence(log)
