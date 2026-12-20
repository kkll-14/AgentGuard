import json
from decimal import Decimal
from unittest.mock import Mock

import pytest

from agentguard import cli
from agentguard.models.client import ModelClient
from agentguard.sandbox.docker_runner import DockerRunner
from agentguard.schemas import ToolResult
from benchmarks import routing as rt
from benchmarks.metrics import quantiles, summarize
from benchmarks.run import collect, main

MODELS = {"strong": "big", "light": "small", "review": "judge"}
SHEET = {
    "currency": "USD",
    "unit": 1000000,
    "as_of": "2026-12-18",
    "models": {k: {"input": "2", "cached": "1", "output": "3"} for k in MODELS.values()},
}


def test_matrix(tmp_path, monkeypatch):
    monkeypatch.setattr(ModelClient, "complete", lambda *a: pytest.fail("unexpected external call"))
    plan = rt.matrix()
    assert len(set(plan)) == len(plan) == 54
    assert all({p for _, _, p in plan[i : i + 3]} == set(rt.PROFILES) for i in range(0, 54, 3))
    assert {plan[i][2] for i in (0, 18, 36)} == set(rt.PROFILES)
    dest = tmp_path / "empty"
    assert main(["--suite", "routing", "--strict", "--out", str(dest)]) == 1
    assert rt.verify(dest) == "BLOCKED"
    assert all(r["total_usd"] is None for r in rt.read(dest / "summary.json")["profiles"].values())


def test_partial_usage_and_failed_costs():
    assert quantiles(range(1, 21)) == {"p50_ms": 10, "p95_ms": 19}
    rows = [
        {
            "profile": p,
            "attempts": [],
            "ms": turn,
            "status": "PASS",
            "cost_usd": "2" if p == "strong" else "1",
        }
        for turn, _, p in rt.matrix()
    ]
    assert summarize(rows)["routed"]["savings_pct"] == 50
    rows[0].update(status="FAIL", ms=3000)
    stats = summarize(rows)
    assert stats["strong"]["total_usd"] == "36"
    assert Decimal(stats["strong"]["per_success_usd"]) == Decimal(36) / 17
    assert stats["strong"]["failed"]["p95_ms"] == 3000
    assert stats["light"]["savings_pct"] is None
    rows[0].update(cost_usd=None)
    assert summarize(rows)["strong"]["total_usd"] is None


def test_collect_skip_fail(tmp_path):
    path = tmp_path / "x.xml"
    path.write_text(
        '<testsuite><testcase classname="test_a" name="test_sample[0]"/><testcase classname="test_a" name="test_sample[1]"><skipped/></testcase><testcase classname="test_b" name="test_error"><error/></testcase></testsuite>'
    )
    assert collect(path) == {"a.sample": "SKIP", "b.error": "FAIL"}


def test_reject_duplicate_models():
    with pytest.raises(ValueError):
        rt.quote(SHEET, {**MODELS, "review": "big"})
    assert rt.quote(SHEET, MODELS) == Decimal("0.072")


@pytest.fixture
def synthetic(monkeypatch, tmp_path):
    # 仅在 pytest 临时目录模拟 SDK 与模型，禁止外部调用及遥测。
    for k, v in MODELS.items():
        monkeypatch.setenv("AGENTGUARD_" + k.upper() + "_MODEL", v)
    for k, v in {
        "API_KEY": "fake",
        "BASE_URL": "http://127.0.0.1:1",
        "IMAGE": "sha256:" + "a" * 64,
        "LANGFUSE_ENABLED": "false",
    }.items():
        monkeypatch.setenv("AGENTGUARD_" + k, v)

    def execute(self, req, seconds):
        path = next(iter(self.snapshot.files))
        lines = (self.snapshot.path / path).read_text(encoding="utf-8").splitlines()
        body = (
            path
            if req.tool == "list_files"
            else "\n".join(
                f"{path}:{i}:{line}"
                for i, line in enumerate(lines, 1)
                if not req.query or req.query.casefold() in line.casefold()
            )
        )
        return ToolResult(status="ok", code="OK", output=body, exit_code=0, cleaned=True)

    def complete(self, model, instruction, payload, timeout):
        answer = "[]" if "JSON 数组" in instruction else "依据证据复核"
        if model == "judge":
            task = json.loads(payload)["task"]
            assert "profile" not in task
            refs = task["evidence_refs"]
            answer = json.dumps(
                {"verdict": "pass", "evidence_refs": refs, "reasons": dict.fromkeys(refs, "合成异常")}
            )
        return (
            model,
            answer,
            {
                "prompt_tokens": 10,
                "completion_tokens": 5,
                "prompt_tokens_details": {"cached_tokens": 3},
            },
        )

    monkeypatch.setattr(cli, "connect", lambda _: Mock())
    monkeypatch.setattr(DockerRunner, "execute", execute)
    monkeypatch.setattr(DockerRunner, "sweep", lambda _: True)
    monkeypatch.setattr(ModelClient, "complete", complete)
    path = tmp_path / "sheet.json"
    path.write_text(json.dumps(SHEET))
    return [
        "--suite",
        "routing",
        "--live",
        "--prices",
        str(path),
        "--out",
        str(tmp_path / "sim"),
        "--budget-usd",
    ]


def test_synthetic_end_to_end(tmp_path, synthetic):
    assert main([*synthetic, "1"]) == 0
    directory = tmp_path / "sim"
    assert rt.verify(directory) == "PASS"
    stats = rt.read(directory / "summary.json")["profiles"]["routed"]
    assert (stats["success"], stats["review_calls"], stats["calls"]) == (18, 18, 72)
    assert Decimal(stats["total_usd"]) == Decimal("0.002304")
    assert Decimal(stats["review_usd"]) == Decimal("0.000576")
    scores = directory / "scores.jsonl"
    rows = scores.read_text(encoding="utf-8").splitlines()
    scores.write_text("\n".join([rows[1], *rows[1:]]), encoding="utf-8")
    assert rt.verify(directory) == "FAIL"
    scores.write_text("\n".join(rows), encoding="utf-8")
    path = next((directory / "1-R1-strong").glob("ag_*/evidence/001.json"))
    path.write_text("{}")
    assert rt.verify(directory) == "FAIL"


def test_budget_stop(tmp_path, synthetic):
    assert main([*synthetic, "0.01"]) == 1
    assert rt.read(tmp_path / "sim/summary.json")["stop"] == "BUDGET"
    assert not (tmp_path / "sim/fixtures").exists()


def test_unknown_bill_stop(tmp_path, synthetic, monkeypatch):
    monkeypatch.setattr(ModelClient, "complete", lambda self, model, *args: (model, "[]", {}))
    assert main([*synthetic, "1"]) == 1
    report = rt.read(tmp_path / "sim/summary.json")
    assert report["stop"] == "UNKNOWN_COST"
    first = json.loads((tmp_path / "sim/scores.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert first["review"] == "insufficient_evidence" and first["cost_usd"] is None
    assert sum(v["executed"] for v in report["profiles"].values()) == 1
