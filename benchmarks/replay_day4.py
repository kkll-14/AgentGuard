"""固定的 G08–G11 演示。只接收自建夹具，不连接 Docker 或外部模型。"""

import json
import os
from multiprocessing import get_context
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from agentguard import cli
from agentguard.schemas import ToolResult

ROOT = Path(__file__).resolve().parents[1]
LINE = "application.log:1:ERROR tests/test_total.py:6 AssertionError: -1 != 5"


class DemoExecutor:
    origin = "simulation"

    def __init__(self, *_):
        pass

    def execute(self, req, seconds):
        if req.tool == "list_files":
            text = "application.log\n" + "".join(f"history-{n:03}.md\n" for n in range(60))
        elif req.tool == "search_text":
            text = LINE + "\n" + "trace details " * 300 + "\ntoken=SIMULATED_PRIVATE_VALUE\nend"
        else:
            text = LINE
        return ToolResult(
            status="ok", code="OK", output=text, output_bytes=len(text.encode()), exit_code=0
        )

    def sweep(self):
        return True


class DemoModel:
    def complete(self, model, instruction, payload, timeout):
        if model == "mock-reviewer":
            doc = json.loads(payload)
            refs = doc["task"]["evidence_refs"]
            answer = json.dumps(
                {
                    "verdict": "pass",
                    "evidence_refs": refs,
                    "reasons": {r: "合成日志可证明出现该条异常，不能证明根因。" for r in refs},
                    "gaps": [],
                }
            )
        elif model == "mock-light":
            answer = "日志记录了测试断言不一致。"
        elif "JSON" in instruction:
            answer = "[]"
        else:
            answer = "请核对断言预期和函数返回值，再在隔离环境中复测。"
        return model, answer, {}


def phase(base, run_id):
    env = {
        "AGENTGUARD_STRONG_MODEL": "mock-planner",
        "AGENTGUARD_LIGHT_MODEL": "mock-light",
        "AGENTGUARD_REVIEW_MODEL": "mock-reviewer",
        "AGENTGUARD_IMAGE": "",
    }
    with (
        patch.dict(os.environ, env),
        patch.object(cli, "connect", return_value=Mock()),
        patch.object(cli, "DockerRunner", DemoExecutor),
        patch("agentguard.models.router.ModelClient", DemoModel),
    ):
        command = (
            ["resume", run_id]
            if run_id
            else ["audit", str(base / "fixture"), "--profile", "routed", "--context-bytes", "1024"]
        )
        code = cli.main([*command, "--out", str(base / "runs")])
        if code != (1 if run_id else 6):
            raise RuntimeError(f"合成演示意外退出 {code}")


def main():
    base = ROOT / "runs" / ("demo4_" + uuid4().hex)
    fixture = base / "fixture"
    fixture.mkdir(parents=True)
    (fixture / "application.log").write_text(LINE, encoding="utf-8")
    for n in range(60):
        (fixture / f"history-{n:03}.md").write_text("demo", encoding="utf-8")
    ctx = get_context("spawn")
    pids = []
    folder = None
    for _ in range(2):
        child = ctx.Process(target=phase, args=(base, folder.name if folder else None))
        child.start()
        pids.append(child.pid)
        child.join(60)
        if child.exitcode is None:
            child.terminate()
            child.join()
            raise TimeoutError("演示超时")
        if child.exitcode:
            raise RuntimeError("演示子进程失败")
        (folder,) = (base / "runs").glob("ag_*")
    rows = [
        json.loads(line) for line in (folder / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    steps = [r["tool"] for r in rows if r["event"] == "post_tool_use"]
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    required = {"offload", "skill", "compaction", "handoff", "resume", "review"}
    if (
        steps != ["list_files", "search_text", "read_file"]
        or not required.issubset({r["event"] for r in rows})
        or manifest["origin"] != "simulation"
        or manifest["review"] != "pass"
    ):
        raise RuntimeError("交接或证据核验未通过")
    print(
        json.dumps(
            {
                "processes": pids,
                "tools": steps,
                "source": "simulation",
                "report": str(folder / "report.md"),
            }
        )
    )


if __name__ == "__main__":
    main()
