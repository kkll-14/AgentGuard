import json
from unittest.mock import Mock

import pytest

from agentguard import cli
from agentguard.context import Progress, Window
from agentguard.schemas import ToolResult
from agentguard.tracing.events import RunLog


def test_compaction_and_pause(tmp_path):
    log = RunLog(tmp_path)
    work = Progress()
    window = Window(2000, log, work)
    assert not window.observe(1, "list_files", ToolResult(status="ok", code="OK", output="a" * 1400))
    assert not window.entries
    assert log.history[-1]["event"] == "compaction"
    assert window.observe(2, "list_files", ToolResult(status="ok", code="OK", output="中" * 550))


@pytest.fixture
def paused(tmp_path, monkeypatch):
    client = Mock()
    monkeypatch.setattr(cli, "connect", lambda image: client)
    calls = []
    executor = Mock()
    executor.sweep.return_value = True

    def run(req, seconds):
        calls.append(req.tool)
        return ToolResult(
            status="ok",
            code="OK",
            output="x" * 920 if req.tool == "list_files" else "app.log:1:ERROR demo",
        )

    executor.execute.side_effect = run
    monkeypatch.setattr(cli, "DockerRunner", lambda *args: executor)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.log").write_text("ERROR demo", encoding="utf-8")
    base = tmp_path / "runs"
    assert cli.main(["audit", str(repo), "--out", str(base), "--context-bytes", "1024"]) == 6
    (folder,) = base.glob("ag_*")
    assert (folder / "HANDOFF.md").exists()
    assert calls == ["list_files"]
    return folder, calls, repo


def resume(folder):
    return cli.main(["resume", folder.name, "--out", str(folder.parent)])


def test_resume_without_repeat(paused):
    folder, calls, _ = paused
    assert resume(folder) == 1
    assert calls == ["list_files", "search_text", "read_file"]
    assert json.loads((folder / "manifest.json").read_text(encoding="utf-8"))["steps"] == 3
    assert resume(folder) == 3
    assert len(calls) == 3


@pytest.mark.parametrize(
    "path",
    [
        "evidence/001.json",
        "events.jsonl",
        "HANDOFF.md",
        "checkpoint.json",
        "manifest.json",
        "usage.json",
    ],
)
def test_tamper(paused, path):
    folder, calls, _ = paused
    with (folder / path).open("ab") as file:
        file.write(b"x")
    assert resume(folder) == 3
    assert calls == ["list_files"]


def test_source_change(paused):
    folder, calls, source = paused
    (source / "app.log").write_text("changed")
    assert resume(folder) == 3
    assert calls == ["list_files"]


def test_policy_change(paused, monkeypatch):
    folder, calls, _ = paused
    monkeypatch.setattr(cli, "policy_path", lambda: folder / "HANDOFF.md")
    assert resume(folder) == 3
    assert calls == ["list_files"]


def test_resume_path_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "connect", lambda image: Mock())
    assert cli.main(["resume", "../bad", "--out", str(tmp_path)]) == 3


def test_concurrent_claim(paused):
    from concurrent.futures import ThreadPoolExecutor

    folder, calls, _ = paused
    with ThreadPoolExecutor(2) as workers:
        results = list(workers.map(resume, [folder, folder]))
    assert sorted(results) == [1, 3]
    assert calls == ["list_files", "search_text", "read_file"]


def test_image_change(paused, monkeypatch):
    folder, calls, _ = paused
    monkeypatch.setenv("AGENTGUARD_IMAGE", "sha256:" + "1" * 64)
    assert resume(folder) == 3
    assert calls == ["list_files"]


def test_skill_change(paused, monkeypatch):
    folder, calls, _ = paused
    monkeypatch.setattr(cli, "activate", lambda files: ({"security": {"sha256": "changed"}}, ""))
    assert resume(folder) == 3
    assert calls == ["list_files"]


def test_manipulated_plan_while_restoring(paused, monkeypatch):
    folder, calls, _ = paused
    real_build = cli.build

    def build(*args):
        snapshot = real_build(*args)
        (folder / "evidence/001.json").write_text("changed", encoding="utf-8")
        return snapshot

    monkeypatch.setattr(cli, "build", build)
    assert resume(folder) == 3
    assert calls == ["list_files"]


def test_checkpoint_mac(paused):
    folder, calls, _ = paused
    path = folder / "checkpoint.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["data"]["progress"]["cursor"] = 0
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert resume(folder) == 3
    assert calls == ["list_files"]
