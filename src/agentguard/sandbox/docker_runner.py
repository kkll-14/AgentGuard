"""只连接本机 Linux Docker。命令固定，由镜像入口处理结构化参数。"""

import logging
import os
import re
import time
from threading import Event, Thread

from docker.types import LogConfig, Mount

import docker
from agentguard.schemas import ToolResult
from agentguard.tools.registry import worker_args

from . import limits

ENGINE_ERRORS = (docker.errors.DockerException, OSError, ValueError, KeyError, RuntimeError)
logger = logging.getLogger(__name__)


class Unavailable(RuntimeError):
    pass


def connect(image):
    # 避免使用 Docker 上下文中的远程地址、证书和自动拉取。
    endpoint = "npipe:////./pipe/docker_engine" if os.name == "nt" else "unix:///var/run/docker.sock"
    try:
        client = docker.DockerClient(base_url=endpoint, timeout=4)
    except ENGINE_ERRORS:
        raise Unavailable("DOCKER_UNAVAILABLE") from None
    try:
        if client.info().get("OSType") != "linux":
            raise Unavailable("LINUX_ENGINE_REQUIRED")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
            raise Unavailable("IMAGE_ID_REQUIRED")
        inspected = client.images.get(image)
        if inspected.id != image or inspected.attrs["Config"].get("Volumes"):
            raise Unavailable("IMAGE_REJECTED")
        return client
    except ENGINE_ERRORS as exc:
        client.close()
        if isinstance(exc, Unavailable):
            raise
        raise Unavailable("IMAGE_OR_ENGINE_UNAVAILABLE") from None


def options(snapshot, run_id):
    return {
        "entrypoint": ["python", "-I", "-B", "-u", "/opt/agentguard/worker.py"],
        "network_mode": "none",
        "read_only": True,
        "user": "65534:65534",
        "working_dir": "/src",
        "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges:true"],
        "privileged": False,
        "nano_cpus": limits.CPU,
        "mem_limit": limits.MEMORY,
        "memswap_limit": limits.MEMORY,
        "pids_limit": limits.PIDS,
        "tmpfs": {"/tmp": "rw,noexec,nosuid,nodev,size=32m,mode=1777"},
        "mounts": [Mount(target="/src", source=str(snapshot.path), type="bind", read_only=True)],
        "labels": {"agentguard.run": run_id},
        "detach": True,
        "auto_remove": False,
        "tty": False,
        "log_config": LogConfig(type="json-file", config={"max-size": "1m", "max-file": "1"}),
    }


def fault(code):
    return ToolResult(status="fault", code=code)


def collect(container, request, deadline):
    data = bytearray()
    ended = Event()
    errors = []

    def read():
        stream = None
        try:
            stream = container.logs(stdout=True, stderr=True, stream=True, follow=True)
            for chunk in stream:
                room = limits.OUTPUT - len(data)
                data.extend(chunk[:room])
                if len(chunk) > room:
                    errors.append("OUTPUT_LIMIT")
                    break
        except ENGINE_ERRORS:
            errors.append("LOG_FAILED")
        finally:
            ended.set()
            if hasattr(stream, "close"):
                try:
                    stream.close()
                except ENGINE_ERRORS as exc:
                    logger.debug("关闭日志流失败 %s", type(exc).__name__)

    reader = Thread(target=read, daemon=True)
    reader.start()
    while not ended.wait(0.05):
        if time.monotonic() >= deadline:
            return fault("TIMEOUT")
    reader.join(timeout=0.2)
    if errors:
        result = fault(errors[0])
        result.truncated = errors[0] == "OUTPUT_LIMIT"
        result.output_bytes = len(data)
        return result
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        return fault("TIMEOUT")
    try:
        exit_code = container.wait(timeout=seconds)["StatusCode"]
        container.reload()
    except ENGINE_ERRORS:
        return fault("TIMEOUT" if time.monotonic() >= deadline else "WAIT_FAILED")
    if time.monotonic() > deadline:
        return fault("TIMEOUT")
    if container.attrs["State"].get("OOMKilled"):
        return fault("MEMORY_LIMIT")
    text = data.decode("utf-8", "replace")
    status, code = "fault", "TOOL_FAILED"
    if request.tool == "run_tests":
        if exit_code == 1 and "AGENTGUARD:ASSERTION_FAILURE" in text:
            status, code = "tests", "ASSERTION_FAILED"
        elif exit_code == 0 and "AGENTGUARD:TESTS_OK" in text:
            status, code = "ok", "TESTS_PASSED"
    elif exit_code == 0:
        status, code = "ok", "OK"
    return ToolResult(
        status=status, code=code, output=text, exit_code=exit_code, output_bytes=len(data)
    )


def cleanup(container):
    try:
        container.kill()
    except ENGINE_ERRORS as exc:
        logger.debug("清理期间容器已停止或引擎不可用 %s", type(exc).__name__)
    try:
        container.wait(timeout=2)
    except ENGINE_ERRORS as exc:
        logger.debug("清理期间容器已停止或引擎不可用 %s", type(exc).__name__)
    try:
        container.remove(force=True, v=True)
    except docker.errors.NotFound:
        return True
    except ENGINE_ERRORS:
        return False
    return True


class DockerRunner:
    origin = "docker"

    def __init__(self, client, image, snapshot, run_id):
        self.client, self.image, self.snapshot, self.run_id = client, image, snapshot, run_id

    def execute(self, request, seconds):
        deadline = time.monotonic() + min(limits.SECONDS, seconds)
        container = None
        result = fault("DOCKER_EXEC_FAILED")
        try:
            container = self.client.containers.create(
                self.image, command=worker_args(request), **options(self.snapshot, self.run_id)
            )
            if time.monotonic() < deadline:
                container.start()
                result = collect(container, request, deadline)
            else:
                result = fault("TIMEOUT")
        except ENGINE_ERRORS:
            result = fault("DOCKER_EXEC_FAILED")
        finally:
            if container is not None:
                if not cleanup(container):
                    result = fault("CLEANUP_FAILED")
                    result.cleaned = False
                else:
                    result.cleaned = True
        return result

    def sweep(self):
        """只回收本轮带随机运行标识的遗留容器。"""
        filters = {"label": f"agentguard.run={self.run_id}"}
        try:
            for item in self.client.containers.list(all=True, filters=filters):
                cleanup(item)
            return not self.client.containers.list(all=True, filters=filters)
        except ENGINE_ERRORS:
            return False
