"""AGX-2.1 argument validation — refuse bad ``tools/call`` arguments before the upstream (#4533).

An agent's arguments are checked against the tool's compiled ``inputSchema`` (AGX-1.1) before any
request is built. A call that fails never reaches the upstream API: the agent gets every problem at
once, each pointing at the argument it is about, so it can fix them in one retry.

Two rules beyond the schema itself:

* **Unknown top-level arguments are refused** unless the schema's root explicitly allows extra
  properties. Agents invent arguments; with a flat request body an invented argument would
  otherwise be sent upstream as a body field.
* **Messages never echo a whole value.** ``jsonschema`` messages quote the failing instance, which
  may be large or sensitive, so each message is cut to :data:`MAX_PROBLEM_CHARS`.

The JSON Schema dialect is the one MCP uses for ``inputSchema`` (2020-12). The compiled schemas use
only the portable keyword subset (``docs/TOOL_COMPILER.md``), so the dialect choice does not change
the outcome of any keyword they contain.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from functools import lru_cache
from re import _constants as _sre_constants  # type: ignore[attr-defined]
from re import _parser as _sre_parse  # type: ignore[attr-defined]
from typing import Any

from jsonschema import Draft202012Validator, validators
from jsonschema.exceptions import SchemaError, ValidationError

from apiome_mcp.agent_request_builder import ArgumentIssue

__all__ = ["MAX_ARGUMENT_BYTES", "MAX_ISSUES", "MAX_PROBLEM_CHARS", "pattern_is_safe", "validate_arguments"]

#: Largest argument object (as compact JSON) that is validated at all (RCM-2, #7633). The proxy's
#: own request cap applies later; this one bounds the work done *before* it.
MAX_ARGUMENT_BYTES = 1_048_576

#: Longest ``pattern`` evaluated; a longer one is not enforced here (the upstream API still checks).
MAX_PATTERN_CHARS = 512

#: Longest string matched against a pattern with two unbounded repeats (quadratic worst case).
MAX_QUADRATIC_INPUT = 512

#: Most issues reported for one call; the rest are summarized in one extra issue.
MAX_ISSUES = 20

#: Longest problem sentence; ``jsonschema`` quotes values in its messages.
MAX_PROBLEM_CHARS = 200

#: Where an issue about the argument object itself points.
_ROOT = "(arguments)"


_REPEATS = (_sre_constants.MAX_REPEAT, _sre_constants.MIN_REPEAT)
_BACKTRACKING_OPS = {_sre_constants.GROUPREF, _sre_constants.GROUPREF_EXISTS}


def _walk(nodes: Any, inside_repeat: bool) -> int | None:
    """Count the variable repeats in parsed regex nodes; ``None`` when the shape is unsafe."""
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

    Python's ``re`` backtracks, so a spec-supplied ``pattern`` such as ``^(a+)+$`` can stall the
    event loop for hours on a short string (RCM-2, #7633). A pattern is *safe* when it has no
    nested variable repeats, no alternation inside a repeat, no back-references and at most two
    variable repeats; two of them are only evaluated on short strings.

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


def _pattern(validator: Any, pattern: Any, instance: Any, schema: Any) -> Iterator[ValidationError]:
    """``pattern`` keyword: ``re.search`` only when :func:`pattern_is_safe`; otherwise not enforced."""
    if isinstance(instance, str) and isinstance(pattern, str) and pattern_is_safe(pattern, instance):
        if re.search(pattern, instance) is None:
            yield ValidationError(f"{instance!r} does not match {pattern!r}")


def _unique_items(validator: Any, unique: Any, instance: Any, schema: Any) -> Iterator[ValidationError]:
    """``uniqueItems`` keyword in linear time (the stock check compares every pair)."""
    if not unique or not isinstance(instance, list):
        return
    seen: set[str] = set()
    for item in instance:
        key = json.dumps(item, sort_keys=True, default=str)
        if key in seen:
            yield ValidationError(f"{instance!r} has non-unique elements")
            return
        seen.add(key)


_Validator = validators.extend(Draft202012Validator, {"pattern": _pattern, "uniqueItems": _unique_items})  # type: ignore[no-untyped-call]


def _location(error: ValidationError) -> str:
    """The argument path of a validation error: ``name``, ``name.field``, ``name[0]``, or the root."""
    parts: list[str] = []
    for part in error.absolute_path:
        if isinstance(part, int):
            parts.append(f"[{part}]")
        else:
            parts.append(f".{part}" if parts else str(part))
    return "".join(parts) or _ROOT


def _problem(error: ValidationError) -> str:
    """The error message, cut to :data:`MAX_PROBLEM_CHARS`."""
    message = str(error.message)
    if len(message) > MAX_PROBLEM_CHARS:
        message = message[: MAX_PROBLEM_CHARS - 1] + "…"
    return message


def _unknown_arguments(schema: Mapping[str, Any], arguments: Mapping[str, Any]) -> list[ArgumentIssue]:
    """Issues for top-level arguments the schema does not declare (unless it allows extras)."""
    extra = schema.get("additionalProperties")
    if extra is True or isinstance(extra, Mapping):
        return []
    properties = schema.get("properties")
    declared = set(properties) if isinstance(properties, Mapping) else set()
    unknown = sorted(name for name in arguments if name not in declared)
    if not unknown:
        return []
    expected = ", ".join(sorted(declared)) or "no arguments"
    return [ArgumentIssue(name, f"is not an argument of this tool (expected: {expected})") for name in unknown]


def validate_arguments(schema: Mapping[str, Any], arguments: Any) -> list[ArgumentIssue]:
    """Check one call's arguments against its tool's ``inputSchema``.

    Args:
        schema: The tool's compiled ``inputSchema`` (an object schema).
        arguments: What the agent sent (``params.arguments``; ``None`` counts as ``{}``).

    Returns:
        Every problem found, sorted by argument (at most :data:`MAX_ISSUES` plus one summary
        issue). Empty when the arguments are valid.
    """
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, Mapping):
        return [ArgumentIssue(_ROOT, "must be a JSON object of named arguments")]
    try:
        size = len(json.dumps(arguments, default=str, separators=(",", ":")))
    except (TypeError, ValueError, RecursionError):
        size = MAX_ARGUMENT_BYTES + 1
    if size > MAX_ARGUMENT_BYTES:
        return [ArgumentIssue(_ROOT, f"is too large to validate (limit {MAX_ARGUMENT_BYTES} bytes)")]
    issues = _unknown_arguments(schema, arguments)
    try:
        validator = _Validator(dict(schema))
        errors = sorted(validator.iter_errors(dict(arguments)), key=lambda e: (_location(e), e.message))
    except SchemaError:
        # A compiled schema is always valid (validate_mcp_tool); never block a call on our own bug.
        errors = []
    issues.extend(ArgumentIssue(_location(error), _problem(error)) for error in errors)
    if len(issues) > MAX_ISSUES:
        hidden = len(issues) - MAX_ISSUES
        issues = issues[:MAX_ISSUES] + [ArgumentIssue(_ROOT, f"{hidden} more problem(s) not shown")]
    return issues
