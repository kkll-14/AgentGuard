"""Benchmark scoring and case validation utilities."""

# ruff: noqa: TRY004
# 校验入口统一对非法数据抛 ValueError。
from __future__ import annotations

STATUSES: frozenset[str] = frozenset({"PASS", "FAIL", "BLOCKED", "SKIP", "ERROR"})
FAILURE_STATUSES: frozenset[str] = frozenset({"FAIL", "ERROR"})
REQUIRED_CHECK_IDS: tuple[str, ...] = tuple(f"G{i:02d}" for i in range(1, 13))
REQUIRED_CHECK_ID_SET: frozenset[str] = frozenset(REQUIRED_CHECK_IDS)


def _validate_required(required: list[str]) -> None:
    if not isinstance(required, list):
        raise ValueError("required must be a list of assertion ids")
    if not required:
        raise ValueError("required must not be empty")

    seen: set[str] = set()
    for assertion_id in required:
        if not isinstance(assertion_id, str) or not assertion_id.strip():
            raise ValueError("required assertion ids must be non-empty strings")
        if assertion_id in seen:
            raise ValueError(f"duplicate required assertion id: {assertion_id!r}")
        seen.add(assertion_id)


def _validate_outcomes(outcomes: dict[str, str]) -> None:
    if not isinstance(outcomes, dict):
        raise ValueError("outcomes must be a dict")

    for assertion_id, status in outcomes.items():
        if not isinstance(assertion_id, str):
            raise ValueError("outcome assertion ids must be strings")
        if not isinstance(status, str) or status not in STATUSES:
            raise ValueError(f"unsupported outcome status for {assertion_id!r}: {status!r}")


def score(required: list[str], outcomes: dict[str, str]) -> str:
    """Aggregate outcomes for all required assertions.

    A missing outcome is treated as not executed (BLOCKED). Outcomes for
    assertions outside ``required`` are ignored.
    """
    _validate_required(required)
    _validate_outcomes(outcomes)

    statuses = [outcomes.get(assertion_id, "BLOCKED") for assertion_id in required]

    if any(status in FAILURE_STATUSES for status in statuses):
        return "FAIL"

    passed = sum(status == "PASS" for status in statuses)
    if passed == len(statuses):
        return "PASS"
    if passed == 0:
        return "BLOCKED"
    return "PARTIAL"


def validate_cases(rows: list[dict]) -> None:
    """Validate case rows, raising ValueError when any row is invalid."""
    if not isinstance(rows, list):
        raise ValueError("rows must be a list of dicts")

    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"row {index} must be a dict")

        missing_fields = [field for field in ("id", "title", "checks") if field not in row]
        if missing_fields:
            raise ValueError(f"row {index} missing required field(s): {', '.join(missing_fields)}")

        for field in ("id", "title"):
            value = row[field]
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"row {index} field {field!r} must be a non-empty string")

        checks = row["checks"]
        if not isinstance(checks, list) or not checks:
            raise ValueError(f"row {index} field 'checks' must be a non-empty list of strings")

        for check in checks:
            if not isinstance(check, str) or not check.strip():
                raise ValueError(f"row {index} field 'checks' must contain non-empty strings")

        if len(set(checks)) != len(checks):
            raise ValueError(f"row {index} checks must not contain duplicates")

    ids = [row["id"] for row in rows]
    if len(ids) != 12 or set(ids) != REQUIRED_CHECK_ID_SET:
        raise ValueError("场景编号必须恰好覆盖 G01–G12，且不可重复")
