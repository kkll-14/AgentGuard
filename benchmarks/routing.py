"""冻结夹具、轮换顺序和审计模型。默认只生成矩阵，不访问外部服务。"""

import hashlib
import json
import os
import re
import time
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from agentguard import __version__, cli
from agentguard.models.client import ModelClient, ModelFailure
from agentguard.report import verify_evidence
from agentguard.review import ReviewResult
from agentguard.tracing.events import RunLog

from .metrics import PROFILES, charge, summarize

FIX = Path(__file__).with_name("tasks.jsonl")
TASKS = {t["id"]: t for t in map(json.loads, FIX.read_text(encoding="utf-8").splitlines())}


def matrix():
    if list(TASKS) != ["R1", "R2", "L1", "L2", "E1", "E2"]:
        raise ValueError("TASK_SET")
    return [
        (turn + 1, key, PROFILES[(turn + i + j) % 3])
        for turn in range(3)
        for i, key in enumerate(TASKS)
        for j in range(3)
    ]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def source_hash():
    root = FIX.parents[1]
    tree = hashlib.sha256()
    for folder in (
        "src/agentguard",
        "benchmarks",
        "policies",
        "skills",
        "docker",
        "tests/unit",
        "tests/integration",
    ):
        for path in sorted((root / folder).rglob("*")):
            if path.is_file() and (
                path.suffix in {".py", ".yaml", ".md", ".jsonl"} or path.name == "Dockerfile"
            ):
                tree.update(path.relative_to(root).as_posix().encode())
                tree.update(hashlib.sha256(path.read_bytes()).digest())
    return tree.hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def quote(sheet, models):
    if sheet.get("currency") != "USD" or sheet.get("unit") != 1000000 or not sheet.get("as_of"):
        raise ValueError("PRICE_UNIT")
    if set(sheet) != {"currency", "unit", "as_of", "models"} or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}", sheet["as_of"]
    ):
        raise ValueError("PRICE_SHEET")
    rates = sheet["models"]
    if (
        set(models) != {"strong", "light", "review"}
        or len({m.casefold() for m in models.values() if m.strip()}) != 3
    ):
        raise ValueError("MODELS")
    if set(rates) != set(models.values()):
        raise ValueError("PRICES")
    prices = []
    for entry in rates.values():
        if set(entry) != {"input", "cached", "output"}:
            raise ValueError("RATES")
        for value in entry.values():
            if not isinstance(value, str) or not re.fullmatch(r"\d{1,6}(?:\.\d{1,12})?", value):
                raise ValueError("PRICE")
            prices.append(Decimal(value))
    return max(prices) * Decimal("0.024")


def identity(attempts, profile, models):
    roles = [a["role"] for a in attempts]
    if not re.fullmatch(r"plan extract(?: extract)? repair review(?: review)?", " ".join(roles)):
        return False
    for i, a in enumerate(attempts):
        retry = i == 2 and a["role"] == "extract"
        failed = i == 1 and roles[2] == "extract"
        if profile != "routed" and (failed or retry):
            return False
        route = ("light" if i == 1 else "strong") if profile == "routed" else profile
        model = models["review" if a["role"] == "review" else route]
        if (
            a["actual"] != model
            or a["requested"] != model
            or a["retry"] != int(retry)
            or a["status"] != ("failed" if failed else "ok")
        ):
            return False
    return True


def inspect_task(folder, key, profile, manifest):
    (root,) = folder.glob("ag_*")
    run = read(root / "manifest.json")
    attempts = read(root / "usage.json")["attempts"]
    events = list(map(json.loads, (root / "events.jsonl").read_text(encoding="utf-8").splitlines()))
    calls = [
        {k: v for k, v in e.items() if k not in ("time", "run_id", "event")}
        for e in events
        if e["event"] == "model"
    ]
    task = TASKS[key]
    files = {task["file"]: digest(task["body"].encode())}
    prices = manifest["sheet"]["models"]
    total = charge(attempts, prices)
    row = {
        "attempts": attempts,
        "cost_usd": str(total) if total is not None else None,
        "run_id": root.name,
        "status": "FAIL",
        "review": run.get("review"),
        "reason": run.get("reason") or "VALIDATION",
    }
    log = RunLog.reopen(root, events, run["origin"], run["snapshot_id"])
    same = (
        run["version"] == __version__
        and run["files"] == files
        and run["original"] == files
        and run["image"] == manifest["image"]
        and run["origin"] == "docker"
        and run["profile"] == profile
        and run["run_id"] == root.name
        and run["snapshot_id"] == digest(json.dumps(files, sort_keys=True).encode())
    )
    if (
        not same
        or calls != attempts
        or total is None
        or any(Decimal(a["cost_usd"]) != charge([a], prices) for a in attempts)
    ):
        row["cost_usd"] = None
        return row
    if not (
        run["status"] == "findings_found"
        and run["review"] == "pass"
        and run["source_verified"]
        and run["containers_cleaned"]
        and verify_evidence(log)
        and identity(attempts, profile, manifest["models"])
    ):
        return row
    decision = ReviewResult.model_validate(read(root / "review.json"))
    expected = f"{task['file']}:{task['line']}:"
    refs = {s.split(" · ")[0] for s in run["findings"] if (" · " + expected) in s}
    if (
        decision.verdict == "pass"
        and refs
        and refs <= set(decision.evidence_refs)
        and set(decision.evidence_refs) == set(read(root / "task.json")["evidence_refs"])
        and all(
            re.fullmatch(r"evidence/\d{3}\.json", ref)
            and any(line.startswith(expected) for line in read(root / ref)["output"].splitlines())
            for ref in refs
        )
    ):
        row["status"] = "PASS"
        row["reason"] = ""
    return row


