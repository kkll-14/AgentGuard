"""只编码本地生成的枚举、计数和配置过的型号。"""

import json
import os
import re
import secrets
from datetime import datetime

from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.proto.trace.v1.trace_pb2 import Span, Status

EVENTS = {
    "start",
    "resume",
    "skill",
    "pre_tool_use",
    "post_tool_use",
    "model",
    "offload",
    "compaction",
    "handoff",
    "review",
    "finish",
}
METRICS = {
    "step",
    "steps",
    "duration_ms",
    "exit_code",
    "output_bytes",
    "truncated",
    "cleaned",
    "bytes",
    "retained_bytes",
    "bytes_before",
    "bytes_after",
    "cursor",
    "pending",
    "number",
    "attempt",
    "input_tokens",
    "output_tokens",
    "cache_tokens",
    "retry",
    "source_verified",
    "containers_cleaned",
}
LABELS = {
    "profile": "strong light routed offline",
    "tool": "unknown list_files search_text read_file run_tests",
    "role": "plan extract repair review",
    "route": "strong light",
    "status": "ok tests fault denied failed completed findings_found incomplete paused",
    "verdict": "pass revise insufficient_evidence not_reviewed",
    "name": "security dependencies unit-test",
    "origin": "docker simulation",
}


def attr(span, key, value):
    item = span.attributes.add(key=key).value
    if type(value) is bool:
        item.bool_value = value
    elif type(value) is int:
        item.int_value = value
    elif type(value) is float:
        item.double_value = value
    else:
        item.string_value = value


def encode(events):
    run_id = events[0]["run_id"]
    if not re.fullmatch("ag_[0-9a-f]{32}", run_id) or any(e["run_id"] != run_id for e in events):
        raise ValueError("RUN_ID")
    packet = ExportTraceServiceRequest()
    resource = packet.resource_spans.add()
    attr(resource.resource, "service.name", "agentguard")
    group = resource.scope_spans.add()
    group.scope.name = "agentguard"
    trace_id = secrets.token_bytes(16)

    def epoch(e):
        return int(datetime.fromisoformat(e["time"]).timestamp() * 1e9)

    begin = epoch(events[0])
    root = group.spans.add(
        name="agentguard." + ("resume" if events[0]["event"] == "resume" else "audit"),
        trace_id=trace_id,
        span_id=secrets.token_bytes(8),
        kind=Span.SPAN_KIND_INTERNAL,
        start_time_unix_nano=begin,
        end_time_unix_nano=max(begin + 1, epoch(events[-1])),
    )
    attr(root, "session.id", run_id)
    attr(root, "langfuse.session.id", run_id)
    models = {os.getenv("AGENTGUARD_" + key + "_MODEL") for key in ("STRONG", "LIGHT", "REVIEW")}
    for event in events:
        name = event["event"]
        if name not in EVENTS:
            continue
        end = max(begin + 1, min(root.end_time_unix_nano, epoch(event)))
        span = group.spans.add(
            name=name,
            trace_id=trace_id,
            span_id=secrets.token_bytes(8),
            parent_span_id=root.span_id,
            start_time_unix_nano=max(begin, end - max(1, int(event.get("duration_ms", 0) * 1e6))),
            end_time_unix_nano=end,
            kind=Span.SPAN_KIND_INTERNAL,
        )
        attr(span, "session.id", run_id)
        for key, value in event.items():
            if (
                key in METRICS
                and type(value) in (float, int, bool)
                or key in LABELS
                and value in LABELS[key].split()
                or (
                    key in ("code", "decision")
                    and isinstance(value, str)
                    and re.fullmatch("[A-Z_]{2,40}", value)
                )
            ):
                attr(span, "ag." + key, value)
        if event.get("status") in {"fault", "failed", "incomplete"}:
            span.status.code = Status.STATUS_CODE_ERROR
            if name == "finish":
                root.status.code = Status.STATUS_CODE_ERROR
        if name == "model":
            attr(span, "langfuse.observation.type", "generation")
            for key, tag in [
                ("requested", "gen_ai.request.model"),
                ("actual", "gen_ai.response.model"),
            ]:
                model = event.get(key)
                if model and model in models and re.fullmatch(r"[a-zA-Z0-9./_:\[\]-]{1,96}", model):
                    attr(span, tag, model)
            for key in ("input_tokens", "output_tokens"):
                if type(event.get(key)) is int:
                    attr(span, "gen_ai.usage." + key, event[key])
            amount = event.get("cost_usd")
            if amount is not None:
                attr(span, "langfuse.observation.cost_details", json.dumps({"total": float(amount)}))
    return packet.SerializeToString()
