import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from agentguard import cli
from agentguard.sandbox.docker_runner import Unavailable
from agentguard.schemas import ToolResult

FIX = Path(__file__).parents[1] / "fixtures"


def test_no_engine(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "connect", Mock(side_effect=Unavailable("DOCKER_UNAVAILABLE")))
    reader = Mock()
    monkeypatch.setattr(cli, "root_dir", reader)
    assert cli.main(["audit", "example", "--out", str(tmp_path / "reports")]) == 4
    reader.assert_not_called()
    assert not (tmp_path / "reports").exists()


@pytest.mark.parametrize("fixture", ["failing_repo", "logs"])
def test_pipeline_with_fake_tools(monkeypatch, tmp_path, fixture):
    client = Mock()
    monkeypatch.setattr(cli, "connect", lambda image: client)
    executor = Mock()
    executor.sweep.return_value = True

    def simulate(req, seconds):
        if req.tool == "run_tests":
            return ToolResult(
                status="tests",
                code="ASSERTION_FAILED",
                exit_code=1,
                output='File "/src/tests/test_total.py", line 6\nAssertionError: -1 != 5',
            )
        return ToolResult(status="ok", code="OK", exit_code=0, output="application.log:2:ERROR -1 != 5")

    executor.execute.side_effect = simulate
    monkeypatch.setattr(cli, "DockerRunner", lambda *args: executor)
    assert cli.main(["audit", str(FIX / fixture), "--out", str(tmp_path)]) == 1
    (path,) = tmp_path.glob("ag_*")
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["origin"] == "simulation" and len(manifest["snapshot_id"]) == 64
    assert manifest["source_verified"] and manifest["containers_cleaned"]
    assert manifest["test_status"] == ("ASSERTION_FAILED" if fixture == "failing_repo" else "not_run")
    assert "evidence/" in (path / "report.md").read_text(encoding="utf-8")
    assert not json.loads((path / "usage.json").read_text())["attempts"]
    client.close.assert_called_once()