def verify(report):
    try:
        manifest = read(report / "manifest.json")
        if manifest.get("mode") != "live":
            return "BLOCKED"
        if (
            manifest["version"] != __version__
            or manifest["source_sha256"] != source_hash()
            or manifest["temperature"] != 0
            or manifest["max_tokens"] != 512
            or manifest["tasks_sha256"] != digest(FIX.read_bytes())
            or not re.fullmatch("sha256:[a-f0-9]{64}", manifest["image"])
        ):
            return "FAIL"
        quote(manifest["sheet"], manifest["models"])
        rows = list(map(json.loads, (report / "scores.jsonl").read_text(encoding="utf-8").splitlines()))
        if [(r["round"], r["id"], r["profile"]) for r in rows] != matrix():
            return "FAIL"
        seen = set()
        for r in rows:
            if r["status"] == "BLOCKED":
                return "BLOCKED"
            turn, key, profile = r["round"], r["id"], r["profile"]
            observed = inspect_task(report / f"{turn}-{key}-{profile}", key, profile, manifest)
            if (
                observed["run_id"] in seen
                or observed["status"] != "PASS"
                or any(r[k] != v for k, v in observed.items())
            ):
                return "FAIL"
            seen.add(observed["run_id"])
        return "PASS"
    except (ValueError, TypeError, KeyError, OSError, ArithmeticError, AttributeError):
        return "FAIL"


def execute(out, turn, key, profile, manifest):
    source = out / "fixtures" / key
    task = TASKS[key]
    if not re.fullmatch(r"[a-z]+\.(?:log|py)", task["file"]):
        raise ValueError("FIXTURE")
    if not source.exists():
        source.mkdir(parents=True)
        (source / task["file"]).write_bytes(task["body"].encode())
    folder = out / f"{turn}-{key}-{profile}"
    start = time.monotonic()
    result = cli.main(["audit", str(source), "--out", str(folder), "--profile", profile])
    for _ in range(3):
        if result != 6:
            break
        (run,) = folder.glob("ag_*")
        result = cli.main(["resume", run.name, "--out", str(folder)])
    ms = round(1000 * (time.monotonic() - start), 3)
    if result == 4:
        return {"status": "BLOCKED", "reason": "DOCKER"}
    row = inspect_task(folder, key, profile, manifest)
    if result != 1:
        row["status"] = "FAIL"
        row["reason"] = f"EXIT_{result}"
    return {**row, "ms": ms}


def run(args, out, manifest):
    manifest.update(
        mode="live" if args.live else "plan",
        tasks_sha256=digest(FIX.read_bytes()),
        temperature=0,
        max_tokens=512,
    )
    rows = []
    reason = "PLAN_ONLY"
    rates = {}
    spent = Decimal(0)
    if args.live:
        reason = "CONFIG"
        try:
            models = {
                k: os.getenv("AGENTGUARD_" + k.upper() + "_MODEL", "")
                for k in (*PROFILES[:2], "review")
            }
            sheet = read(args.prices)
            reserve = quote(sheet, models)
            ModelClient()
            rates = sheet["models"]
            manifest.update(
                estimated_max_usd=str(reserve * 54),
                models=models,
                sheet=sheet,
                image=os.getenv("AGENTGUARD_IMAGE", ""),
                budget_usd=str(args.budget_usd),
            )
            print("按任务令牌预算估计全量上限 USD", reserve * 54)
            reason = "DOCKER" if cli.main(["doctor"]) else ""
        except (ModelFailure, ValueError, OSError, KeyError, TypeError, AttributeError):
            reason = "CONFIG"
    with patch.dict(os.environ, {"AGENTGUARD_PRICES_JSON": json.dumps(rates)}):
        for turn, key, profile in matrix():
            if not reason and spent + reserve > args.budget_usd:
                reason = "BUDGET"
            row = {"round": turn, "id": key, "profile": profile, "status": "BLOCKED", "reason": reason}
            if not reason:
                started = time.monotonic()
                try:
                    row.update(execute(out, turn, key, profile, manifest))
                except (OSError, ValueError, ArithmeticError, KeyError, TypeError, AttributeError):
                    row.update(
                        status="FAIL",
                        ms=round(1000 * (time.monotonic() - started), 3),
                        attempts=[],
                        cost_usd=None,
                        reason="INVALID_RECORD",
                    )
                if row.get("cost_usd") is None:
                    reason = (
                        row["reason"]
                        if row["reason"] in {"DOCKER", "INVALID_RECORD"}
                        else "UNKNOWN_COST"
                    )
                else:
                    spent += Decimal(row["cost_usd"])
            rows.append(row)
    summary = {
        "complete": all(r["status"] == "PASS" for r in rows),
        "stop": reason,
        "profiles": summarize(rows),
    }
    table = [
        "# 路由对照",
        "",
        f"模式 {manifest['mode']} · 计划 54 · 停止原因 {reason or '无'}",
        "",
        "|策略|已执行|成功|失败|成功 P50 ms|成功 P95 ms|总 USD|审计 USD|每成功 USD|节省 %|",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, v in summary["profiles"].items():
        cells = [
            name,
            v["executed"],
            v["success"],
            v["failures"],
            *v["successful"].values(),
            v["total_usd"],
            v["review_usd"],
            v["per_success_usd"],
            v["savings_pct"],
        ]
        table.append("|" + "|".join("—" if value is None else str(value) for value in cells) + "|")
    return rows, summary, table, args.live and not summary["complete"]
