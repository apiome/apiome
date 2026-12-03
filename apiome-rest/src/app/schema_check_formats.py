"""Check a payload against a schema that is not OpenAPI — SCT-9.10 (#7485).

The Contracts report of the validate route (:mod:`app.schema_check_service`) reads a schema of an
OpenAPI document. A reference may resolve to something else, and each kind is checked in the way
that loses nothing of what its author wrote:

* **Registry type** — the stored JSON Schema, with the registry types it reaches, placed in one
  OpenAPI 3.1 document (:func:`app.jsonschema_as_openapi.as_openapi`) and checked by the engine every
  schema check uses. Check-only: a registry type belongs to no version, so no contract follows it.
* **Avro** — the JSON form of a value, against the type as the ``.avsc`` source declares it, by the
  walker a message check uses (SCT-8.1, :func:`app.contract_check_payload_formats.check_avro_value`).
* **Protobuf** — the proto3 JSON mapping, against the message type of the descriptors the version
  was imported from, by the reader a gRPC check uses (SCT-8.3,
  :meth:`app.contract_check_grpc.GrpcChecker.check_message`).
* **XSD / WSDL** — an XML payload, by the findings of the grammar's own validator. A JSON payload is
  left unchecked: an XML grammar says nothing about JSON.
* **Every other format** (GraphQL, Thrift, …) — the JSON Schema projected from the canonical model
  (:mod:`app.canonical_json_schema`). What the projection could not constrain — a source scalar
  with no JSON Schema equivalent, a type set cut short — becomes an **unchecked part**, and such a
  payload is never *passed*.

(A revision imported from a JSON Schema file is not here: it resolves to the file itself, as an
OpenAPI revision does — :mod:`app.schema_reference`.)

Every answer is a :class:`app.contract_check_schema.SchemaCheck` with ``payload.*`` findings, so
profiles, ignore rules and reports apply as they do to any schema check. Messages and reasons start
with the format's name.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Any, Dict, List, Mapping, Optional, Tuple
from urllib.parse import urldefrag, urljoin

from .contract_check_findings import RULES, Finding, Unchecked
from .contract_check_grpc import GRPC_SOURCE_FORMATS, DescriptorsUnusableError, GrpcChecker, grpc_source_of_model
from .contract_check_payload_formats import PayloadUnusableError, check_avro_value
from .contract_check_policy import SchemaRef
from .contract_check_schema import SchemaCheck, SchemaChecker
from .jsonschema_as_openapi import JsonSchemaError, as_openapi
from .schema_reference import KIND_REGISTRY, ResolvedSchema
from .schema_validation import REGISTRY_BASE_URL

__all__ = ["MAX_REGISTRY_TYPES", "FormatCheck", "check_in_format", "format_label"]

#: The most registry types one check reads (the type and those its ``$ref``s reach).
MAX_REGISTRY_TYPES = 100

#: The source formats whose captured source is an Avro schema.
AVRO_SOURCE_FORMATS = frozenset({"avro", "avsc"})

#: The ``grpc.*`` codes that are a convention, not the language: ``payload.convention``.
_CONVENTION_CODES = frozenset({"grpc.field.expected", "grpc.enum.undeclared"})

#: How messages name a format whose registry label says more, or less, than a schema check needs.
_LABELS = {
    "registry": "Registry type",
    "protobuf": "Protobuf",
    "grpc": "Protobuf",
    "connectrpc": "Protobuf",
    "avsc": "Avro",
}

#: The path a projected schema is read under.
_PROJECTION_PATH = "schema.json"


@dataclass(frozen=True)
class FormatCheck:
    """The check of a payload against a schema that is not OpenAPI.

    Attributes:
        check: The check; judge it with :func:`app.contract_check_policy.judge_schema`.
        document: The OpenAPI document the findings' spec pointers are into, for their
            ``specFragment``; ``None`` when they point into no JSON document.
        prefix: Where the schema starts in ``document``; pointers are told without it.
        held_back: Why the payload cannot be *passed* although no rule failed: part of the schema
            constrained nothing. ``None`` when every part was checked.
    """

    check: SchemaCheck
    document: Optional[Mapping[str, Any]] = None
    prefix: str = ""
    held_back: Optional[str] = None


def format_label(source_format: Optional[str]) -> str:
    """How messages name a source format (``avro`` → ``Avro``).

    Args:
        source_format: The format key of the resolved schema.

    Returns:
        The label; the key itself for a format the registry does not know, ``This format`` for none.
    """
    key = (source_format or "").strip()
    if not key:
        return "This format"
    if key.lower() in _LABELS:
        return _LABELS[key.lower()]
    try:
        from .format_capability_registry import capability_for  # noqa: PLC0415 - a label is cosmetic

        label = capability_for(key).label
    except Exception:  # noqa: BLE001 - never fail a check over a label
        return key
    return label if label and label.lower() != "unknown" else key


def check_in_format(resolved: ResolvedSchema, instance: Any, *, mode: str, xml: Any = None) -> FormatCheck:
    """Check a payload against a resolved schema that has no OpenAPI document.

    Args:
        resolved: The schema (:attr:`app.schema_reference.ResolvedSchema.spec_document` is ``None``).
        instance: The parsed JSON payload. Not read when ``xml`` is given.
        mode: ``provider`` or ``consumer``.
        xml: For an XML payload, the validate route's own answer
            (:class:`app.schema_instance_service.SchemaInstanceValidationResponse`).

    Returns:
        The check. A schema that cannot be used is unchecked with the reason, never passed.
    """
    label = format_label(resolved.source_format)
    if xml is not None:
        return _xml(resolved, xml, mode, label)
    if resolved.reference.kind == KIND_REGISTRY:
        return _registry(resolved, instance, mode, label)
    key = (resolved.source_format or "").lower()
    if resolved.xml_schema_text:
        reason = (
            f"{label}: this schema is an XML grammar, which says nothing about a JSON payload. Send the payload "
            "as XML (`media_type: application/xml`, `--media-type application/xml`) to check it."
        )
        return _unchecked(_named_ref(resolved, ""), mode, reason)
    if key in AVRO_SOURCE_FORMATS and resolved.source_text:
        return _avro(resolved, instance, mode, label)
    if key in GRPC_SOURCE_FORMATS or (resolved.model is not None and grpc_source_of_model(resolved.model) is not None):
        return _protobuf(resolved, instance, mode, "Protobuf")
    return _projected(resolved, instance, mode, label)


# ----------------------------------------------------------------------------------- helpers


def _type_name(resolved: ResolvedSchema) -> Optional[str]:
    """The name reports give the schema: the type's, else the registry type's."""
    name = resolved.coordinates.get("type_name") or resolved.coordinates.get("name")
    return str(name) if name else None


def _named_ref(resolved: ResolvedSchema, pointer: str) -> SchemaRef:
    """The schema as ignore rules and reports name it."""
    return SchemaRef(pointer=pointer, name=_type_name(resolved))


def _unchecked(ref: SchemaRef, mode: str, reason: str) -> FormatCheck:
    """A payload that was not checked at all, with the reason."""
    return FormatCheck(SchemaCheck(schema=ref, mode=mode, unchecked=[Unchecked("body", "", reason)]))


def _labelled(findings: List[Finding], label: str) -> List[Finding]:
    """Findings whose messages start with the format's name."""
    return [replace(finding, message=f"{label}: {finding.message}") for finding in findings]


