"""固定合成证据演示。无输入路径参数，不可替代生产执行器，不运行被审代码。"""

import json
from hashlib import sha256
from pathlib import Path

from agentguard.config import load_policy
from agentguard.harness.budget import RunBudget
from agentguard.harness.runner import run
from agentguard.harness.state import RunState
from agentguard.hooks.engine import Gateway
from agentguard.models.router import Router
from agentguard.report import write_report
from agentguard.schemas import ToolResult
from agentguard.tracing.events import RunLog

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = {
    "calculator.py": "def total(left, right):\n    return left - right",
    "tests/test_total.py": "import unittest\nfrom calculator import total\n\nclass TotalTests(unittest.TestCase):\n    def test_sum(self):\n        self.assertEqual(total(2, 3), 5)",
}


class Synthetic:
    def execute(self, request, seconds):
        status, code = "ok", "OK"
        if request.tool == "run_tests":
            status, code = "tests", "ASSERTION_FAILED"
            text = 'File "/src/tests/test_total.py", line 6\nAssertionError: -1 != 5'
        elif request.tool == "read_file":
            text = "\n".join(
                f"{request.path}:{idx}:{line}"
                for idx, line in enumerate(SAMPLES[request.path].splitlines(), 1)
                if request.start <= idx < request.start + request.count
            )
        elif request.tool == "list_files":
            text = "\n".join(SAMPLES)
        else:
            text = ""
        return ToolResult(
            status=status,
            code=code,
            output=text,
            output_bytes=len(text.encode()),
            exit_code=1 if status == "tests" else 0,
        )


def main():
    log = RunLog(ROOT / "runs")
    log.emit("start", profile="offline", origin="simulation")
    files = {k: sha256(v.encode()).hexdigest() for k, v in SAMPLES.items()}
    log.snapshot_id = sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    budget = RunBudget()
    router = Router("offline", log, budget)
    state = RunState()
    gateway = Gateway(budget, Synthetic(), files, load_policy(), log)
    run(gateway, router, state)
    if state.status != "findings_found" or not any(
        "tests/test_total.py:6" in v for v in state.findings
    ):
        raise RuntimeError("演示未重现预期发现")
    write_report(
        log, state, budget, router.usage, {"profile": "offline", "files": files, "image": None}
    )
    print(log.path / "report.md")


if __name__ == "__main__":
    main()
