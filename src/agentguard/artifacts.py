"""有界、先脱敏再落盘。上下文只接收文本预览与相对引用。"""

import re
from hashlib import sha256

from agentguard.sandbox.snapshot import checked
from agentguard.tools.files import redact

INLINE = 2048
MAX_ITEM = 5 * 1024**2
MAX_RUN = 20 * 1024**2


def clip(text, limit):
    return text.encode("utf-8")[: max(0, limit)].decode("utf-8", "ignore")


def preview(text, limit=1024):
    if len(text.encode()) <= limit:
        return text
    important = []
    for line in text.splitlines():
        if re.search(
            r"error|exception|traceback|assert|^ *File |failed|异常|错误", line, re.IGNORECASE
        ):
            important.append(clip(line, 240))
            if len(important) >= 8:
                break
    lines = text.splitlines()
    parts = list(dict.fromkeys([*important, clip(lines[0], 160), clip(lines[-1], 160)]))
    return clip("\n".join(parts), limit)


def reduce_output(log, step, result):
    text = redact(result.output)
    size = len(text.encode())
    if size <= INLINE:
        result.output = text
        return None
    folder = log.path / "artifacts"
    folder.mkdir(exist_ok=True, mode=0o700)
    checked(folder)
    used = sum(checked(p).st_size for p in folder.iterdir())
    kept = clip(text, min(MAX_ITEM, MAX_RUN - used))
    data = kept.encode()
    ref = f"artifacts/{step:03d}.txt"
    with (log.path / ref).open("xb") as stream:
        stream.write(data)
    meta = {
        "ref": ref,
        "bytes": size,
        "retained_bytes": len(data),
        "sha256": sha256(data).hexdigest(),
        "truncated": size != len(data) or result.truncated,
    }
    result.output = preview(kept)
    result.truncated = meta["truncated"]
    log.emit("offload", step=step, **meta)
    return meta


def valid_artifact(root, step, meta):
    if meta is None:
        return True
    expected = f"artifacts/{step:03d}.txt"
    if not isinstance(meta, dict) or meta.get("ref") != expected:
        return False
    checked(root / "artifacts")
    path = root / expected
    size = checked(path).st_size
    return (
        size <= MAX_ITEM
        and size == meta["retained_bytes"]
        and sha256(path.read_bytes()).hexdigest() == meta["sha256"]
    )