# ----------------------------------------------------------------------------------- projection


def _projected(resolved: ResolvedSchema, instance: Any, mode: str, label: str) -> FormatCheck:
    """Check against the JSON Schema projected from the canonical model.

    Args:
        resolved: The schema; its ``document`` is the projection and its ``diagnostics`` what the
            projection could not constrain.
        instance: The payload.
        mode: The reading.
        label: The format's name.

    Returns:
        The check. Each diagnostic is an unchecked part, and holds the payload back from *passed*.
    """
    name = _type_name(resolved) or "Schema"
    if not isinstance(resolved.document, Mapping):
        return _unchecked(_named_ref(resolved, ""), mode, f"{label}: this reference resolves to no JSON schema.")
    try:
        files = as_openapi(_PROJECTION_PATH, {_PROJECTION_PATH: json.dumps(resolved.document)}, title=name)
    except JsonSchemaError as exc:  # pragma: no cover - the projection writes plain 2020-12
        return _unchecked(_named_ref(resolved, ""), mode, f"{label}: the schema cannot be used ({exc}).")
    check = SchemaChecker(files.document).check(files.root, instance, mode=mode)
    gaps = [
        Unchecked("body", "", f"{label}: {diagnostic.message}", diagnostic.pointer or None)
        for diagnostic in resolved.diagnostics
    ]
    check = replace(
        check,
        findings=_labelled(check.findings, label),
        unchecked=[*(replace(part, reason=f"{label}: {part.reason}") for part in check.unchecked), *gaps],
    )
    return FormatCheck(check, document=files.document, prefix=files.root, held_back=gaps[0].reason if gaps else None)


