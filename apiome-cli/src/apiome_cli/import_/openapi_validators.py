"""The ``openapi-spec-validator`` classes the CLI validates with (#7686).

The library judges each ``pattern`` with Python's ``re``: it reports valid ECMAScript patterns as
errors, and a ``default`` checked against a backtracking pattern never finishes. These subclasses
differ only in that: patterns follow :mod:`apiome_cli.schema_patterns`. There is one per OpenAPI
family, chosen by the document's own version.
"""

from __future__ import annotations

import re
from functools import partial
from typing import Any, Callable, Iterator

from jsonschema.exceptions import ValidationError
from openapi_spec_validator import (
    OpenAPIV2SpecValidator,
    OpenAPIV30SpecValidator,
    OpenAPIV31SpecValidator,
    OpenAPIV32SpecValidator,
)
from openapi_spec_validator.shortcuts import get_validator_cls

from apiome_cli.schema_patterns import PatternUncheckedError, pattern_format_checker, pattern_safe


def _default_validator(base: Any) -> Any:
    """``base`` (checks a ``default`` against its schema) with patterns read as ECMAScript."""

    class DefaultValidator(base):
        value_validator_cls = pattern_safe(base.value_validator_cls)
        value_validator_format_checker = pattern_format_checker(base.value_validator_format_checker)

        def __call__(self, schema: Any, value: Any) -> Iterator[ValidationError]:
            """Yield the errors of ``value``; none when a pattern gives no answer."""
            try:
                yield from super().__call__(schema, value)
            except (PatternUncheckedError, re.error):
                # re.error: a subschema with its own $schema is checked by a stock validator.
                return

    return DefaultValidator


def _schema_validator(base: Any) -> Any:
    """``base`` (checks a Schema Object against its meta-schema) with patterns read as ECMAScript."""
    if hasattr(base, "schema_validator_format_checker"):  # 3.1 and later: one checker, any dialect

        class DialectSchemaValidator(base):
            schema_validator_format_checker = pattern_format_checker(base.schema_validator_format_checker)

        return DialectSchemaValidator

    class SchemaValidator(base):
        def _get_schema_checker(self, schema: Any, schema_value: Any) -> Callable[[Any], None]:
            """``check_schema`` with the ``regex`` format of :mod:`apiome_cli.schema_patterns`."""
            return partial(
                self.schema_validator_cls.check_schema,
                format_checker=pattern_format_checker(self.schema_validator_cls.FORMAT_CHECKER),
            )

    return SchemaValidator


def _pattern_aware(base: Any) -> Any:
    """The spec validator ``base`` with its ``default`` and ``schema`` checks replaced."""
    keywords = base.keyword_validators

    class SpecValidator(base):
        keyword_validators = {
            **keywords,
            "default": _default_validator(keywords["default"]),
            "schema": _schema_validator(keywords["schema"]),
        }

    return SpecValidator


_SPEC_VALIDATORS = {
    base: _pattern_aware(base)
    for base in (
        OpenAPIV2SpecValidator,
        OpenAPIV30SpecValidator,
        OpenAPIV31SpecValidator,
        OpenAPIV32SpecValidator,
    )
}


def spec_validator_for(spec: dict[str, Any]) -> Any:
    """The validator class for the OpenAPI or Swagger version ``spec`` declares.

    Args:
        spec: The parsed document.

    Returns:
        A class for ``openapi_spec_validator.validate(cls=…)``.

    Raises:
        ValidatorDetectError: The document declares no supported version.
    """
    return _SPEC_VALIDATORS[get_validator_cls(spec)]
