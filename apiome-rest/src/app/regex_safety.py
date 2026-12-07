"""Bounded evaluation of spec-supplied regular expressions and JSON Schema keywords.

A published spec's ``pattern`` is author-controlled, and Python's ``re`` backtracks: ``^(a+)+$``
against 26 ``a`` and a ``!`` takes over a second and doubles with every extra character. Any
runtime that matches caller input against a spec pattern on a shared event loop can therefore be
stalled by one tenant. This module is the one place the runtimes ask whether a match is safe to
run (RCM-2 #7633 in apiome-mcp, RMK-2 #7726 in apiome-mock).

A pattern is *safe* when it has no nested variable repeats, no alternation inside a repeat, no
back-references and at most two variable repeats; a pattern with two is matched only against
short strings (its worst case is quadratic). An unsafe pattern is simply not enforced by the
caller — the upstream API, or the author's own tooling, still owns it.

The module also provides drop-in ``jsonschema`` keyword functions (``pattern``, ``uniqueItems``)
and :func:`bounded_validator`, which extends any ``jsonschema`` validator class with them.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from functools import lru_cache
from re import _constants as _sre_constants  # type: ignore[attr-defined]
from re import _parser as _sre_parse  # type: ignore[attr-defined]
from typing import Any

from jsonschema import validators
from jsonschema.exceptions import ValidationError

__all__ = [
    "MAX_PATTERN_CHARS",
    "MAX_QUADRATIC_INPUT",
    "bounded_validator",
    "pattern_is_safe",
    "pattern_keyword",
    "safe_fullmatch",
    "unique_items_keyword",
]

#: Longest ``pattern`` evaluated; a longer one is not enforced.
MAX_PATTERN_CHARS = 512

#: Longest string matched against a pattern with two unbounded repeats (quadratic worst case).
MAX_QUADRATIC_INPUT = 512

_REPEATS = (_sre_constants.MAX_REPEAT, _sre_constants.MIN_REPEAT)
_BACKTRACKING_OPS = {_sre_constants.GROUPREF, _sre_constants.GROUPREF_EXISTS}


def _walk(nodes: Any, inside_repeat: bool) -> int | None:
    """Count the variable repeats in parsed regex nodes.

    Args:
        nodes: ``re._parser`` nodes (a ``SubPattern`` or a list of ``(op, arg)`` pairs).
        inside_repeat: Whether these nodes sit inside a repeat that can run more than once.

    Returns:
        The number of variable repeats, or ``None`` when the shape can backtrack exponentially.
    """
    unbounded = 0
    for op, arg in nodes:
        if op in _BACKTRACKING_OPS:
            return None
        if op is _sre_constants.BRANCH:
            if inside_repeat:
                return None  # (a|aa)+ — alternatives can overlap and explode
            for branch in arg[1]:
                inner = _walk(branch, inside_repeat)
                if inner is None:
                    return None
                unbounded = max(unbounded, inner)
        elif op in _REPEATS:
            low, high, body = arg
            variable = low != high
            if inside_repeat and variable:
                return None  # (a+)+ — nested variable repeats
            inner = _walk(body, inside_repeat or high > 1)
            if inner is None:
                return None
            unbounded += inner + (1 if variable and high > 1 else 0)
        elif op is _sre_constants.SUBPATTERN:
            inner = _walk(arg[3], inside_repeat)
            if inner is None:
                return None
            unbounded += inner
        elif op in (_sre_constants.ASSERT, _sre_constants.ASSERT_NOT):
            inner = _walk(arg[1], inside_repeat)
            if inner is None:
                return None
            unbounded += inner
    return unbounded


@lru_cache(maxsize=1024)
def _pattern_degree(pattern: str) -> int | None:
    """Worst-case polynomial degree of ``pattern`` on ``re``, or ``None`` when it is not safe."""
    if len(pattern) > MAX_PATTERN_CHARS:
        return None
    try:
        parsed = _sre_parse.parse(pattern)
        re.compile(pattern)
    except (re.error, RecursionError, OverflowError, ValueError):
        return None
    degree = _walk(parsed, False)
    if degree is None or degree > 2:
        return None
    return degree


def pattern_is_safe(pattern: str, text: str) -> bool:
    """Whether matching ``text`` against ``pattern`` with ``re`` has bounded cost.

    Args:
        pattern: The ``pattern`` keyword's regular expression.
        text: The string that would be matched.

    Returns:
        ``True`` when the match may run, ``False`` when it must be skipped.
    """
    degree = _pattern_degree(pattern)
    if degree is None:
        return False
    return degree < 2 or len(text) <= MAX_QUADRATIC_INPUT


def safe_fullmatch(pattern: str, text: str) -> bool | None:
    """``re.fullmatch`` only when :func:`pattern_is_safe`.

    Args:
        pattern: The regular expression.
        text: The string to match.

    Returns:
        ``True`` / ``False`` for the match result, or ``None`` when the match was not run.
    """
    if not pattern_is_safe(pattern, text):
        return None
    return re.fullmatch(pattern, text) is not None


def pattern_keyword(validator: Any, pattern: Any, instance: Any, schema: Any) -> Iterator[ValidationError]:
    """``jsonschema`` ``pattern`` keyword: ``re.search`` only when :func:`pattern_is_safe`.

    An unsafe pattern is not enforced (no error is yielded) rather than run unbounded.
    """
    if isinstance(instance, str) and isinstance(pattern, str) and pattern_is_safe(pattern, instance):
        if re.search(pattern, instance) is None:
            yield ValidationError(f"{instance!r} does not match {pattern!r}")


def unique_items_keyword(validator: Any, unique: Any, instance: Any, schema: Any) -> Iterator[ValidationError]:
    """``jsonschema`` ``uniqueItems`` keyword in linear time (the stock check compares every pair)."""
    if not unique or not isinstance(instance, list):
        return
    seen: set[str] = set()
    for item in instance:
        key = json.dumps(item, sort_keys=True, default=str)
        if key in seen:
            yield ValidationError(f"{instance!r} has non-unique elements")
            return
        seen.add(key)


def bounded_validator(base: Any) -> Any:
    """Extend a ``jsonschema`` validator class with the bounded ``pattern`` and ``uniqueItems``.

    Args:
        base: A validator class such as ``Draft202012Validator``.

    Returns:
        A new validator class; every other keyword behaves exactly as in ``base``.
    """
    return validators.extend(base, {"pattern": pattern_keyword, "uniqueItems": unique_items_keyword})  # type: ignore[no-untyped-call]
