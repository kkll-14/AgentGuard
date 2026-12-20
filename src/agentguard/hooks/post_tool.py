from hashlib import sha256

from agentguard.artifacts import reduce_output


def record(log, step, tool, result, duration):
    artifact = reduce_output(log, step, result)
    reference = f"evidence/{step:03d}.json"
    body = {
        "step": step,
        "artifact": artifact,
        "tool": tool,
        "run_id": log.run_id,
        "origin": log.origin,
        "snapshot_id": log.snapshot_id,
        **result.model_dump(),
    }
    log.save(reference, body)
    digest = sha256((log.path / reference).read_bytes()).hexdigest()
    log.emit(
        "post_tool_use",
        step=step,
        tool=tool,
        status=result.status,
        code=result.code,
        exit_code=result.exit_code,
        duration_ms=duration,
        output_bytes=result.output_bytes,
        truncated=result.truncated,
        cleaned=result.cleaned,
        evidence_ref=reference,
        sha256=digest,
    )
