from time import monotonic

from agentguard.schemas import ToolResult
from agentguard.tools.registry import TOOLS

from .post_tool import record
from .pre_tool import decide


class Gateway:
    def __init__(self, budget, executor, files, allowed, log):
        self.budget, self.executor, self.files, self.allowed, self.log = (
            budget,
            executor,
            files,
            allowed,
            log,
        )

    def call(self, raw, *, proposed=False):
        self.budget.begin()
        step = self.budget.steps
        start = monotonic()
        allowed = self.allowed & {"read_file", "search_text"} if proposed else self.allowed
        decision = decide(raw, self.files, allowed)
        name = raw.get("tool") if isinstance(raw, dict) else None
        tool = name if isinstance(name, str) and name in TOOLS else "unknown"
        self.log.emit("pre_tool_use", step=step, tool=tool, decision=decision.code)
        if decision.request is None:
            result = ToolResult(status="denied", code=decision.code)
        else:
            try:
                result = self.executor.execute(decision.request, self.budget.remaining)
            except (RuntimeError, OSError, ValueError):
                result = ToolResult(status="fault", code="EXECUTOR_ERROR")
        self.budget.finish(result.status)
        record(self.log, step, tool, result, round((monotonic() - start) * 1000, 2))
        return result
