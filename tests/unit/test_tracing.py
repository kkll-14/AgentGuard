from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Event, Thread

import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)

from agentguard.tracing import exporter
from agentguard.tracing.events import RunLog


@pytest.fixture
def enabled(monkeypatch):
    for k, v in {
        "ENABLED": "true",
        "BASE_URL": "http://127.0.0.1:3000",
        "PUBLIC_KEY": "pk",
        "SECRET_KEY": "private-test",
    }.items():
        monkeypatch.setenv("AGENTGUARD_LANGFUSE_" + k, v)
    monkeypatch.setenv("AGENTGUARD_STRONG_MODEL", "test-model")
    yield
    assert exporter.flush(3)


def test_delivery_and_resume(enabled, tmp_path, monkeypatch):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            seen.append((self.path, self.headers.get("Authorization"), raw))
            self.send_response(200)
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        monkeypatch.setenv("AGENTGUARD_LANGFUSE_BASE_URL", f"http://127.0.0.1:{server.server_port}")
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            log = RunLog(tmp_path)
            log.origin = "docker"
            log.emit("start", profile="strong")
            log.emit("private", note="CANARY")
            log.emit(
                "model",
                input_tokens=5,
                output_tokens=6,
                cache_tokens=1,
                cost_usd="0.02",
                actual="test-model",
                requested="CANARY",
                duration_ms=5,
                reason="CANARY",
            )
            log.emit(
                "post_tool_use",
                step=1,
                tool="read_file",
                output="CANARY",
                evidence_ref="CANARY",
                cleaned=True,
                exit_code=0,
            )
            log.emit("finish", status="paused")
            assert exporter.flush()
            resumed = RunLog.reopen(log.path, log.history.copy(), "docker", "")
            resumed.emit("resume", cursor=1)
            resumed.emit("finish", status="completed")
            assert exporter.flush()
        finally:
            server.shutdown()
            worker.join(2)
    assert len(seen) == 2
    roots = []
    for (url, auth, raw), events in zip(
        seen, [["start", "model", "post_tool_use", "finish"], ["resume", "finish"]], strict=True
    ):
        assert url == "/api/public/otel/v1/traces" and auth.startswith("Basic ")
        assert b"CANARY" not in raw and b"private-test" not in raw
        spans = ExportTraceServiceRequest.FromString(raw).resource_spans[0].scope_spans[0].spans
        root = spans[0]
        roots.append(root.trace_id)
        assert log.run_id.encode() in raw
        assert [s.name for s in spans[1:]] == events
        assert all(s.parent_span_id == root.span_id and s.trace_id == root.trace_id for s in spans[1:])
    assert roots[0] != roots[1] and b"gen_ai.usage.input_tokens" in seen[0][2]


def test_backpressure(enabled, tmp_path, monkeypatch, caplog):
    stop = Event()

    def broken(target, body):
        stop.wait(3)
        raise OSError("private-test")

    monkeypatch.setattr(exporter, "send", broken)
    log = RunLog(tmp_path)
    log.emit("start")
    try:
        assert all(exporter.enqueue(log.history) for _ in range(4))
        assert not exporter.enqueue(log.history)
        assert not exporter.flush(0)
    finally:
        stop.set()
    assert exporter.flush()
    assert "private-test" not in caplog.text
    assert "OTLP_EXPORT_FAILED" in caplog.text and "OTLP_QUEUE_FULL" in caplog.text


def test_fail_closed(enabled, tmp_path, monkeypatch):
    log = RunLog(tmp_path)
    log.origin = "docker"
    monkeypatch.setenv("AGENTGUARD_LANGFUSE_BASE_URL", "http://example.org")
    log.emit("finish", status="completed")
    assert (log.path / "events.jsonl").is_file()
    assert not exporter.enqueue(log.history)
    monkeypatch.setenv("AGENTGUARD_LANGFUSE_ENABLED", "false")
    assert exporter.config() is None


def test_partial_rejection(monkeypatch):
    from contextlib import contextmanager

    import httpx

    result = ExportTraceServiceResponse()
    result.partial_success.rejected_spans = 1

    @contextmanager
    def response(*args, **kwargs):
        yield httpx.Response(200, content=result.SerializeToString())

    monkeypatch.setattr(httpx, "stream", response)
    with pytest.raises(ValueError, match="partial"):
        exporter.send(("http://127.0.0.1", ("a", "b")), b"example")


def test_export_receipts():
    import httpx
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceResponse

    from agentguard.tracing.exporter import validate_receipt

    name = "otel-ingestion-job"
    job = {
        "name": name,
        "data": {"id": "synthetic", "name": name, "payload": {"authCheck": {"validKey": True}}},
    }
    accepted = httpx.Response(
        200, json=job, headers={"Content-Type": "application/json; charset=utf-8"}
    )
    validate_receipt(accepted)
    validate_receipt(
        httpx.Response(200, content=b"", headers={"Content-Type": "application/x-protobuf"})
    )
    declined = ExportTraceServiceResponse()
    declined.partial_success.rejected_spans = 1
    invalid = [
        httpx.Response(500, json=job),
        httpx.Response(204),
        httpx.Response(200, json={"success": True}),
        httpx.Response(200, json={"name": name, "data": None}),
        httpx.Response(200, json={**job, "error": "private"}),
        httpx.Response(200, json={**job, "data": {**job["data"], "id": ""}}),
        httpx.Response(
            200, json={**job, "data": {**job["data"], "payload": {"authCheck": {"validKey": False}}}}
        ),
        httpx.Response(200, json={**job, "partialSuccess": {"rejectedSpans": 1}}),
        httpx.Response(200, content=b"invalid", headers={"Content-Type": "application/json"}),
        httpx.Response(200, content=b"<html>", headers={"Content-Type": "text/html"}),
        httpx.Response(200, content=b"x" * 16385),
        httpx.Response(200, content=b"\xff"),
        httpx.Response(200, content=declined.SerializeToString()),
    ]
    for reply in invalid:
        with pytest.raises(ValueError):
            validate_receipt(reply)
