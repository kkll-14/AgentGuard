"""仅使用回环 HTTP 服务，验证序列化、路由和脱敏，不访问模型供应商。"""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest

from agentguard.harness.budget import RunBudget
from agentguard.models.client import ModelClient, ModelFailure
from agentguard.models.router import Router
from agentguard.tracing.events import RunLog


def test_compatible_http(tmp_path, monkeypatch):
    sent = []

    class Local(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["content-length"])))
            sent.append((self.path, request))
            payload = json.dumps(
                {
                    "model": request["model"],
                    "choices": [{"finish_reason": "stop", "message": {"content": "summary"}}],
                    "usage": {
                        "prompt_tokens": 10,
                        "completion_tokens": 2,
                        "prompt_tokens_details": {"cached_tokens": 4},
                    },
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with HTTPServer(("127.0.0.1", 0), Local) as server:
        monkeypatch.setenv("AGENTGUARD_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
        monkeypatch.setenv("AGENTGUARD_API_KEY", "fake-only")
        router = Router(
            "routed", RunLog(tmp_path), RunBudget(), names={"light": "light", "strong": "strong"}
        )
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            for role in ("plan", "extract", "repair"):
                assert router.ask(role, "task", "token=private-text") == "summary"
        finally:
            server.shutdown()
            worker.join(2)
    assert all(path == "/v1/chat/completions" for path, _ in sent)
    assert "private-text" not in str(sent)
    assert [body["model"] for _, body in sent] == ["strong", "light", "strong"]
    assert router.usage.spent == 36
    assert router.usage.calls[1]["cache_tokens"] == 4


def test_remote_plain_http_rejected(monkeypatch):
    monkeypatch.setenv("AGENTGUARD_BASE_URL", "http://invalid.example/v1")
    monkeypatch.setenv("AGENTGUARD_API_KEY", "fake-only")
    with pytest.raises(ModelFailure):
        ModelClient()
