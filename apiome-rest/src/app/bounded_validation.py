"""A hard time budget for JSON Schema validation — SCT-7.5 (#7416).

``jsonschema`` cannot be interrupted: one ``pattern`` that backtracks, or ``uniqueItems`` over a long
list of mixed types, can hold a worker for minutes. Behind a credential that is a bounded risk; on an
anonymous route it is a way to stop the service. Inside :func:`bounded_validation` every validator
built by :func:`app.schema_instance_validation.validate_json_instance`:

* checks the budget before **each keyword**, so a deep or wide schema stops at the deadline;
* runs ``pattern`` and ``patternProperties`` on the :mod:`regex` engine, whose matching has a real
  timeout (:data:`MATCH_TIMEOUT_SECONDS`, or what is left of the budget);
* compares ``uniqueItems`` by canonical JSON instead of pair by pair.

Out of time raises :class:`ValidationBudgetError` and marks the budget ``expired``, so a caller
whose inner layers swallow exceptions can still refuse the whole answer. Outside the context manager
nothing changes.
"""

from __future__ import annotations

import json
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Dict, Iterator, Optional

import regex
from jsonschema.exceptions import ValidationError
from jsonschema.validators import extend

__all__ = [
    "MATCH_TIMEOUT_SECONDS",
    "ValidationBudget",
    "ValidationBudgetError",
    "bounded_validation",
    "bounded_validator",
    "check_validation_budget",
    "pattern_found",
]

#: The longest one regular-expression match may run.
MATCH_TIMEOUT_SECONDS = 0.25


class ValidationBudgetError(TimeoutError):
    """Validation ran out of its time budget."""


class ValidationBudget:
    """What is left of one validation's time.

    Attributes:
        expired: Whether anything ran out of time; the result is then incomplete.
    """

    def __init__(self, seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
        """Start the budget.

        Args:
            seconds: How long validation may take.
            clock: A monotonic clock (seconds), for tests.
        """
        self._clock = clock
        self._deadline = clock() + seconds
        self.expired = False

    def remaining(self) -> float:
        """The seconds left.

        Returns:
            A positive number.

        Raises:
            ValidationBudgetError: When none are.
        """
        left = self._deadline - self._clock()
        if left <= 0:
            self.expired = True
            raise ValidationBudgetError("validation ran out of time")
        return left

    def search(self, pattern: str, text: str) -> bool:
        """Whether a pattern matches somewhere in a text, within the budget.

        Args:
            pattern: The schema's regular expression.
            text: The text.

        Returns:
            Whether it matches.

        Raises:
            ValidationBudgetError: When the match takes too long.
        """
        try:
            return regex.search(pattern, text, timeout=min(self.remaining(), MATCH_TIMEOUT_SECONDS)) is not None
        except ValidationBudgetError:
            raise
        except TimeoutError as exc:
            self.expired = True
            raise ValidationBudgetError("a pattern took too long to match") from exc


_active: ContextVar[Optional[ValidationBudget]] = ContextVar("validation_budget", default=None)


@contextmanager
def bounded_validation(seconds: float) -> Iterator[ValidationBudget]:
    """Give every JSON Schema validation in the block one shared time budget.

    Args:
        seconds: The budget.

    Yields:
        The budget; read ``expired`` after the work.
    """
    budget = ValidationBudget(seconds)
    token = _active.set(budget)
    try:
        yield budget
    finally:
        _active.reset(token)


def check_validation_budget() -> None:
    """Stop when the active budget, if any, has run out: for validation work outside a validator.

    Raises:
        ValidationBudgetError: When a budget is active and no time is left.
    """
    budget = _active.get()
    if budget is not None:
        budget.remaining()


def _canonical(value: Any) -> Any:
    """A value with JSON-equal numbers made identical (``1.0`` → ``1``), for comparing as text."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, list):
        return [_canonical(item) for item in value]
    if isinstance(value, dict):
        return {key: _canonical(item) for key, item in value.items()}
    return value


def pattern_found(pattern: str, text: str) -> bool:
    """Whether a schema's pattern matches somewhere in a text, within the active budget if any.

    Args:
        pattern: The regular expression.
        text: The text.

    Returns:
        Whether it matches.

    Raises:
        ValidationBudgetError: When a budget is active and runs out.
    """
    budget = _active.get()
    return re.search(pattern, text) is not None if budget is None else budget.search(pattern, text)


def bounded_validator(validator_cls: Any) -> Any:
    """The validator class to use now: bounded inside :func:`bounded_validation`, unchanged outside.

    Args:
        validator_cls: A ``jsonschema`` validator class.

    Returns:
        The class.
    """
    budget = _active.get()
    if budget is None:
        return validator_cls

    def timed(keyword: Callable[..., Any]) -> Callable[..., Any]:
        """A keyword that checks the budget first."""

        def check(validator: Any, value: Any, instance: Any, schema: Any) -> Iterator[ValidationError]:
            budget.remaining()
            yield from keyword(validator, value, instance, schema) or ()

        return check

    def match_names(schema: Any, instance: Any) -> None:
        """Time a schema's ``patternProperties`` against the instance before ``jsonschema`` runs them."""
        patterns = schema.get("patternProperties") if isinstance(schema, dict) else None
        if isinstance(patterns, dict) and isinstance(instance, dict):
            for pattern in patterns:
                for name in instance:
                    budget.search(pattern, name)

    def named(keyword: Callable[..., Any]) -> Callable[..., Any]:
        """A keyword that runs the schema's ``patternProperties`` patterns itself."""

        def check(validator: Any, value: Any, instance: Any, schema: Any) -> Iterator[ValidationError]:
            match_names(schema, instance)
            yield from keyword(validator, value, instance, schema) or ()

        return check

    def pattern(validator: Any, value: Any, instance: Any, schema: Any) -> Iterator[ValidationError]:
        """``pattern``, with a timeout."""
        del schema
        if validator.is_type(instance, "string") and not budget.search(value, instance):
            yield ValidationError(f"{instance!r} does not match {value!r}")

    def unique_items(validator: Any, value: Any, instance: Any, schema: Any) -> Iterator[ValidationError]:
        """``uniqueItems``, in linear time."""
        del schema
        if value and validator.is_type(instance, "array"):
            if len({json.dumps(_canonical(item), sort_keys=True) for item in instance}) != len(instance):
                yield ValidationError(f"{instance!r} has non-unique elements")

    keywords: Dict[str, Any] = dict(validator_cls.VALIDATORS)
    for name in ("patternProperties", "additionalProperties", "unevaluatedProperties"):
        if name in keywords:
            keywords[name] = named(keywords[name])
    keywords["pattern"] = pattern
    keywords["uniqueItems"] = unique_items
    return extend(validator_cls, {name: timed(keyword) for name, keyword in keywords.items()})
