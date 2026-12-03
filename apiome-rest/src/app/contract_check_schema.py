"""A bare payload against a schema of the spec — SCT-9.2 (#7477). Pure.

A schema check **is a JSON Schema validation of the payload**; there is no operation, media type or
direction. It answers with the findings, strictness profiles and ignore rules every contract check
has (:mod:`app.contract_check_findings`, :func:`app.contract_check_policy.judge_schema`):

* ``payload.schema`` — the payload breaks a keyword of the schema. An error in every profile.
* ``payload.undeclared`` — provider reading: the payload has a property the schema neither declares
  nor rules on. ``strict`` refuses it, as ``additionalProperties: false`` would; the other profiles do
  not report it (``off``). Found per whole value by :mod:`app.contract_check_extras`.
* ``payload.target`` — the version no longer has the schema a saved case names.

Two readings (the ones a response has, SCT-2.3):

* **provider** (the default) — the schema as written. ``readOnly`` / ``writeOnly`` and ``format`` are
  annotations, and a ``oneOf`` is judged as JSON Schema judges it, ``discriminator`` or not.
* **consumer** — the payload lists what the consumer relies on: ``required`` is lifted, and a
  property the schema neither declares nor explicitly allows is ``payload.schema`` in every profile.

A missing property and a refused extra one are each reported at the property itself (``/id``), one
finding per property. Pointers in findings are into the payload, and spec pointers into the document
the user wrote (Swagger 2.0 included).

A schema that cannot be used — one it reaches is not valid JSON Schema, or a ``$ref`` leaves the
document — leaves the payload **unchecked** with the reason, never passed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from difflib import get_close_matches
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple
from urllib.parse import unquote

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from .bounded_validation import ValidationBudgetError, check_validation_budget
from .change_taxonomy_enum import json_pointer_escape
from .contract_check_extras import ExtraProperties, ObjectExtras
from .contract_check_findings import Finding, Unchecked
from .contract_check_policy import SchemaRef
from .contract_check_response import CONSUMER, MODES, PROVIDER
from .contract_check_schema_report import SchemaReportRun
from .contract_check_swagger import SwaggerPointers, is_swagger2
from .openapi_request_rules import value_at
from .openapi_spec_schema import COMPONENT_SCHEMAS_POINTER, SpecSchemas
from .pact_oas_schema import REQUEST, RESPONSE, ProviderSchemas, pointer_tokens
from .schema_instance_validation import InstanceFinding, validate_json_instance
from .schema_validation import DRAFT_2020_12

__all__ = ["MAX_UNDECLARED", "SchemaCheck", "SchemaChecker"]

#: The most undeclared properties one check lists; the rest are counted in an unchecked part.
MAX_UNDECLARED = 500

#: The keys of a schema whose value is data, so a ``$ref`` in it is not a reference.
_DATA_KEYS = frozenset({"const", "default", "enum", "example", "examples"})


@dataclass(frozen=True)
class SchemaCheck:
    """The check of one payload against one schema, before a policy is applied.

    Attributes:
        schema: The schema, as the user wrote it.
        mode: The reading used (``provider`` or ``consumer``).
        found: Whether the version has the schema. When not, the one finding is ``payload.target``.
        findings: The findings at their default severity, in deterministic order.
            ``payload.undeclared`` is ``off`` here: only
            :func:`app.contract_check_policy.judge_schema` decides whether it is reported.
        unchecked: What could not be checked, with the reason.
        checked: The parts that were checked (empty when nothing was).
        undeclared_unchecked: What the search for ``payload.undeclared`` left out. It matters only to a
            profile that reports the code, so the policy decides whether it is shown.
    """

    schema: SchemaRef
    mode: str
    found: bool = True
    findings: List[Finding] = field(default_factory=list)
    unchecked: List[Unchecked] = field(default_factory=list)
    checked: List[str] = field(default_factory=list)
    undeclared_unchecked: List[Unchecked] = field(default_factory=list)


class SchemaChecker:
    """Checks payloads against the schemas of one OpenAPI 3.x or Swagger 2.0 document.

    Build it once per document and check any number of payloads; the document is never mutated.
    """

    def __init__(self, document: Mapping[str, Any]) -> None:
        """Read a document.

        Args:
            document: The parsed document (see :func:`app.openapi_spec_schema.is_openapi_document`).
        """
        self.spec = SpecSchemas(document)
        self._swagger = SwaggerPointers(document) if is_swagger2(document) else None
        self._unusable: Dict[str, Optional[str]] = {}
        self._read: Dict[str, Tuple[Optional[str], List[str]]] = {}

    def spec_pointer(self, pointer: str) -> str:
        """A pointer of the checked document, in the document the user wrote."""
        return self._swagger.translate(pointer) if self._swagger else pointer

    def check(self, schema: str, payload: Any, *, mode: str = PROVIDER) -> SchemaCheck:
        """Check a payload against a schema.

        Args:
            schema: A component schema's name, or — when it starts with ``/`` — the JSON Pointer of a
                schema in the document as it is read (the OpenAPI 3.0 rewrite of a Swagger 2.0 one).
            payload: The parsed JSON payload.
            mode: ``provider`` (the default) or ``consumer``.

        Returns:
            The check; judge it with :func:`app.contract_check_policy.judge_schema`.

        Raises:
            ValueError: When ``mode`` is not a reading.
        """
        if mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}, not {mode!r}")
        target = self.spec.at(schema) if schema.startswith("/") else self.spec.named(schema)
        if target is None:
            return self._missing(schema, mode)
        prefix = f"{COMPONENT_SCHEMAS_POINTER}/"
        tail = target.pointer[len(prefix) :] if target.pointer.startswith(prefix) else ""
        name = pointer_tokens(target.pointer)[-1] if tail and "/" not in tail else None
        ref = SchemaRef(pointer=self.spec_pointer(target.pointer), name=name)
        run = _Run(self.spec.schemas, self.spec_pointer, mode)
        reason = self._unusable_reason(target.pointer)
        if reason is not None:
            run.skip("body", "", f"the schema cannot be used, so the payload was not checked: {reason}", target.pointer)
        else:
            run.run(target.pointer, payload)
        return SchemaCheck(
            schema=ref,
            mode=mode,
            findings=run.sorted_findings(),
            unchecked=run.sorted_unchecked(),
            checked=run.checked,
            undeclared_unchecked=run.undeclared_unchecked,
        )

    def _missing(self, schema: str, mode: str) -> SchemaCheck:
        """The check of a saved case whose schema the version no longer has.

        Args:
            schema: The name or pointer the case holds.
            mode: The reading.

        Returns:
            A check with one ``payload.target`` finding, naming the closest schemas there are.
        """
        pointer = schema.startswith("/")
        names = self.spec.names()
        close = [] if pointer else get_close_matches(schema, names, n=3)
        hint = f"; did you mean {', '.join(repr(name) for name in close)}?" if close else ""
        where = schema if pointer else f"{COMPONENT_SCHEMAS_POINTER}/{json_pointer_escape(schema)}"
        written = self.spec_pointer(where)
        finding = Finding.of(
            "payload.target",
            f"this version has no schema '{schema}'{hint}",
            exchange_pointer="",
            spec_pointer=written,
            expected=None if pointer else names,
            actual=schema,
        )
        ref = SchemaRef(pointer=written, name=None if pointer else schema)
        return SchemaCheck(schema=ref, mode=mode, found=False, findings=[finding])

    def _unusable_reason(self, site: str) -> Optional[str]:
        """Why a schema cannot be used: one it reaches inside the document is not valid JSON Schema.

        The validator looks only at the ``$ref`` it is handed, so a malformed schema behind it
        (``required: "id"``) would otherwise give wrong findings, or none.

        Args:
            site: The schema's pointer.

        Returns:
            The reason, or ``None`` when every schema it reaches is valid.
        """
        if site not in self._unusable:
            self._unusable[site] = _first_invalid(self.spec.schemas, site, self._read)
        return self._unusable[site]


def _first_invalid(
    schemas: ProviderSchemas, site: str, read: Dict[str, Tuple[Optional[str], List[str]]]
) -> Optional[str]:
    """The first schema, through local references, that is not valid JSON Schema 2020-12.

    Args:
        schemas: The document's schemas.
        site: Where to start.
        read: What was found at each schema already read, by pointer (what is wrong with it, and the
            schemas it refers to). Filled in place, so schemas that share others read them once.

    Returns:
        What is wrong and where, or ``None``.

    Raises:
        ValidationBudgetError: When a time budget is active and runs out.
    """
    seen: Set[str] = set()
    pending = [site]
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        check_validation_budget()
        if current not in read:
            node = schemas.node(current, normalized=True)
            wrong = None
            try:
                Draft202012Validator.check_schema(node)
            except SchemaError as exc:
                inside = "".join(f"/{json_pointer_escape(str(token))}" for token in exc.absolute_path)
                wrong = f"{current}{inside} is not valid JSON Schema ({exc.message})"
            read[current] = (wrong, _local_refs(node))
        problem, refs = read[current]
        if problem is not None:
            return problem
        pending.extend(refs)
    return None


def _local_refs(schema: Any) -> List[str]:
    """The pointers of the local ``$ref``\\ s a schema holds, data keywords left out."""
    found: List[str] = []
    stack = [(schema, True)]
    while stack:
        node, keywords = stack.pop()
        if isinstance(node, list):
            stack.extend((item, True) for item in node)
        elif isinstance(node, dict):
            ref = node.get("$ref")
            if keywords and isinstance(ref, str) and ref.startswith("#/"):
                found.append(unquote(ref[1:]))
            for key, child in node.items():
                if keywords and (key in _DATA_KEYS or key.startswith("x-")):
                    continue
                # Under `properties` and its like the keys are names, not keywords.
                stack.append((child, not (keywords and key in _NAME_MAPS)))
    return found


#: Keywords whose value maps names to schemas.
_NAME_MAPS = frozenset({"$defs", "definitions", "dependentSchemas", "patternProperties", "properties"})


class _Run(SchemaReportRun):
    """The check of one payload against one schema."""

    schema_code = "payload.schema"

    def __init__(self, schemas: ProviderSchemas, spec_pointer: Callable[[str], str], mode: str) -> None:
        """Bind a check to a document and a reading.

        Args:
            schemas: The document's schemas.
            spec_pointer: Maps a pointer of the checked document into the one the user wrote.
            mode: The reading.
        """
        consumer = mode == CONSUMER
        super().__init__(schemas, spec_pointer, side=RESPONSE if consumer else REQUEST, consumer=consumer)
        # As written, a oneOf two branches satisfy is broken whatever the discriminator says.
        self.discriminator_decides = consumer
        self.body_noun = "the payload"
        self.undeclared_unchecked: List[Unchecked] = []
        self._extras = ExtraProperties(schemas, self.side)
        self._found: Dict[Tuple[str, str], Dict[str, ObjectExtras]] = {}

    def run(self, site: str, payload: Any) -> None:
        """Validate the payload, then look for what the schema says nothing about.

        Args:
            site: The schema's pointer.
            payload: The payload.
        """
        outcome = self.schemas.validate(self.side, site, payload, closed=self.consumer)
        if outcome is None:
            reason = self._why_not_validated(site, payload)
            self.skip("body", "", f"the schema cannot be used, so the payload was not checked: {reason}", site)
            return
        self.mark("body")
        findings, total = outcome
        self._report(findings, site, payload, "", "", True, depth=0, branch=None)
        if findings and not self.findings and not self.consumer:
            self._report_plainly(findings, site)
        if total > len(findings):
            self.skip("body", "", f"only the first {len(findings)} of {total:,} schema problems are listed", site)
        if self.consumer:
            self._skip_notes()
            return
        before = list(self.unchecked)
        self._report_undeclared(site, payload)
        self._skip_notes()
        self.undeclared_unchecked, self.unchecked = self.unchecked[len(before) :], before

    def _skip_notes(self) -> None:
        """Record what the search for extra properties left out."""
        for pointer, reason, spec in self._extras.notes:
            self.skip("body", pointer, reason, spec)

    def _report_plainly(self, findings: Sequence[InstanceFinding], site: str) -> None:
        """Report validator findings as they are, when none could be told by its branch.

        Args:
            findings: The validator findings (at least one: the payload is invalid).
            site: The schema's pointer.
        """
        for finding in findings:
            at = f" at {finding.pointer}" if finding.pointer else ""
            self.add(
                self.schema_code,
                f"{self.body_noun}{at} does not satisfy its schema ({finding.keyword}): {finding.message}",
                finding.pointer,
                self.schemas.locate(site, pointer_tokens(finding.schema_pointer)),
                expected=finding.expected,
                actual=finding.actual,
                keyword=finding.keyword,
            )

    def _why_not_validated(self, site: str, payload: Any) -> str:
        """Why the validator could not judge the payload.

        Args:
            site: The schema's pointer.
            payload: The payload.

        Returns:
            One sentence: the validator's diagnostics, or the error it stopped with.

        Raises:
            ValidationBudgetError: When the time budget ran out, which says nothing of the schema.
        """
        try:
            result = validate_json_instance(
                self.schemas.reference(self.side, site),
                payload,
                dialect=DRAFT_2020_12,
                retrieve=self.schemas.retriever(self.side),
            )
        except ValidationBudgetError:
            raise
        except Exception as exc:  # noqa: BLE001 - a malformed schema raises from inside a keyword
            return f"{type(exc).__name__}: {exc}"
        return "; ".join(diagnostic.message for diagnostic in result.diagnostics) or "it could not be evaluated"

    # -----------------------------------------------------------------------------------------
    # Missing and extra properties, one finding each
    # -----------------------------------------------------------------------------------------

    def _report_missing(self, names: List[str], spec: str, container: Any, at: str, where: str, within: str) -> None:
        """Report each missing property at its own pointer, with what the schema expects of it.

        Args:
            names: The missing properties.
            spec: The pointer of the ``required`` keyword.
            container: The object that leaves them out.
            at: `` at /pointer`` of the object.
            where: Its payload pointer.
            within: The branch, for messages (or empty).
        """
        owner = spec.rsplit("/", 1)[0]
        declared = self.schemas.declared_properties(owner) or set()
        unknown = [name for name in container if name not in declared] if isinstance(container, dict) else []
        for name in names:
            types = self.property_types(owner, name)
            kind = f" ({' or '.join(sorted(types))})" if types else ""
            close = get_close_matches(name, unknown, n=1) if declared else []
            hint = f"; it has '{close[0]}', which the schema does not declare" if close else ""
            self.add(
                self.schema_code,
                f"{self.body_noun}{at} leaves out '{name}'{kind}, which the schema requires{within}{hint}",
                f"{where}/{json_pointer_escape(name)}",
                spec,
                expected={"required": name, "type": sorted(types)} if types else {"required": name},
                keyword="required",
            )

    def _report_extras(
        self, finding: InstanceFinding, spec: str, doc_site: str, root: Any, prefix: str, where: str, within: str
    ) -> bool:
        """Report each refused extra property at its own pointer.

        Args:
            finding: The ``additionalProperties`` / ``unevaluatedProperties`` finding.
            spec: The keyword's pointer, or its schema's when the consumer reading added it.
            doc_site: The schema the validation started at.
            root: The whole payload.
            prefix: The pointer of the value validated at ``doc_site``.
            where: The payload pointer of the object.
            within: The branch, for messages (or empty).

        Returns:
            True when reported, or when the consumer reading's closing refused only properties another
            schema of the same value rules on; False to report the validator's finding as it is.
        """
        written = self.schemas.node(spec)
        owner = spec.rsplit("/", 1)[0]
        container = value_at(root, pointer_tokens(where))
        if not spec.endswith(f"/{finding.keyword}"):
            found = self._extras_under(doc_site, root, prefix).get(where)
            if not self._extras.searched(where):
                return False  # The validator followed what the search could not: keep its word.
            for name in found.names if found else []:
                self._add_extra(name, found.declared if found else [], where, spec, finding.keyword, within)
            return True
        if not isinstance(container, dict):
            return False
        node = self.schemas.node(owner)
        if finding.keyword == "unevaluatedProperties":
            names = self._extras.refused(owner, where, container)
        elif written is False:
            names = [name for name in container if not ExtraProperties.declares(owner, node, name)]
        else:
            return False  # The value's own problem, reported where the value is.
        listed = node.get("properties") if isinstance(node, dict) else None
        declared = sorted(str(name) for name in listed) if isinstance(listed, dict) else []
        for name in names:
            self._add_extra(name, declared, where, spec, finding.keyword, within)
        return bool(names)

    def _add_extra(self, name: str, declared: List[str], where: str, spec: str, keyword: str, within: str) -> None:
        """Record a refused extra property."""
        self.add(
            self.schema_code,
            f"{self.body_noun} has '{name}'{_place(where)}, which the schema does not allow{within}{_known(declared)}",
            f"{where}/{json_pointer_escape(name)}",
            spec,
            expected=declared or None,
            keyword=keyword,
        )

    def _extras_under(self, doc_site: str, root: Any, prefix: str) -> Dict[str, ObjectExtras]:
        """The undeclared properties of one value by payload pointer, searched once."""
        key = (doc_site, prefix)
        if key not in self._found:
            value = value_at(root, pointer_tokens(prefix))
            self._found[key] = {entry.pointer: entry for entry in self._extras.find(doc_site, value, prefix)}
        return self._found[key]

    def _report_undeclared(self, site: str, payload: Any) -> None:
        """Provider reading: report every property the schema says nothing about.

        Args:
            site: The schema's pointer.
            payload: The payload.
        """
        entries = list(self._extras_under(site, payload, "").values())
        listed = 0
        for entry in entries:
            for name in entry.names:
                listed += 1
                if listed > MAX_UNDECLARED:
                    continue
                self.add(
                    "payload.undeclared",
                    f"{self.body_noun} has '{name}'{_place(entry.pointer)}, which the schema does not declare"
                    f"{_known(entry.declared)}",
                    f"{entry.pointer}/{json_pointer_escape(name)}",
                    entry.spec_pointer,
                    expected=entry.declared or None,
                )
        if listed > MAX_UNDECLARED:
            reason = f"only the first {MAX_UNDECLARED} of {listed:,} undeclared properties are listed"
            self.skip("body", "", reason, site)


def _place(pointer: str) -> str:
    """Where an object is, for messages (nothing for the payload itself)."""
    return f" at {pointer}" if pointer else ""


def _known(declared: List[str]) -> str:
    """The properties a schema declares, for messages: at most ten."""
    if not declared:
        return ""
    more = ", …" if len(declared) > 10 else ""
    return f"; it declares {', '.join(repr(name) for name in declared[:10])}{more}"
