"""从仓库根目录运行。只执行本仓库受信测试和固定合成夹具。"""

import argparse
import json
import os
import platform
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from agentguard import __version__

from . import routing
from .scoring import score, validate_cases

ROOT = Path(__file__).resolve().parents[1]


def collect(path):
    groups = defaultdict(list)
    for node in ET.parse(path).iter("testcase"):
        module = node.attrib["classname"].split(".")[-1].removeprefix("test_")
        name = node.attrib["name"].removeprefix("test_")
        key = module + "." + name.split("[")[0]
        result = (
            "FAIL"
            if node.find("failure") is not None or node.find("error") is not None
            else "SKIP"
            if node.find("skipped") is not None
            else "PASS"
        )
        groups[key].append(result)
        if key in {"docker.real_constraints", "docker.demo"}:
            groups[module + "." + name].append(result)
    return {
        k: ("FAIL" if "FAIL" in v else "SKIP" if "SKIP" in v else "PASS") for k, v in groups.items()
    }


def process(args, timeout):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("AGENTGUARD_", "PYTEST_"))
        or k in {"AGENTGUARD_IMAGE", "AGENTGUARD_REQUIRE_DOCKER"}
    }
    env.update(PYTHONUTF8="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    try:
        return subprocess.run(
            [sys.executable, *args], cwd=ROOT, env=env, timeout=timeout, check=False
        ).returncode
    except subprocess.TimeoutExpired:
        return 124


def acceptance(out, report):
    cases = [
        json.loads(line)
        for line in (ROOT / "benchmarks/cases.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    validate_cases(cases)
    path = out / "tests.xml"
    code = process(
        [
            "-m",
            "pytest",
            "-q",
            "--tb=short",
            "-rxXs",
            "--strict-markers",
            "--junitxml",
            str(path),
            "tests/unit",
            "tests/integration",
        ],
        600,
    )
    outcomes = collect(path) if path.exists() else {}
    outcomes["replay"] = "PASS" if process(["benchmarks/replay_day4.py"], 145) == 0 else "FAIL"
    outcomes["live"] = routing.verify(report) if report else "BLOCKED"
    rows = []
    for case in cases:
        checks = case["checks"]
        if sys.platform != "win32":
            checks = [k for k in checks if "junction" not in k]
        details = {k: outcomes.get(k, "BLOCKED") for k in checks}
        rows.append({**case, "checks": details, "status": score(checks, details)})
    counts = Counter(r["status"] for r in rows)
    summary = {
        "counts": dict(counts),
        "pytest_exit": code,
        "routing": outcomes["live"],
        "complete": counts["PASS"] == 12 and code == 0,
    }
    table = [
        "# AgentGuard 验收",
        "",
        "合成回放仅验证控制流。真实容器和真实模型单独计分。",
        "",
        "|场景|范围|结论|未通过检查|",
        "|---|---|---|---|",
    ]
    for r in rows:
        issues = ", ".join(k + " " + v for k, v in r["checks"].items() if v != "PASS")
        table.append(f"|{r['id']}|{r['title']}|{r['status']}|{issues or '—'}|")
    return rows, summary, table, bool(code or counts["FAIL"])


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--suite", choices=["acceptance", "routing"], required=True)
    p.add_argument("--profiles", nargs="+", default=list(routing.PROFILES))
    p.add_argument("--strict", action="store_true")
    p.add_argument("--live", action="store_true")
    p.add_argument("--budget-usd", type=Decimal)
    p.add_argument("--prices", type=Path)
    p.add_argument("--routing-report", type=Path)
    p.add_argument("--out", type=Path)
    a = p.parse_args(argv)
    if tuple(a.profiles) != routing.PROFILES:
        p.error("必须按 strong light routed 完整指定三组")
    if a.live and (
        a.suite != "routing"
        or not a.prices
        or a.budget_usd is None
        or not a.budget_usd.is_finite()
        or a.budget_usd <= 0
    ):
        p.error("实跑仅限 routing，需提供 --prices 与正数 --budget-usd")
    out = (a.out or ROOT / "runs" / (a.suite + "_" + uuid4().hex)).resolve()
    out.mkdir(parents=True, exist_ok=False)
    manifest = {
        "source_sha256": routing.source_hash(),
        "cases_sha256": routing.digest((ROOT / "benchmarks/cases.jsonl").read_bytes()),
        "suite": a.suite,
        "version": __version__,
        "time": datetime.now(UTC).isoformat(),
        "python": platform.python_version(),
        "system": platform.system(),
    }
    if a.suite == "acceptance":
        rows, summary, table, error = acceptance(out, a.routing_report)
        manifest["image"] = (
            os.getenv("AGENTGUARD_IMAGE", "")
            if os.getenv("AGENTGUARD_IMAGE", "").startswith("sha256:")
            else None
        )
    else:
        rows, summary, table, error = routing.run(a, out, manifest)
    for name, value in [("manifest", manifest), ("summary", summary)]:
        (out / (name + ".json")).write_text(
            json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    (out / "scores.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8"
    )
    with (out / "events.jsonl").open("x", encoding="utf-8") as stream:
        for row in rows:
            event = {
                k: row[k]
                for k in ("id", "round", "profile", "status", "run_id", "reason", "ms", "checks")
                if k in row
            }
            print(json.dumps(event, ensure_ascii=False), file=stream)
    (out / "report.md").write_text("\n".join(table) + "\n", encoding="utf-8")
    print("\n".join(table), out, sep="\n")
    return int(error or (a.strict and not summary["complete"]))


if __name__ == "__main__":
    raise SystemExit(main())
