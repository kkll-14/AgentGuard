"""仅导出白名单 OTLP 事件。队列有界，关闭进程时有限等待。"""

import atexit
import json
import logging
import os
import threading
import time
from urllib.parse import urlsplit

import httpx
from google.protobuf.message import DecodeError
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceResponse

from .spans import encode

LOG = logging.getLogger(__name__)
_slots = threading.BoundedSemaphore(4)
_pending = set()
_lock = threading.Lock()


def config():
    enabled, base, key, secret = (
        os.getenv("AGENTGUARD_LANGFUSE_" + k, "")
        for k in ("ENABLED", "BASE_URL", "PUBLIC_KEY", "SECRET_KEY")
    )
    if enabled.lower() != "true":
        return None
    url = urlsplit(base)
    if (
        not key
        or not secret
        or not url.hostname
        or url.username is not None
        or url.query
        or url.fragment
        or url.path.strip("/")
        or not (
            url.scheme == "https"
            or (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"})
        )
    ):
        raise ValueError("invalid config")
    return base.rstrip("/") + "/api/public/otel/v1/traces", (key, secret)


def send(target, body):
    url, auth = target
    with httpx.stream(
        "POST",
        url,
        auth=auth,
        content=body,
        headers={"Content-Type": "application/x-protobuf"},
        trust_env=False,
        follow_redirects=False,
        timeout=1.5,
    ) as response:
        validate_receipt(response)


def validate_receipt(response: httpx.Response) -> None:
    """仅确认导出请求已受理。追踪最终入库另行读回验证。"""
    if response.status_code != 200:
        raise ValueError("OTLP status")
    raw = bytearray()
    for chunk in response.iter_bytes(chunk_size=4096):
        if len(raw) + len(chunk) > 16384:
            raise ValueError("OTLP response too large")
        raw.extend(chunk)

    mime = response.headers.get("content-type", "").partition(";")[0].strip().lower()
    if mime == "application/json":
        # Langfuse v4 返回队列任务，可能含内部标识与认证信息，禁止打印响应体。
        job = json.loads(raw)
        name = "otel-ingestion-job"
        if not isinstance(job, dict) or job.get("name") != name:
            raise ValueError("unknown ingestion receipt")
        data = job.get("data")
        if not isinstance(data, dict) or data.get("name") != name:
            raise ValueError("invalid ingestion job")
        payload = data.get("payload")
        auth = payload.get("authCheck") if isinstance(payload, dict) else None
        if (
            not isinstance(data.get("id"), str)
            or not data["id"].strip()
            or not isinstance(auth, dict)
            or auth.get("validKey") is not True
            or any(k in job or k in data for k in ("error", "partialSuccess", "partial_success"))
            or job.get("failedReason")
        ):
            raise ValueError("ingestion not acknowledged")
        return

    if mime not in ("", "application/x-protobuf", "application/protobuf"):
        raise ValueError("unexpected OTLP content type")
    try:
        reply = ExportTraceServiceResponse.FromString(bytes(raw))
    except DecodeError:
        raise ValueError("invalid OTLP response") from None
    if raw and not reply.HasField("partial_success"):
        raise ValueError("unknown OTLP response")
    if reply.partial_success.rejected_spans or reply.partial_success.error_message:
        raise ValueError("partial success")


def _job(target, body):
    try:
        send(target, body)
    except Exception:  # noqa: BLE001 - 遥测失败不得阻断审计
        LOG.warning("OTLP_EXPORT_FAILED")
    finally:
        with _lock:
            _pending.discard(threading.current_thread())
            _slots.release()


def enqueue(events):
    try:
        target = config()
        if not target:
            return False
        if not _slots.acquire(blocking=False):
            LOG.warning("OTLP_QUEUE_FULL")
            return False
        worker = None
        try:
            worker = threading.Thread(target=_job, args=(target, encode(events)), daemon=True)
            with _lock:
                _pending.add(worker)
                worker.start()
            return True
        except Exception:
            with _lock:
                _pending.discard(worker)
                _slots.release()
            raise
    except Exception:  # noqa: BLE001 - 遥测失败不得阻断审计
        LOG.warning("OTLP_UNAVAILABLE")
        return False


@atexit.register
def flush(timeout=2.0):
    deadline = time.monotonic() + timeout
    with _lock:
        pending = list(_pending)
    for worker in pending:
        worker.join(max(0, deadline - time.monotonic()))
    return all(not worker.is_alive() for worker in pending)
