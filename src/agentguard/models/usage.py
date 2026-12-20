from dataclasses import dataclass, field
from decimal import Decimal, localcontext


@dataclass
class Usage:
    calls: list[dict] = field(default_factory=list)
    max_calls: int = 6
    max_tokens: int = 24000

    @property
    def spent(self):
        return sum(c["charged_tokens"] for c in self.calls)

    @property
    def cost(self):
        if not self.calls or any(x.get("cost_usd") is None for x in self.calls):
            return None
        with localcontext() as ctx:
            ctx.prec = 340
            return str(sum(Decimal(x["cost_usd"]) for x in self.calls))

    def summary(self):
        return {
            "attempts": self.calls,
            "budget_tokens": self.max_tokens,
            "charged_tokens": self.spent,
            "cost_usd": self.cost,
        }
