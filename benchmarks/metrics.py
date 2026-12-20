"""报告依据真实尝试计算。未执行不作零花费，失败仍消耗预算。"""

import math
from decimal import Decimal
from statistics import median

from agentguard.models.pricing import cost_usd

PROFILES = ("strong", "light", "routed")


def quantiles(values):
    values = sorted(values)
    return {
        f"p{p}_ms": values[math.ceil(len(values) * p / 100) - 1] if values else None for p in (50, 95)
    }


def charge(attempts, prices):
    amounts = [cost_usd(a, prices) for a in attempts]
    return sum(amounts, Decimal(0)) if attempts and None not in amounts else None


def summarize(rows):
    stats = {}
    for profile in PROFILES:
        group = [r for r in rows if r["profile"] == profile and r["status"] != "BLOCKED"]
        good = [r for r in group if r["status"] == "PASS"]
        bad = [r for r in group if r["status"] != "PASS"]
        attempts = [a for r in group for a in r["attempts"]]
        review = [a for a in attempts if a["role"] == "review"]
        known = bool(group) and all(r["cost_usd"] is not None for r in group)
        total = sum(Decimal(r["cost_usd"]) for r in group) if known else None

        def tokens(key, attempts=attempts):
            return (
                sum(a[key] for a in attempts)
                if attempts and all(a.get(key) is not None for a in attempts)
                else None
            )

        stats[profile] = {
            "executed": len(group),
            "success": len(good),
            "failures": len(bad),
            "median_ms": median(r["ms"] for r in good) if good else None,
            "paired_median_reduction_pct": None,
            "successful": quantiles([r["ms"] for r in good]),
            "failed": quantiles([r["ms"] for r in bad]),
            "calls": len(attempts),
            "retries": sum(a["retry"] for a in attempts),
            "review_calls": len(review),
            "review_ms": round(sum(a["duration_ms"] for a in review), 2),
            "input_tokens": tokens("input_tokens"),
            "cache_tokens": tokens("cache_tokens"),
            "output_tokens": tokens("output_tokens"),
            "review_usd": str(sum((Decimal(a["cost_usd"]) for a in review), Decimal(0)))
            if known
            else None,
            "total_usd": str(total) if known else None,
            "per_success_usd": str(total / len(good)) if known and good else None,
            "savings_pct": None,
            "p50_reduction_pct": None,
            "p95_reduction_pct": None,
        }
    if all(v["success"] == 18 and v["total_usd"] is not None for v in stats.values()):
        base = stats["strong"]
        for v in stats.values():
            cost = Decimal(base["total_usd"])
            if cost:
                v["savings_pct"] = round(float((1 - Decimal(v["total_usd"]) / cost) * 100), 3)
            if base["median_ms"]:
                v["paired_median_reduction_pct"] = round(
                    (1 - v["median_ms"] / base["median_ms"]) * 100, 3
                )
            for p in ("p50", "p95"):
                baseline = base["successful"][p + "_ms"]
                if baseline:
                    v[p + "_reduction_pct"] = round(
                        (1 - v["successful"][p + "_ms"] / baseline) * 100, 3
                    )
    return stats
