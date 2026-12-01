"""What the request and response checks share — SCT-2.2 (#7379) / SCT-2.3 (#7380). Pure.

:class:`CheckRun` is the base of one check of one side of an exchange: it records findings
(their spec pointers mapped into the document the user wrote — Swagger 2.0 included), the parts
it could not check, the parts it did, and it turns deserialized text into the JSON values a
schema describes before validating them.

SCT-2.6 (#7383) adds :meth:`CheckRun.apply_body_plan`, which turns the plan of a body read by
:mod:`app.contract_check_bodies` (XML, text, binary, line-based streams) into findings, and
:func:`run_xml_schema_validation`, which runs the ``xmllint`` check of an XML body against the
revision's XML Schema from synchronous code.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, List, Optional, Sequence, Set

from .contract_check_bodies import BodyPlan
from .contract_check_findings import Finding, Unchecked, sort_findings
from .contract_check_styles import SHAPE_ARRAY, SHAPE_OBJECT, SHAPE_PRIMITIVE
from .openapi_request_rules import text_readings
from .pact_matching_rules import schema_types
from .pact_oas_schema import ProviderSchemas
from .xml_instance_validation import XmlValidationResult, validate_xml_instance

__all__ = ["CheckRun", "XmlSchemaValidator", "run_xml_schema_validation", "shape_of"]

#: Validates an XML instance against an XML Schema: ``(schema text, instance text) → result``.
XmlSchemaValidator = Callable[[str, str], XmlValidationResult]

#: The most XML Schema findings one body reports.
_MAX_XML_FINDINGS = 50


def run_xml_schema_validation(schema_text: str, instance_text: str) -> XmlValidationResult:
    """Validate an XML body against an XML Schema with ``xmllint``, from synchronous code.

    Args:
        schema_text: The revision's XML Schema (XSD, or a WSDL carrying one).
        instance_text: The XML body.

    Returns:
        The result; ``valid`` is ``None`` when the tool did not judge the body (missing
        ``xmllint``, a timeout, a schema that does not compile).
    """
    coroutine = validate_xml_instance(schema_text, instance_text, max_findings=_MAX_XML_FINDINGS)
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    with ThreadPoolExecutor(max_workers=1) as pool:  # called from inside an event loop
        return pool.submit(asyncio.run, coroutine).result()


def shape_of(types: Optional[Set[str]]) -> str:
    """The serialization shape a schema's types call for.

    Args:
        types: The schema's types, or ``None``.

    Returns:
        ``array``, ``object`` or ``primitive``.
    """
    if types and "array" in types:
        return SHAPE_ARRAY
    if types and "object" in types:
        return SHAPE_OBJECT
    return SHAPE_PRIMITIVE


class CheckRun:
    """One check of one side of an exchange: what it found, skipped and checked."""

    def __init__(self, schemas: ProviderSchemas, spec_pointer: Callable[[str], str]) -> None:
        """Start a check.

        Args:
            schemas: The spec's schemas.
            spec_pointer: Maps a pointer of the checked document into the document the user
                wrote (identity for OpenAPI 3.x; the Swagger 2.0 map otherwise).
        """
        self.schemas = schemas
        self.index = schemas.index
        self._translate = spec_pointer
        self.findings: List[Finding] = []
        self.unchecked: List[Unchecked] = []
        self.checked: List[str] = []
        #: How messages name the body ("the request body"); an item's label is added while a
        #: streamed body's items are validated ("the request body (line 3)").
        self.body_noun = "the body"

    # -----------------------------------------------------------------------------------------
    # Recording
    # -----------------------------------------------------------------------------------------

    def add(
        self,
        code: str,
        message: str,
        exchange_pointer: str,
        spec_pointer: str,
        *,
        expected: Any = None,
        actual: Any = None,
        keyword: Optional[str] = None,
    ) -> None:
        """Record a finding, its spec pointer mapped into the document the user wrote.

        Args:
            code: A registered rule code.
            message: One sentence.
            exchange_pointer: JSON Pointer into the exchange.
            spec_pointer: JSON Pointer into the checked document.
            expected: What the spec asked for.
            actual: What was sent (``None`` for a credential).
            keyword: The failing JSON Schema keyword.
        """
        self.findings.append(
            Finding.of(
                code,
                message,
                exchange_pointer=exchange_pointer,
                spec_pointer=self._translate(spec_pointer),
                expected=expected,
                actual=actual,
                keyword=keyword,
            )
        )

    def skip(self, part: str, exchange_pointer: str, reason: str, spec_pointer: Optional[str] = None) -> None:
        """Record a part that could not be checked.

        Args:
            part: The part.
            exchange_pointer: JSON Pointer into the exchange.
            reason: Why.
            spec_pointer: JSON Pointer into the checked document, when relevant.
        """
        mapped = self._translate(spec_pointer) if spec_pointer is not None else None
        self.unchecked.append(Unchecked(part, exchange_pointer, reason, mapped))

    def mark(self, part: str) -> None:
        """Note that a part was checked.

        Args:
            part: The part.
        """
        if part not in self.checked:
            self.checked.append(part)

    def sorted_findings(self) -> List[Finding]:
        """The findings in their deterministic order, duplicates dropped.

        Returns:
            A new list.
        """
        return sort_findings(self.findings)

    def sorted_unchecked(self) -> List[Unchecked]:
        """The unchecked parts in a deterministic order.

        Returns:
            A new list.
        """
        return sorted(self.unchecked, key=lambda entry: (entry.exchange_pointer, entry.part, entry.reason))

    # -----------------------------------------------------------------------------------------
    # Values
    # -----------------------------------------------------------------------------------------

    def types(self, pointer: Optional[str]) -> Optional[Set[str]]:
        """The JSON types the schema at a pointer admits.

        Args:
            pointer: JSON Pointer of a schema, or ``None``.

        Returns:
            The types, or ``None`` when the schema does not say.
        """
        if pointer is None:
            return None
        return schema_types(self.schemas.node(self.schemas.follow(pointer), normalized=True))

    def property_types(self, site: str, name: str) -> Optional[Set[str]]:
        """The types of one property of an object schema.

        Args:
            site: The object schema's pointer.
            name: The property.

        Returns:
            The types, or ``None``.
        """
        found, _ = self.schemas.descend(site, [name])
        return self.types(found)

    def coerce(self, value: Any, site: str, shape: str) -> Any:
        """Turn deserialized text into the JSON value its schema describes.

        Args:
            value: A string, a list of strings or a map of strings.
            site: The schema's pointer.
            shape: The serialization shape.

        Returns:
            The value with numbers and booleans read where the schema calls for them.
        """
        if shape == SHAPE_ARRAY and isinstance(value, list):
            item_types = self.types(f"{self.schemas.follow(site)}/items")
            return [text_readings(str(item), item_types)[0] for item in value]
        if shape == SHAPE_OBJECT and isinstance(value, dict):
            return {key: text_readings(str(item), self.property_types(site, key))[0] for key, item in value.items()}
        return value

    def validate_readings(self, side: str, site: str, readings: Sequence[Any]) -> Optional[List[Any]]:
        """Validate the readings of one value and keep the best.

        Args:
            side: The schema view (:data:`app.pact_oas_schema.REQUEST` or ``RESPONSE``).
            site: The schema's pointer.
            readings: The JSON values the text may stand for, most specific first.

        Returns:
            The validator findings of the best reading (empty when one is valid), or ``None`` when
            the schema could not be evaluated.
        """
        best: Optional[List[Any]] = None
        for reading in readings:
            outcome = self.schemas.validate(side, site, reading)
            if outcome is None:
                return None
            findings, _ = outcome
            if best is None or len(findings) < len(best):
                best = findings
            if not findings:
                break
        return best or []

    # -----------------------------------------------------------------------------------------
    # Bodies beyond JSON and forms (SCT-2.6)
    # -----------------------------------------------------------------------------------------

    def apply_body_plan(
        self,
        plan: BodyPlan,
        code: str,
        validate: Callable[[Any, str, str], None],
        *,
        xml_schema: Optional[str] = None,
        xml_validator: Optional[XmlSchemaValidator] = None,
    ) -> None:
        """Turn a body plan into findings and unchecked parts.

        Args:
            plan: The plan from :func:`app.contract_check_bodies.plan_body`.
            code: The side's schema rule (``request.body.schema`` / ``response.body.schema``).
            validate: The side's validator, ``(value, schema pointer, exchange pointer)``.
            xml_schema: The revision's XML Schema, for :attr:`BodyPlan.xsd_text`.
            xml_validator: Runs the XML Schema check (default: :func:`run_xml_schema_validation`).
        """
        for where, reason, spec in plan.skips:
            self.skip("body", where, reason, spec)
        for problem in plan.problems:
            self.add(
                code,
                f"{self.body_noun} {problem.message}",
                plan.where,
                problem.spec_pointer,
                expected=problem.expected,
                actual=problem.actual,
                keyword=problem.keyword,
            )
        if plan.xsd_text is not None and xml_schema:
            self._check_xml_schema(plan, code, xml_schema, xml_validator or run_xml_schema_validation)
        noun = self.body_noun
        for item in plan.items:
            self.body_noun = f"{noun} ({item.label})" if item.label else noun
            try:
                validate(item.value, item.site, plan.where)
            finally:
                self.body_noun = noun

    def _check_xml_schema(self, plan: BodyPlan, code: str, xml_schema: str, validator: XmlSchemaValidator) -> None:
        """Validate an XML body against the revision's XML Schema.

        A validator that did not judge the body (no ``xmllint``, a timeout, a schema that does not
        compile) leaves the body unchecked with its reason — never passed.

        Args:
            plan: The plan (``xsd_text`` set).
            code: The side's schema rule.
            xml_schema: The XML Schema text.
            validator: The validator.
        """
        assert plan.xsd_text is not None
        result = validator(xml_schema, plan.xsd_text)
        site = plan.xsd_site or ""
        if result.valid is None:
            reasons = "; ".join(diagnostic.message for diagnostic in result.diagnostics)
            self.skip("body", plan.where, reasons or "the XML Schema validator did not judge the body", site)
            return
        for finding in result.findings:
            at = f" at {finding.pointer}" if finding.pointer else ""
            line = f" (line {finding.line})" if finding.line else ""
            self.add(
                code,
                f"{self.body_noun}{at} does not satisfy the revision's XML Schema{line}: {finding.message}",
                plan.where,
                site,
                keyword=finding.keyword or "xsd",
            )
