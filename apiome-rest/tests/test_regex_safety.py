"""Bounded regex / JSON Schema keyword evaluation shared by apiome-mock and apiome-mcp (#7726)."""

from __future__ import annotations

import time

import pytest
from jsonschema import Draft202012Validator

from app.regex_safety import (
    MAX_QUADRATIC_INPUT,
    bounded_validator,
    pattern_is_safe,
    safe_fullmatch,
)


@pytest.mark.parametrize(
    "pattern",
    ["^(a+)+$", "^(a|aa)+$", "^(a*)*b$", r"^(\w+)\1$", "^a+a+a+$", "x" * 600],
)
def test_backtracking_or_oversized_patterns_are_unsafe(pattern: str) -> None:
    assert pattern_is_safe(pattern, "aaaa") is False


@pytest.mark.parametrize("pattern", ["^[a-z]+$", "^[A-Z]{3}-[0-9]{4}$", "^a{1,3}b$", "^(ab){2}$"])
def test_linear_patterns_are_safe_on_any_input(pattern: str) -> None:
    assert pattern_is_safe(pattern, "a" * 100_000) is True


def test_quadratic_patterns_are_safe_only_on_short_input() -> None:
    assert pattern_is_safe("^a+b+$", "a" * MAX_QUADRATIC_INPUT) is True
    assert pattern_is_safe("^a+b+$", "a" * (MAX_QUADRATIC_INPUT + 1)) is False


def test_an_invalid_pattern_is_unsafe() -> None:
    assert pattern_is_safe("(", "a") is False


def test_safe_fullmatch_reports_skipped_matches() -> None:
    assert safe_fullmatch("^[0-9]+$", "123") is True
    assert safe_fullmatch("^[0-9]+$", "12a") is False
    assert safe_fullmatch("^(a+)+$", "aaaa!") is None


def test_bounded_validator_skips_unsafe_patterns_quickly() -> None:
    validator = bounded_validator(Draft202012Validator)({"type": "string", "pattern": "^(a+)+$"})
    started = time.monotonic()
    assert list(validator.iter_errors("a" * 40 + "!")) == []
    assert time.monotonic() - started < 1.0


def test_bounded_validator_still_enforces_safe_patterns_and_unique_items() -> None:
    validator = bounded_validator(Draft202012Validator)(
        {"type": "object", "properties": {"code": {"pattern": "^[0-9]+$"}, "tags": {"uniqueItems": True}}}
    )
    errors = [error.message for error in validator.iter_errors({"code": "x", "tags": [1, 1]})]
    assert any("does not match" in message for message in errors)
    assert any("non-unique" in message for message in errors)
