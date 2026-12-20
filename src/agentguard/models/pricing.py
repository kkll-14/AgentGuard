"""Exact USD cost calculation for model attempts."""

import math
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

__all__ = ["cost_usd"]

_PRICE_KEYS = ("input", "cached", "output")
_MAX_TOKENS = 1_000_000_000
_TOKENS_PER_PRICE_UNIT = 1_000_000


def _parse_price(value: Any) -> Decimal | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        price = value
    elif isinstance(value, int):
        price = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            return None
        price = Decimal(str(value))
    elif isinstance(value, str):
        try:
            price = Decimal(value.strip())
        except (InvalidOperation, ValueError):
            return None
    else:
        return None

    if (
        not price.is_finite()
        or price.is_signed()
        or abs(price.as_tuple().exponent) > 100
        or len(price.as_tuple().digits) > 100
    ):
        return None
    return price


def _parse_tokens(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 0 or value > _MAX_TOKENS:
        return None
    return value


def _exact_cost(parts: list[tuple[int, Decimal]]) -> Decimal:
    nonzero = [(tokens, price) for tokens, price in parts if tokens != 0 and price != 0]
    if not nonzero:
        return Decimal(0)

    min_exp = min(price.as_tuple().exponent for _, price in nonzero)
    total = 0
    for tokens, price in nonzero:
        _, digits, exponent = price.as_tuple()
        coefficient = 0
        for digit in digits:
            coefficient = coefficient * 10 + digit
        total += tokens * coefficient * (10 ** (exponent - min_exp))

    result_exp = min_exp - 6
    if total == 0:
        return Decimal(0)

    while total % 10 == 0:
        total //= 10
        result_exp += 1

    result_digits = tuple(int(char) for char in str(total))
    return Decimal((0, result_digits, result_exp))


def cost_usd(attempt: dict, prices: dict) -> Decimal | None:
    """Return the exact USD cost of an attempt, or None if it cannot be priced.

    ``attempt["actual"]`` is the real model name. ``input_tokens`` includes
    cached tokens, ``cache_tokens`` is a subset of input tokens, and
    ``output_tokens`` is the output count. Each price entry contains per-million
    token USD prices under ``input``, ``cached`` and ``output``.

    Missing, negative, non-finite, boolean, malformed, or unreasonable values
    are rejected. Failed, retried and review attempts are billed normally based
    on their consumed usage.
    """
    if not isinstance(attempt, Mapping) or not isinstance(prices, Mapping):
        return None

    model = attempt.get("actual")
    if not isinstance(model, str) or not model.strip():
        return None

    price_entry = prices.get(model)
    if not isinstance(price_entry, Mapping):
        return None
    if any(key not in price_entry for key in _PRICE_KEYS):
        return None

    input_price = _parse_price(price_entry["input"])
    cached_price = _parse_price(price_entry["cached"])
    output_price = _parse_price(price_entry["output"])
    if input_price is None or cached_price is None or output_price is None:
        return None

    input_tokens = _parse_tokens(attempt.get("input_tokens"))
    output_tokens = _parse_tokens(attempt.get("output_tokens"))
    if input_tokens is None or output_tokens is None:
        return None

    cache_value = attempt.get("cache_tokens")
    if cache_value is None:
        # Without cache usage, billing is only reliable when both input rates match.
        if input_price != cached_price:
            return None
        cache_tokens = 0
    else:
        cache_tokens = _parse_tokens(cache_value)
        if cache_tokens is None or cache_tokens > input_tokens:
            return None

    uncached_tokens = input_tokens - cache_tokens
    return _exact_cost(
        [
            (uncached_tokens, input_price),
            (cache_tokens, cached_price),
            (output_tokens, output_price),
        ]
    )


def configured_prices():
    import json
    import os

    try:
        data = json.loads(os.getenv("AGENTGUARD_PRICES_JSON", "{}"), parse_float=Decimal)
        return data if isinstance(data, dict) else {}
    except (ValueError, InvalidOperation):
        return {}