# ----------------------------------------------------------------------------------- registry


def _registry_members(resolved: ResolvedSchema) -> Tuple[Dict[str, str], bool]:
    """A registry type and the registry types it reaches, as files by registry path.

    Args:
        resolved: The registry type; its ``retrieve`` reads another one by URI, scoped to the
            caller's tenant.

    Returns:
        Path under the registry's base → JSON text, at most :data:`MAX_REGISTRY_TYPES` of them, and
        whether that bound left types unread. A ``$ref`` to anything else is left to the check,
        which then says the schema cannot be used.
    """
    root = resolved.reference.registry_path
    members: Dict[str, str] = {root: json.dumps(resolved.document)}
    pending = [(f"{REGISTRY_BASE_URL}{root}", resolved.document)]
    while pending and len(members) < MAX_REGISTRY_TYPES:
        location, document = pending.pop(0)
        base = document.get("$id") if isinstance(document, Mapping) and isinstance(document.get("$id"), str) else None
        for ref in _refs(document):
            uri = urldefrag(urljoin(urljoin(location, base or ""), ref)).url
            path = uri[len(REGISTRY_BASE_URL) :]
            if not uri.startswith(REGISTRY_BASE_URL) or not path or path in members:
                continue
            found = resolved.retrieve(uri) if resolved.retrieve is not None else None
            if isinstance(found, dict) and len(members) < MAX_REGISTRY_TYPES:
                members[path] = json.dumps(found)
                pending.append((uri, found))
    return members, bool(pending)


def _refs(node: Any) -> List[str]:
    """Every ``$ref`` string of a schema, in document order."""
    found: List[str] = []
    stack = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, Mapping):
            if isinstance(current.get("$ref"), str):
                found.append(current["$ref"])
            stack.extend(reversed(list(current.values())))
        elif isinstance(current, list):
            stack.extend(reversed(current))
    return found


def _registry(resolved: ResolvedSchema, instance: Any, mode: str, label: str) -> FormatCheck:
    """Check against a registry type, as it is stored."""
    name = _type_name(resolved) or "Schema"
    if not isinstance(resolved.document, Mapping):  # pragma: no cover - the reference would not resolve
        return _unchecked(_named_ref(resolved, ""), mode, f"{label}: no JSON Schema is stored for it.")
    members, cut = _registry_members(resolved)
    try:
        files = as_openapi(resolved.reference.registry_path, members, title=name, base=REGISTRY_BASE_URL)
    except JsonSchemaError as exc:
        return _unchecked(_named_ref(resolved, ""), mode, f"{label}: the stored schema cannot be used ({exc}).")
    check = SchemaChecker(files.document).check(files.root, instance, mode=mode)
    unchecked = [replace(part, reason=f"{label}: {part.reason}") for part in check.unchecked]
    held_back = None
    if cut:
        held_back = (
            f"{label}: this type reaches more than {MAX_REGISTRY_TYPES} registry types, and those past that "
            "number were not read, so values there were not checked."
        )
        unchecked.append(Unchecked("body", "", held_back))
    check = replace(check, unchecked=unchecked)
    return FormatCheck(check, document=files.document, prefix=files.root, held_back=held_back)


# ----------------------------------------------------------------------------------- Avro


