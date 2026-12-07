"""A published spec cannot hang or exhaust the mock through synthesis or validation (RMK-2, #7726).

The ``*_small`` cases fail on the unbounded code cheaply; the ``hostile`` cases are the issue's
exact values, which would have hung or exhausted memory before the fix.
"""

from __future__ import annotations

import time

import pytest

from apiome_mock.schema_synthesizer import (
    _MAX_ARRAY_ITEMS,
    _MAX_STRING_LENGTH,
    generate_example,
    validate_value,
)

#: Generous wall-clock ceiling for one bounded call on a slow CI runner.
_FAST = 5.0


def _timed(fn, *args, **kwargs):  # type: ignore[no-untyped-def]
    """Run ``fn`` and return ``(result, seconds)``."""
    started = time.monotonic()
    result = fn(*args, **kwargs)
    return result, time.monotonic() - started


# ---------------------------------------------------------------------------
# Arrays
# ---------------------------------------------------------------------------


def test_min_items_small_is_capped() -> None:
    value = generate_example({"type": "array", "minItems": 1000, "items": {"type": "integer"}})
    assert len(value) == _MAX_ARRAY_ITEMS


def test_prefix_items_min_items_is_capped() -> None:
    schema = {"type": "array", "prefixItems": [{"type": "string"}], "minItems": 1000, "items": {"type": "integer"}}
    value = generate_example(schema)
    assert len(value) == _MAX_ARRAY_ITEMS


@pytest.mark.parametrize("prefix", [False, True])
def test_hostile_min_items_returns_quickly(prefix: bool) -> None:
    schema: dict[str, object] = {"type": "array", "minItems": 100_000_000, "items": {"type": "integer"}}
    if prefix:
        schema["prefixItems"] = [{"type": "integer"}]
    value, seconds = _timed(generate_example, schema)
    assert len(value) <= _MAX_ARRAY_ITEMS
    assert seconds < _FAST


def test_min_items_within_the_cap_is_still_honoured() -> None:
    value = generate_example({"type": "array", "minItems": 4, "items": {"type": "integer"}})
    assert len(value) == 4
    assert validate_value(value, {"type": "array", "minItems": 4, "items": {"type": "integer"}}) is None


# ---------------------------------------------------------------------------
# Strings
# ---------------------------------------------------------------------------


def test_min_length_small_is_capped() -> None:
    value = generate_example({"type": "string", "minLength": 10_000})
    assert len(value) == _MAX_STRING_LENGTH


def test_hostile_min_length_returns_quickly() -> None:
    value, seconds = _timed(generate_example, {"type": "string", "minLength": 10**10})
    assert len(value) == _MAX_STRING_LENGTH
    assert seconds < _FAST


def test_nested_regex_repeat_small_is_capped() -> None:
    value = generate_example({"type": "string", "pattern": "^(x{100}){100}$"})
    assert len(value) <= _MAX_STRING_LENGTH


def test_hostile_nested_regex_repeat_returns_quickly() -> None:
    value, seconds = _timed(generate_example, {"type": "string", "pattern": "^(x{65535}){65535}$"})
    assert len(value) <= _MAX_STRING_LENGTH
    assert seconds < _FAST


def test_an_ordinary_pattern_still_matches() -> None:
    schema = {"type": "string", "pattern": "^[A-Z]{3}-[0-9]{4}$"}
    value = generate_example(schema, seed=7)
    assert validate_value(value, schema) is None


def test_a_backtracking_pattern_is_not_run_by_synthesis() -> None:
    value, seconds = _timed(generate_example, {"type": "string", "pattern": "^(a+)+$"}, field="code")
    assert isinstance(value, str)
    assert seconds < _FAST


# ---------------------------------------------------------------------------
# Recursion
# ---------------------------------------------------------------------------

_ONE_REQUIRED_SELF_REF = {
    "components": {
        "schemas": {
            "Node": {
                "type": "object",
                "required": ["child"],
                "properties": {"child": {"$ref": "#/components/schemas/Node"}},
            }
        }
    }
}

_TWO_REQUIRED_SELF_REFS = {
    "components": {
        "schemas": {
            "Node": {
                "type": "object",
                "required": ["left", "right"],
                "properties": {
                    "left": {"$ref": "#/components/schemas/Node"},
                    "right": {"$ref": "#/components/schemas/Node"},
                },
            }
        }
    }
}


def _depth(value: object) -> int:
    """Nesting depth of a generated tree of dicts."""
    if not isinstance(value, dict) or not value:
        return 0
    return 1 + max(_depth(child) for child in value.values())


def test_a_cyclic_required_ref_stops_instead_of_raising() -> None:
    value = generate_example({"$ref": "#/components/schemas/Node"}, _ONE_REQUIRED_SELF_REF)
    assert isinstance(value, dict)
    assert 0 < _depth(value) < 50


def test_two_required_self_refs_finish_within_the_budget() -> None:
    value, seconds = _timed(generate_example, {"$ref": "#/components/schemas/Node"}, _TWO_REQUIRED_SELF_REFS)
    assert isinstance(value, dict)
    assert seconds < _FAST * 2


def test_a_cyclic_ref_through_one_of_stops() -> None:
    root = {
        "components": {
            "schemas": {
                "Node": {
                    "type": "object",
                    "required": ["child"],
                    "properties": {"child": {"$ref": "#/components/schemas/Node"}},
                    "oneOf": [{"required": ["child"]}],
                }
            }
        }
    }
    value, seconds = _timed(generate_example, {"$ref": "#/components/schemas/Node"}, root)
    assert isinstance(value, dict)
    assert seconds < _FAST * 2


def test_shallow_required_objects_are_unchanged() -> None:
    schema = {
        "type": "object",
        "required": ["a"],
        "properties": {
            "a": {"type": "object", "required": ["b"], "properties": {"b": {"type": "integer", "minimum": 1}}}
        },
    }
    value = generate_example(schema, seed=3)
    assert validate_value(value, schema) is None


# ---------------------------------------------------------------------------
# Validation of caller input
# ---------------------------------------------------------------------------


def test_a_backtracking_pattern_is_not_enforced_on_caller_input() -> None:
    # 20 characters keep the unbounded engine quick enough to show the old verdict in a test.
    error = validate_value("a" * 20 + "!", {"type": "string", "pattern": "^(a+)+$"})
    assert error is None


def test_hostile_redos_input_returns_quickly() -> None:
    error, seconds = _timed(validate_value, "a" * 40 + "!", {"type": "string", "pattern": "^(a+)+$"})
    assert error is None
    assert seconds < _FAST


def test_a_safe_pattern_is_still_enforced() -> None:
    error = validate_value("abc", {"type": "string", "pattern": "^[0-9]+$"})
    assert error is not None and "does not match" in error


def test_other_keywords_are_still_enforced() -> None:
    assert validate_value(3, {"type": "integer", "minimum": 5}) is not None
    assert validate_value([1, 1], {"type": "array", "uniqueItems": True}) is not None
    assert validate_value([1, 2], {"type": "array", "uniqueItems": True}) is None
