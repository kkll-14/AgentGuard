import hashlib
import json
from dataclasses import asdict
from html import escape

from agentguard.artifacts import valid_artifact
from agentguard.sandbox.snapshot import checked
from agentguard.tools.files import redact


def quote(value):
    # 以缩进代码块呈现不可信证据，不解释其中链接、HTML 或围栏。
    return "\n".join("    " + escape(line) for line in redact(value).splitlines())


def verify_evidence(log):
    try:
        return _verify(log)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False


def _verify(log):
    checked(log.path / "evidence")
    for event in log.history:
        if event["event"] != "post_tool_use":
            continue
        if (
            event["evidence_ref"] != f"evidence/{event['step']:03d}.json"
            or event["run_id"] != log.run_id
        ):
            return False
        path = log.path / event["evidence_ref"]
        if checked(path).st_size > 65536:
            return False
        if path.is_symlink() or not path.is_file():
            return False
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != event["sha256"]:
            return False
        item = json.loads(raw)
        if not valid_artifact(log.path, event["step"], item.get("artifact")):
            return False
        if (
            item.get("run_id") != log.run_id
            or item.get("origin") != log.origin
            or item.get("snapshot_id") != log.snapshot_id
        ):
            return False
        if any(item.get(k) != event[k] for k in ("step", "tool", "status", "code")):
            return False
    return True


def write_report(log, state, budget, usage, manifest):
    if not verify_evidence(log):
        state.review = "insufficient_evidence"
        state.status, state.reason = "incomplete", "EVIDENCE_MISMATCH"
        state.findings.clear()
        state.advice = ""
    manifest.update(origin=log.origin, snapshot_id=log.snapshot_id)
    origin = "实际 Docker 执行请求" if log.origin == "docker" else "模拟或未执行，不作为容器实测"

    log.emit(
        "finish",
        status=state.status,
        reason=state.reason,
        steps=budget.steps,
        origin=log.origin,
        source_verified=state.source_verified,
        containers_cleaned=state.containers_cleaned,
    )
    log.save(
        "manifest.json", {**manifest, "run_id": log.run_id, "steps": budget.steps, **asdict(state)}
    )
    log.save("usage.json", usage.summary())
    rows = [
        "# AgentGuard 巡检报告",
        "",
        f"运行编号 {log.run_id} · {origin}",
        f"快照 {log.snapshot_id or '无'}",
        f"镜像 {manifest.get('image') or '无'}",
        f"结果 {state.status}",
        f"停止原因 {state.reason or '无'}",
        f"工具请求 {budget.steps} 次",
        f"输入文件 {len(manifest.get('files', {}))} 个，跳过 {manifest.get('skipped', 0)} 项",
        f"测试 {state.test_status}",
        "源码哈希复核 " + ("一致" if state.source_verified else "未通过或未执行"),
        "容器清理复核 "
        + (
            ("无残留" if state.containers_cleaned else "未通过或未执行")
            if log.origin == "docker"
            else "未执行真实容器"
        ),
        f"独立审计 {state.review}。仅覆盖本轮核验的发现，修复建议未经执行验证。",
        "",
        "## 证据与发现",
        "",
    ]
    rows.extend(quote(item) for item in state.findings)
    if not state.findings:
        rows.append("未获取可报告的异常证据。")
    rows.extend(
        [
            "",
            "## 建议与复验",
            "",
            quote(state.advice or "证据不足，暂不建议修改源码。"),
            "",
            "## 工具审计",
            "",
            "|步骤|工具|结果|原因|证据|",
            "|---|---|---|---|---|",
        ]
    )
    for r in log.history:
        if r["event"] == "post_tool_use":
            rows.append(
                f"|{r['step']}|{r['tool']}|{r['status']}|{r['code']}|[查看]({r['evidence_ref']})|"
            )
    rows.extend(["", "## 上下文与独立审计", ""])
    for name, meta in manifest.get("skills", {}).items():
        rows.append(f"- 已加载 {name}，版本 {meta['version']}，正文摘要 {meta['sha256'][:12]}")
    for event in log.history:
        if event["event"] == "compaction":
            rows.append(f"- 上下文压缩从 {event['bytes_before']} 降至 {event['bytes_after']} 字节")
        elif event["event"] == "resume":
            rows.append(f"- 已恢复第 {event['number']} 次交接，跳过 {event['cursor']} 项已完成工具")
        elif event["event"] == "offload":
            rows.append(
                f"- [已脱敏的大输出]({event['ref']}) 保留 {event['retained_bytes']}/{event['bytes']} 字节"
            )
    for name, title in [
        ("HANDOFF.md", "交接单"),
        ("agent-card.json", "Agent Card"),
        ("task.json", "委托任务"),
        ("review.json", "审计判定"),
    ]:
        if (log.path / name).is_file():
            rows.append(f"- [{title}]({name})")
    (log.path / "report.md").write_text(
        "\n\n".join(v for v in rows[:13] if v) + "\n" + "\n".join(rows[13:]) + "\n", encoding="utf-8"
    )