def _avro(resolved: ResolvedSchema, instance: Any, mode: str, label: str) -> FormatCheck:
    """Check the JSON form of a value against a named type of the version's Avro schema."""
    wanted = str(resolved.coordinates.get("type_key") or resolved.coordinates.get("type_name") or "")
    ref = _named_ref(resolved, f"/types/{wanted}")
    try:
        found = check_avro_value(resolved.source_text, wanted, instance, complete=mode != "consumer")
    except PayloadUnusableError as exc:
        why = str(exc).replace("the payload's Avro schema", "the version's Avro schema")
        return _unchecked(ref, mode, f"{label}: {why}, so the payload was not checked.")
    if found is None:
        reason = (
            f"{label}: '{wanted}' is not a named type of the version's Avro schema (a record, an enum or a fixed), "
            "so a payload cannot be checked against it alone. Check against the record that holds it."
        )
        return _unchecked(ref, mode, reason)
    full, problems = found
    site = f"/types/{full}"
    findings = [
        Finding.of(
            "payload.schema",
            f"{label}: the payload{f' at {problem.pointer}' if problem.pointer else ''} {problem.message}",
            exchange_pointer=problem.pointer,
            spec_pointer=f"{site}{problem.schema_pointer}",
            expected=problem.expected,
            actual=problem.actual,
            keyword=problem.keyword,
        )
        for problem in problems
    ]
    return FormatCheck(SchemaCheck(schema=replace(ref, pointer=site), mode=mode, findings=findings, checked=["body"]))


# ----------------------------------------------------------------------------------- Protobuf


def _protobuf(resolved: ResolvedSchema, instance: Any, mode: str, label: str) -> FormatCheck:
    """Check the proto3 JSON form of a message against the version's descriptors."""
    wanted = str(resolved.coordinates.get("type_key") or resolved.coordinates.get("type_name") or "")
    ref = _named_ref(resolved, f"/messages/{wanted}")
    source = grpc_source_of_model(resolved.model) if resolved.model is not None else None
    try:
        if source is None:
            raise DescriptorsUnusableError("the version's source carries no compiled descriptors")
        checker = GrpcChecker(source)
    except DescriptorsUnusableError as exc:
        return _unchecked(ref, mode, f"{label}: {exc}, so the payload was not checked.")
    result = checker.check_message(wanted, instance, mode=mode)
    if result is None:
        reason = (
            f"{label}: '{wanted}' is not a message type of the version's descriptors (an enum or a map entry "
            "has no JSON form of its own). Check against the message that holds it."
        )
        return _unchecked(ref, mode, reason)
    findings: List[Finding] = []
    for finding in result.findings:
        rule = RULES["payload.convention" if finding.code in _CONVENTION_CODES else "payload.schema"]
        findings.append(
            replace(
                finding, code=rule.code, part=rule.part, severity=rule.severity, message=f"{label}: {finding.message}"
            )
        )
    unchecked = [replace(part, reason=f"{label}: {part.reason}") for part in result.unchecked]
    return FormatCheck(SchemaCheck(schema=ref, mode=mode, findings=findings, unchecked=unchecked, checked=["body"]))


# ----------------------------------------------------------------------------------- XML


def _xml(resolved: ResolvedSchema, answer: Any, mode: str, label: str) -> FormatCheck:
    """Tell the grammar validator's answer on an XML payload as a schema check.

    Args:
        resolved: The schema.
        answer: The validate route's answer on the payload.
        mode: The reading asked for. A grammar has one reading, so it changes nothing.
        label: The format's name.

    Returns:
        The check: one ``payload.schema`` finding per finding of the validator. A validator that
        did not run leaves the payload unchecked, with what it said.
    """
    # A grammar validates a whole document: the check names a type only when the reference does.
    ref = SchemaRef(pointer="", name=resolved.reference.type_name)
    if not answer.validated:
        said = "; ".join(item.message for item in answer.diagnostics) or "no XML validator ran"
        return _unchecked(ref, mode, f"{label}: the payload was not validated ({said}).")
    findings = []
    for item in answer.findings:
        at = f" (line {item.line})" if getattr(item, "line", None) else ""
        findings.append(
            Finding.of(
                "payload.schema",
                f"{label}: {item.message}{at}",
                exchange_pointer=item.pointer or "",
                spec_pointer=item.schema_pointer or "",
                expected=item.expected,
                actual=item.actual,
                keyword=item.keyword or None,
            )
        )
    unchecked = [Unchecked("body", "", f"{label}: {item.message}") for item in answer.diagnostics]
    if answer.truncated:
        left = answer.total_findings - len(answer.findings)
        unchecked.append(Unchecked("body", "", f"{label}: {left} more findings are not listed (`max_findings`)."))
    check = SchemaCheck(schema=ref, mode=mode, findings=findings, unchecked=unchecked, checked=["body"])
    # A diagnostic of a validator that did run (a schema it could not load in full) is a part left out.
    held_back = unchecked[0].reason if answer.diagnostics else None
    return FormatCheck(check, held_back=held_back)
