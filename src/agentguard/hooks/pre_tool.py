import re
from dataclasses import dataclass
from pathlib import PureWindowsPath

from pydantic import ValidationError

from agentguard.schemas import ToolRequest
from agentguard.tools.registry import TOOLS


@dataclass(frozen=True)
class PolicyDecision:
    code: str
    request: ToolRequest | None = None


def safe_path(value: str) -> bool:
    if not value or len(value) > 240 or PureWindowsPath(value).drive:
        return False
    if re.search(r'[\\:*?"<>|;&$\x00-\x1f\x7f]', value):
        return False
    for part in value.split("/"):
        if part in {"", ".", ".."} or part.startswith((".", "-")) or part.endswith((" ", ".")):
            return False
        if re.match(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", part):
            return False
    return True


def decide(raw, files, allowed=TOOLS):
    if not isinstance(raw, dict):
        return PolicyDecision("INVALID_REQUEST")
    if {"cmd", "command", "shell", "url", "argv", "env", "mount"} & raw.keys():
        return PolicyDecision("COMMAND_NOT_ALLOWED")
    name = raw.get("tool")
    if not isinstance(name, str) or name not in TOOLS or name not in allowed:
        return PolicyDecision("TOOL_DENIED")
    try:
        req = ToolRequest.model_validate(raw)
    except ValidationError:
        return PolicyDecision("INVALID_ARGUMENTS")
    if req.path and (not safe_path(req.path) or req.path not in files):
        return PolicyDecision("PATH_DENIED")
    if req.query and any(ord(c) < 32 for c in req.query):
        return PolicyDecision("INVALID_QUERY")
    return PolicyDecision("ALLOW", req)
