import os
import time

import httpx

from agentguard.tools.files import redact

from .client import ModelClient, ModelFailure
from .pricing import configured_prices, cost_usd
from .usage import Usage


class Router:
    def __init__(self, profile, log, budget, client=None, names=None):
        self.profile, self.log, self.budget = profile, log, budget
        self.usage = Usage()
        self.prices = configured_prices()
        self.switched = False
        self.names = names or {
            k: os.getenv(f"AGENTGUARD_{k.upper()}_MODEL", "") for k in ("strong", "light")
        }
        self.client = client
        if profile != "offline":
            needed = {"strong", "light"} if profile == "routed" else {profile}
            if any(not self.names.get(k) for k in needed):
                raise ModelFailure("MISSING_MODEL")
            if (
                profile == "routed"
                and self.names["strong"].casefold() == self.names["light"].casefold()
            ):
                raise ModelFailure("IDENTICAL_MODELS")
            self.client = client or ModelClient()

    def ask(self, role, instruction, data):
        if self.profile == "offline":
            raise ModelFailure("OFFLINE")
        routes = [self.profile]
        if self.profile == "routed":
            routes = ["light", "strong"] if role == "extract" and not self.switched else ["strong"]
        payload = redact(data).encode()[:4096].decode(errors="ignore")
        reserve = len(instruction.encode()) + len(payload.encode()) + 768
        for retry, route in enumerate(routes):
            if (
                len(self.usage.calls) >= self.usage.max_calls
                or self.usage.spent + reserve > self.usage.max_tokens
                or self.budget.remaining < 0.1
            ):
                raise ModelFailure("MODEL_BUDGET")
            if retry:
                self.switched = True
            model = self.names[route]
            start = time.monotonic()
            row = {
                "role": role,
                "route": route,
                "requested": redact(model)[:96],
                "actual": None,
                "retry": retry,
                "input_tokens": None,
                "output_tokens": None,
                "charged_tokens": reserve,
                "cache_tokens": None,
                "status": "failed",
            }
            try:
                actual, answer, usage = self.client.complete(
                    model, instruction, payload, min(20, self.budget.remaining)
                )
                row["actual"] = redact(str(actual))[:96]
                if not isinstance(usage, dict):
                    raise ModelFailure("INVALID_USAGE")
                details = usage.get("prompt_tokens_details")
                if isinstance(details, dict) and type(details.get("cached_tokens")) is int:
                    row["cache_tokens"] = details["cached_tokens"]
                incoming, outgoing = usage.get("prompt_tokens"), usage.get("completion_tokens")
                if all(type(v) is int and v >= 0 for v in (incoming, outgoing)):
                    row.update(
                        input_tokens=incoming,
                        output_tokens=outgoing,
                        charged_tokens=incoming + outgoing,
                    )
                if actual != model or not isinstance(answer, str) or not answer.strip():
                    raise ModelFailure("MODEL_MISMATCH")
                if (
                    self.usage.spent + row["charged_tokens"] > self.usage.max_tokens
                    or not self.budget.remaining
                ):
                    raise ModelFailure("MODEL_BUDGET")
                row["status"] = "ok"
                return redact(answer)[:4096]
            except (
                httpx.HTTPError,
                RuntimeError,
                OSError,
                ValueError,
                TypeError,
                KeyError,
                IndexError,
            ) as exc:
                row["error_type"] = type(exc).__name__
            finally:
                row["duration_ms"] = round((time.monotonic() - start) * 1000, 2)
                amount = cost_usd(row, self.prices)
                row["cost_usd"] = str(amount) if amount is not None else None
                self.usage.calls.append(row)
                self.log.emit("model", **row)
        raise ModelFailure("MODEL_FAILED")
