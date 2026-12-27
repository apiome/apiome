"""JSON Schema ``pattern`` in the CLI's local checks (#7686) — no I/O, no HTTP.

A schema's pattern is an ECMAScript regular expression, searched for anywhere in the text. Python's
``re`` is another dialect: it cannot compile valid patterns such as ``^\\p{L}+$`` or
``(?<year>\\d{4})``, and a match that backtracks cannot be stopped. So here:

* :func:`pattern_error` reports only what no dialect accepts (an unclosed group or character class,
  a stray ``)``, a trailing backslash, a quantifier with nothing to repeat, a range or a repeat
  count that runs backwards). Any other pattern is left for the server to judge;
* :func:`pattern_found` searches with the :mod:`regex` engine under a time limit, and raises
  :class:`PatternUncheckedError` when there is no answer: a construct the engine does not know, or
  no time left. A caller then reports nothing about the value, because "no answer" is not "no match";
* :func:`pattern_format_checker` and :func:`pattern_safe` give a ``jsonschema`` validator both rules.
"""

from __future__ import annotations

import copy
from typing import Any, Iterator, Mapping, Optional

import regex
from jsonschema import FormatChecker
from jsonschema.exceptions import ValidationError
from jsonschema.validators import extend

#: The longest one search may run, in seconds.
MATCH_TIMEOUT_SECONDS = 0.25

#: The engine's compile errors that are errors in ECMAScript too. Any other may be about syntax the
#: engine does not know.
_SHARED_ERRORS = frozenset(
    {"nothing to repeat", "multiple repeat", "bad character range", "min repeat greater than max repeat"}
)

#: Syntax the engine reads otherwise than ECMAScript, so that its errors prove nothing: the classes
#: ``[]`` and ``[^]``, a POSIX name such as ``[:alpha:]``, a ``{`` that starts no repeat count, and
#: escapes such as ``\\u`` and ``\\c``.
_READ_OTHERWISE = regex.compile(
    r"\[\^?\]|\[:|(?<!\\[pP])\{(?!\d+(?:,\d*)?\})|\\[^\W\d_bBdDfnprPsStvwWx]"
)


class PatternUncheckedError(ValueError):
    """A value could not be checked against a pattern here; it says nothing about the value."""


def pattern_error(pattern: str) -> Optional[str]:
    """Why ``pattern`` is no regular expression in any dialect.

    Args:
        pattern: The schema's pattern.

    Returns:
        The reason, or ``None`` when nothing is certainly wrong with it.
    """
    open_groups = 0
    in_class = False
    position = 0
    while position < len(pattern):
        char = pattern[position]
        if char == "\\":
            if position + 1 == len(pattern):
                return "it ends with a backslash"
            position += 1
        elif in_class:
            in_class = char != "]"
        elif char == "[":
            in_class = True
        elif char == "(":
            open_groups += 1
        elif char == ")":
            if not open_groups:
                return f"unmatched ) at position {position}"
            open_groups -= 1
        position += 1
    if in_class:
        return "a character class [ is not closed"
    if open_groups:
        return "a group ( is not closed"
    if _READ_OTHERWISE.search(pattern):
        return None
    try:
        regex.compile(pattern)
    except regex.error as exc:
        if exc.msg in _SHARED_ERRORS:
            return f"{exc.msg} at position {exc.pos}"
    return None


def pattern_found(pattern: str, text: str) -> bool:
    """Whether ``pattern`` matches anywhere in ``text``.

    Args:
        pattern: The schema's pattern.
        text: The value, or a property name.

    Returns:
        Whether it matches.

    Raises:
        PatternUncheckedError: The engine cannot read the pattern, or the search took longer than
            :data:`MATCH_TIMEOUT_SECONDS`.
    """
    try:
        return regex.search(pattern, text, timeout=MATCH_TIMEOUT_SECONDS) is not None
    except regex.error as exc:
        raise PatternUncheckedError(f"the pattern {pattern!r} cannot be checked here ({exc})") from exc
    except TimeoutError as exc:
        raise PatternUncheckedError(f"the pattern {pattern!r} took too long to match") from exc


