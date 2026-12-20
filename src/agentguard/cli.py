import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from agentguard import __version__, handoff
from agentguard.config import load_policy, policy_path
from agentguard.context import Progress
from agentguard.harness.budget import RunBudget
from agentguard.harness.runner import run
from agentguard.harness.state import RunState
from agentguard.hooks.engine import Gateway
from agentguard.models.client import ModelFailure
from agentguard.models.router import Router
from agentguard.models.usage import Usage
from agentguard.report import write_report
from agentguard.review import review
from agentguard.sandbox.docker_runner import DockerRunner, Unavailable, connect
from agentguard.sandbox.snapshot import UnsafeInput, build, root_dir
from agentguard.skills import activate
from agentguard.tracing.events import RunLog


def audit(args, client, image):
    base = args.out.resolve()
    resume = args.action == "resume"
    saved = None
    if resume:
        log, saved = handoff.load(base, args.run_id)
        args.path = Path(saved["source"])
        args.profile = saved["profile"]
        args.context_bytes = saved["context_bytes"]
    source = root_dir(args.path)
    if base.is_relative_to(source):
        raise UnsafeInput("OUTPUT_INSIDE_SOURCE")
    budget = RunBudget()
    state = RunState()
    work = Progress()
    if not resume:
        log = RunLog(base)
        log.emit("start", profile=args.profile)
    manifest = {
        "version": __version__,
        "profile": args.profile,
        "image": image,
        "policy_version": 1,
        "context_bytes": args.context_bytes,
    }
    usage = Usage()
    active = not resume
    with TemporaryDirectory(prefix="agentguard-") as folder:
        snapshot = executor = None
        try:
            allowed = load_policy()
            router = Router(args.profile, log, budget)
            usage = router.usage
            snapshot = build(source, Path(folder) / "snapshot")
            loaded, instructions = activate(snapshot.files)
            manifest.update(
                files=snapshot.files,
                original=snapshot.original,
                skipped=snapshot.skipped,
                allowed=sorted(allowed),
                skills=loaded,
                policy_hash=hashlib.sha256(policy_path().read_bytes()).hexdigest(),
            )
            executor = DockerRunner(client, image, snapshot, log.run_id)
            origin = "docker" if getattr(executor, "origin", None) == "docker" else "simulation"
            snapshot_id = hashlib.sha256(
                json.dumps(snapshot.files, sort_keys=True).encode()
            ).hexdigest()
            if saved:
                if (
                    origin != saved["origin"]
                    or image != saved["image"]
                    or snapshot_id != saved["snapshot_id"]
                    or hashlib.sha256(handoff.canonical(snapshot.original)).hexdigest()
                    != saved["source_hash"]
                    or saved["policy_hash"] != manifest["policy_hash"]
                    or saved["skills"] != loaded
                ):
                    raise UnsafeInput("RESUME_CONTEXT_CHANGED")
                state = RunState(**saved["state"])
                state.status = "running"
                state.source_verified = state.containers_cleaned = False
                work = Progress(**saved["progress"])
                budget.steps = saved["steps"]
                budget.deadline -= 180 - saved["remaining"]
                budget.breaker.streak = saved["streak"]
                router.switched = saved["switched"]
                usage.calls = saved["usage"].copy()
                handoff.claim(log, saved)
                active = True
                log.emit("resume", cursor=work.cursor, number=work.handoffs)
            log.origin = origin
            log.snapshot_id = snapshot_id
            gateway = Gateway(budget, executor, snapshot.files, allowed, log)
            run(
                gateway,
                router,
                state,
                progress=work,
                context_bytes=args.context_bytes,
                skills=(loaded, instructions),
            )
            review(log, state, router)
        except UnsafeInput as exc:
            if not active:
                raise
            state.status, state.reason = "denied", str(exc)
        except ModelFailure as exc:
            state.status, state.reason = "incomplete", str(exc)
        except Exception as exc:  # noqa: BLE001 - CLI 边界只记录类型
            state.status, state.reason = "incomplete", type(exc).__name__
        finally:
            if active:
                if executor:
                    state.containers_cleaned = executor.sweep()
                    if not state.containers_cleaned:
                        state.status, state.reason = "incomplete", "CLEANUP_FAILED"
                if snapshot:
                    try:
                        snapshot.verify()
                        state.source_verified = True
                    except (ValueError, OSError):
                        state.status, state.reason = "incomplete", "INPUT_CHANGED"
                if state.status == "incomplete":
                    state.review = "not_reviewed"
                write_report(log, state, budget, usage, manifest)
                if state.status == "paused":
                    handoff.save(log, source, manifest, state, work, budget, router)
    print(
        state.status,
        state.reason,
        log.path / ("HANDOFF.md" if state.status == "paused" else "report.md"),
    )
    return {"completed": 0, "findings_found": 1, "denied": 3, "paused": 6}.get(state.status, 5)


def context_limit(value):
    size = int(value)
    if not 1024 <= size <= 1048576:
        raise argparse.ArgumentTypeError("上下文字节数应在 1024 到 1048576 之间")
    return size


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="agentguard", description="在固定 Linux 容器内巡检源码快照或日志"
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("doctor", help="检查本机 Docker 和已固定的运行镜像")
    check = commands.add_parser("audit", help="只读巡检，默认不调用外部模型")
    check.add_argument("path", type=Path)
    check.add_argument("--profile", choices=["offline", "strong", "light", "routed"], default="offline")
    check.add_argument("--out", type=Path, default=Path("runs"))
    check.add_argument(
        "--context-bytes", type=context_limit, default=12288, help="工具上下文 UTF-8 字节预算"
    )
    resume = commands.add_parser("resume", help="恢复一次已签名交接的运行")
    resume.add_argument("run_id")
    resume.add_argument("--out", type=Path, default=Path("runs"))
    args = parser.parse_args(argv)
    image = os.getenv("AGENTGUARD_IMAGE", "")
    try:
        # 先验证隔离环境，缺失时不读取输入、不建运行目录。
        client = connect(image)
    except Unavailable as exc:
        print(str(exc), file=sys.stderr)
        return 4
    try:
        if args.action == "doctor":
            print("DOCKER_READY", image)
            return 0
        return audit(args, client, image)
    except UnsafeInput as exc:
        print(str(exc), file=sys.stderr)
        return 3
    except OSError as exc:
        print(type(exc).__name__, file=sys.stderr)
        return 5
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
