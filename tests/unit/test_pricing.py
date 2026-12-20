from decimal import Decimal

import pytest

from agentguard.models.pricing import cost_usd

PRICES = {
    "model-a": {
        "input": Decimal("3.00"),
        "cached": Decimal("0.30"),
        "output": Decimal("15.00"),
    },
    "equal-rates": {
        "input": Decimal("2.50"),
        "cached": Decimal("2.50"),
        "output": Decimal("10.00"),
    },
}


def billed_attempt(**overrides):
    attempt = {
        "actual": "model-a",
        "input_tokens": 1_000_000,
        "cache_tokens": 200_000,
        "output_tokens": 100_000,
    }
    attempt.update(overrides)
    return attempt


def test_bills_uncached_cached_and_output_tokens_exactly():
    result = cost_usd(billed_attempt(), PRICES)
    assert isinstance(result, Decimal)
    assert result == Decimal("3.96")


def test_input_tokens_include_cached_tokens():
    attempt = billed_attempt(input_tokens=1000, cache_tokens=500, output_tokens=0)
    assert cost_usd(attempt, PRICES) == Decimal("0.00165")


def test_all_input_tokens_can_be_cached():
    attempt = billed_attempt(input_tokens=1000, cache_tokens=1000, output_tokens=0)
    assert cost_usd(attempt, PRICES) == Decimal("0.0003")


def test_single_token_uses_million_token_divisor():
    attempt = billed_attempt(input_tokens=1, cache_tokens=0, output_tokens=0)
    assert cost_usd(attempt, PRICES) == Decimal("0.000003")


def test_zero_usage_costs_zero_with_complete_prices():
    attempt = billed_attempt(input_tokens=0, cache_tokens=0, output_tokens=0)
    result = cost_usd(attempt, PRICES)
    assert isinstance(result, Decimal)
    assert result == Decimal(0)


@pytest.mark.parametrize("use_none", [False, True], ids=["missing", "none"])
def test_missing_cache_is_billable_when_input_and_cached_rates_match(use_none):
    attempt = {
        "actual": "equal-rates",
        "input_tokens": 400_000,
        "output_tokens": 50_000,
    }
    if use_none:
        attempt["cache_tokens"] = None
    assert cost_usd(attempt, PRICES) == Decimal("1.5")


def test_missing_cache_is_not_billable_when_input_and_cached_rates_differ():
    attempt = {
        "actual": "model-a",
        "input_tokens": 1_000_000,
        "output_tokens": 0,
    }
    assert cost_usd(attempt, PRICES) is None


def test_missing_cache_rate_comparison_uses_decimal_value():
    prices = {
        "m": {
            "input": Decimal("2.5"),
            "cached": Decimal("2.50"),
            "output": Decimal(1),
        }
    }
    attempt = {
        "actual": "m",
        "input_tokens": 1_000_000,
        "output_tokens": 1_000_000,
    }
    assert cost_usd(attempt, prices) == Decimal("3.5")


@pytest.mark.parametrize("cache_tokens", [-1, True, False, 1.0, "1", 1001])
def test_invalid_cache_tokens_or_cache_above_input_return_none(cache_tokens):
    attempt = billed_attempt(
        input_tokens=1000,
        cache_tokens=cache_tokens,
        output_tokens=0,
    )
    assert cost_usd(attempt, PRICES) is None


def test_cache_tokens_above_input_return_none_even_with_equal_rates():
    attempt = {
        "actual": "equal-rates",
        "input_tokens": 100,
        "cache_tokens": 101,
        "output_tokens": 0,
    }
    assert cost_usd(attempt, PRICES) is None


@pytest.mark.parametrize("field", ["input_tokens", "output_tokens"])
@pytest.mark.parametrize(
    "bad_value",
    [
        -1,
        True,
        False,
        1.0,
        "10",
        None,
        1_000_000_001,
        10**12,
        float("inf"),
        float("nan"),
    ],
)
def test_invalid_or_unreasonable_usage_returns_none(field, bad_value):
    attempt = billed_attempt()
    attempt[field] = bad_value
    assert cost_usd(attempt, PRICES) is None


@pytest.mark.parametrize("field", ["input_tokens", "output_tokens"])
def test_missing_usage_returns_none(field):
    attempt = billed_attempt()
    del attempt[field]
    assert cost_usd(attempt, PRICES) is None


@pytest.mark.parametrize("actual", [None, "", "   ", 123, True, ["model-a"]])
def test_invalid_actual_model_returns_none(actual):
    assert cost_usd(billed_attempt(actual=actual), PRICES) is None


def test_missing_actual_model_returns_none():
    attempt = billed_attempt()
    del attempt["actual"]
    assert cost_usd(attempt, PRICES) is None


def test_uses_actual_model_name_not_alias():
    attempt = billed_attempt(actual="model-a", model="unknown-alias")
    assert cost_usd(attempt, PRICES) == Decimal("3.96")


def test_unknown_actual_model_returns_none_even_if_alias_is_priced():
    attempt = billed_attempt(actual="unknown-alias", model="model-a")
    assert cost_usd(attempt, PRICES) is None


def test_model_without_price_entry_returns_none():
    assert cost_usd(billed_attempt(actual="missing"), PRICES) is None


@pytest.mark.parametrize("missing_key", ["input", "cached", "output"])
def test_price_entry_must_include_all_rates(missing_key):
    entry = dict(PRICES["model-a"])
    del entry[missing_key]
    assert cost_usd(billed_attempt(), {"model-a": entry}) is None


@pytest.mark.parametrize(
    "bad_price",
    [
        -1,
        Decimal("-0.01"),
        Decimal("-0"),
        True,
        False,
        None,
        "not-a-price",
        "",
        float("nan"),
        float("inf"),
        float("-inf"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
    ],
)
def test_unreliable_prices_return_none(bad_price):
    for key in ("input", "cached", "output"):
        entry = dict(PRICES["model-a"])
        entry[key] = bad_price
        assert cost_usd(billed_attempt(), {"model-a": entry}) is None


@pytest.mark.parametrize("entry", [None, "prices", [], 1])
def test_invalid_price_entry_returns_none(entry):
    assert cost_usd(billed_attempt(), {"model-a": entry}) is None


def test_non_mapping_inputs_return_none():
    assert cost_usd(None, PRICES) is None
    assert cost_usd(billed_attempt(), None) is None


def test_exact_decimal_is_not_rounded_at_default_precision():
    price = Decimal("0.123456789012345678901234567890")
    prices = {
        "m": {
            "input": price,
            "cached": price,
            "output": Decimal(0),
        }
    }
    attempt = {
        "actual": "m",
        "input_tokens": 1_000_000,
        "cache_tokens": 0,
        "output_tokens": 0,
    }
    assert cost_usd(attempt, prices) == price


def test_float_prices_do_not_introduce_binary_noise():
    prices = {
        "m": {
            "input": 0.1,
            "cached": 0.1,
            "output": 0.2,
        }
    }
    attempt = {
        "actual": "m",
        "input_tokens": 1_000_000,
        "cache_tokens": 0,
        "output_tokens": 1_000_000,
    }
    assert cost_usd(attempt, prices) == Decimal("0.3")


@pytest.mark.parametrize(
    "metadata",
    [
        {"status": "failed"},
        {"status": "error", "error": "timeout"},
        {"retry": True, "retry_count": 2},
        {"stage": "review", "review": True},
        {"failed": True, "retried": True, "reviewed": True},
    ],
)
def test_failed_retried_and_review_attempts_are_billed(metadata):
    attempt = billed_attempt(**metadata)
    assert cost_usd(attempt, PRICES) == Decimal("3.96")