def _is_pattern(value: object) -> bool:
    """The ``regex`` format: a string :func:`pattern_error` finds nothing wrong with."""
    return not isinstance(value, str) or pattern_error(value) is None


def pattern_format_checker(base: FormatChecker) -> FormatChecker:
    """A copy of ``base`` whose ``regex`` format is judged by :func:`pattern_error`.

    Args:
        base: The format checker to copy, such as a validator class's ``FORMAT_CHECKER``.

    Returns:
        The copy. Passed to ``check_schema``, it stops a meta-schema refusing valid patterns.
    """
    checker = copy.copy(base)
    checker.checkers = {**base.checkers, "regex": (_is_pattern, ())}
    return checker


def _pattern(validator: Any, pattern: str, instance: Any, _schema: Any) -> Iterator[ValidationError]:
    """The ``pattern`` keyword."""
    if validator.is_type(instance, "string") and not pattern_found(pattern, instance):
        yield ValidationError(f"{instance!r} does not match {pattern!r}")


def _pattern_properties(
    validator: Any, patterns: Mapping[str, Any], instance: Any, _schema: Any
) -> Iterator[ValidationError]:
    """The ``patternProperties`` keyword."""
    if not validator.is_type(instance, "object"):
        return
    for pattern, subschema in patterns.items():
        for name, value in instance.items():
            if pattern_found(pattern, name):
                yield from validator.descend(value, subschema, path=name, schema_path=pattern)


def _holds_key(node: Any, key: str) -> bool:
    """Whether ``key`` is a key of any mapping in ``node``."""
    if isinstance(node, Mapping):
        return key in node or any(_holds_key(value, key) for value in node.values())
    return isinstance(node, list) and any(_holds_key(item, key) for item in node)


def pattern_safe(validator_cls: Any) -> Any:
    """``validator_cls`` with every pattern searched by :func:`pattern_found`.

    ``jsonschema`` runs the ``patternProperties`` patterns again, with ``re``, for the two keywords
    about the remaining properties. ``additionalProperties`` is therefore given only the properties
    no pattern matches. ``unevaluatedProperties`` cannot be, so it is not checked when the schema
    that has it also holds ``patternProperties``.

    Args:
        validator_cls: A ``jsonschema`` validator class.

    Returns:
        The new class. Its ``iter_errors`` may raise :class:`PatternUncheckedError`.
    """
    known = validator_cls.VALIDATORS
    keywords: dict[str, Any] = {"pattern": _pattern}

    if "patternProperties" in known:
        keywords["patternProperties"] = _pattern_properties

    def additional(validator: Any, value: Any, instance: Any, schema: Any) -> Iterator[ValidationError]:
        """The ``additionalProperties`` keyword, on the properties no pattern matches."""
        patterns = schema.get("patternProperties")
        if isinstance(patterns, Mapping) and validator.is_type(instance, "object"):
            instance = {
                name: item
                for name, item in instance.items()
                if not any(pattern_found(pattern, name) for pattern in patterns)
            }
            schema = {key: item for key, item in schema.items() if key != "patternProperties"}
        yield from known["additionalProperties"](validator, value, instance, schema) or ()

    def unevaluated(validator: Any, value: Any, instance: Any, schema: Any) -> Iterator[ValidationError]:
        """The ``unevaluatedProperties`` keyword, unless patterns decide what is evaluated."""
        if validator.is_type(instance, "object") and _holds_key(schema, "patternProperties"):
            raise PatternUncheckedError("unevaluatedProperties with patternProperties is not checked here")
        yield from known["unevaluatedProperties"](validator, value, instance, schema) or ()

    if "additionalProperties" in known:
        keywords["additionalProperties"] = additional
    if "unevaluatedProperties" in known:
        keywords["unevaluatedProperties"] = unevaluated
    return extend(validator_cls, keywords)
