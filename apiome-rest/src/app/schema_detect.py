"""Find the schemas a payload fits — SCT-9.12 (#7487).

``POST …/schemas/{ref}/validate`` with ``detect`` takes a whole version (or a file sent with the request)
and a payload, checks the payload against every **named schema**, and ranks them. It suggests and never
picks: the report stays ``unchecked`` until the caller names one, as an ambiguous operation does.

**The order** is the same for the same input:

1. schemas that accept nearly anything come last (:func:`accepts_nearly_anything`), and are marked;
2. the payload passed; then no rule failed but part of the schema constrained nothing; then it has errors;
   then the schema could not be used, or says nothing about such a payload;
3. fewest findings, then most of the payload's properties declared, then the name.

A suggestion is **confident** when the payload passed, the schema is not one that accepts nearly anything,
and it declares more than half of the payload's properties. So ``{}``, ``[]`` and a bare string never have one:
whatever accepts them says nothing about what they are.

Every schema is judged as a check against it would be: an OpenAPI document or a JSON Schema file by
:class:`app.contract_check_schema.SchemaChecker`, any other format by
:func:`app.schema_check_formats.check_in_format`. All of them are tried within one time budget, or the request
is refused: a list of the schemas reached in time would hide the one that fits.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, Iterator, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import unquote

from .bounded_validation import ValidationBudgetError, bounded_validation, check_validation_budget
from .contract_check_extras import ExtraProperties
from .contract_check_findings import SEVERITY_ERROR, VERDICT_PASSED, VERDICT_UNCHECKED
from .contract_check_policy import CheckPolicy, ExchangeVerdict, judge_schema
from .contract_check_response import CONSUMER
from .contract_check_schema import SchemaCheck, SchemaChecker
from .contract_check_service import CODE_OVER_TIME_BUDGET, CODE_REQUEST_INVALID, CheckError
from .contract_local_spec import LOCAL_KIND, local_coordinates
from .jsonschema_as_openapi import JsonSchemaError, as_openapi
from .jsonschema_import_source import JSON_SCHEMA_FORMAT
from .openapi_document_walk import join_pointer
from .openapi_spec_schema import COMPONENT_SCHEMAS_POINTER, SpecSchemas
from .pact_oas_schema import REQUEST, RESPONSE, ProviderSchemas
from .schema_check_formats import check_in_format
from .schema_instance_service import SchemaInstanceValidationRequest, SchemaSourceInfo, SchemaSuggestion
from .schema_local_document import local_schema_name, read_local_schemas
from .schema_reference import (
    ResolvedRevisionModel,
    SchemaReferenceError,
    json_schema_files,
    parse_schema_reference,
    pointer_name,
    resolve_revision_model,
    resolve_revision_type,
    revision_spec_document,
)
from .schema_targets_service import type_lookup

__all__ = [
    "MAX_SUGGESTIONS",
    "VersionSchemas",
    "accepts_nearly_anything",
    "detection_reason",
    "read_version_schemas",
    "suggest_schemas",
]

#: The most suggestions an answer lists; the rest are counted.
MAX_SUGGESTIONS = 20

#: The most schema names a reason spells out.
_MAX_NAMED = 5

#: How deep a schema is followed to learn whether it constrains anything.
_MAX_DEPTH = 50

#: Keywords that describe a schema and constrain nothing.
_ANNOTATIONS: FrozenSet[str] = frozenset(
    {
        "$anchor", "$comment", "$defs", "$dynamicAnchor", "$id", "$schema", "default", "definitions", "deprecated",
        "description", "discriminator", "example", "examples", "externalDocs", "format", "nullable", "readOnly",
        "title", "writeOnly", "xml",
    }
)  # fmt: skip


@dataclass(frozen=True)
class _Named:
    """One named schema of a document.

    Attributes:
        name: Its name.
        ref: The reference that names it, or ``None`` when only ``pointer`` does.
        pointer: Its pointer in the document that is checked.
    """

    name: str
    ref: Optional[str]
    pointer: str


@dataclass(frozen=True)
class VersionSchemas:
    """The named schemas of a version, or of a file sent with the request, ready to be tried.

    Attributes:
        source: What the reference resolved to.
        document: The OpenAPI document that holds ``named``; ``None`` for a version of another format.
        prefix: Where the user's JSON Schema file starts in ``document``.
        named: The schemas of ``document``, by name.
        revision: For another format, the revision whose types are tried.
    """

    source: SchemaSourceInfo
    document: Optional[Mapping[str, Any]] = None
    prefix: str = ""
    named: Sequence[_Named] = ()
    revision: Optional[ResolvedRevisionModel] = None


# ------------------------------------------------------------------------------- what there is to try


def read_version_schemas(
    schema_ref: str, request: SchemaInstanceValidationRequest, *, tenant_id: str
) -> VersionSchemas:
    """Read the version, or the file, whose schemas a ``detect`` request asks to be tried.

    Args:
        schema_ref: The reference from the URL path: a whole version, or ``local`` with a ``spec_document``.
        request: The request.
        tenant_id: The caller's tenant.

    Returns:
        The schemas.

    Raises:
        SchemaReferenceError: 400 when the request names a schema already; 404 and 422 as the reference
            resolves; 422 when there is no named schema to try.
        CheckError: 413 or 422 for a ``spec_document`` that is too large or cannot be read.
    """
    if request.pointer is not None:
        raise _named_already()
    if request.spec_document is not None:
        if local_schema_name(schema_ref) is not None:
            raise _named_already()
        found = _local_schemas(request)
    else:
        reference = parse_schema_reference(schema_ref)
        if reference.type_name is not None:
            raise _named_already()
        revision = resolve_revision_model(reference, tenant_id=tenant_id)
        found = _revision_schemas(schema_ref.strip("/"), revision, tenant_id=tenant_id)
    types = [item for item in found.revision.api.types if item.key] if found.revision is not None else []
    if not found.named and not types:
        raise SchemaReferenceError("There is no named schema here to try the payload against.", status_code=422)
    return found


def _named_already() -> SchemaReferenceError:
    """The refusal of a ``detect`` request that names a schema."""
    return SchemaReferenceError(
        "`detect` looks for the schema, so name none: use `project/{project_slug}/{version}`, "
        "`catalog/{item}/{version}` or, with `spec_document`, `local`, and leave out `pointer`.",
        status_code=400,
    )


def _components(document: Mapping[str, Any]) -> Dict[str, str]:
    """The component schemas of a document: name → pointer. A name that holds no schema object is left out."""
    schemas = SpecSchemas(document)
    pointers = {name: join_pointer(COMPONENT_SCHEMAS_POINTER, name) for name in schemas.names()}
    return {name: pointer for name, pointer in pointers.items() if isinstance(schemas.schemas.node(pointer), Mapping)}


def _local_schemas(request: SchemaInstanceValidationRequest) -> VersionSchemas:
    """The schemas of the file sent with the request."""
    document = request.spec_document
    assert document is not None  # The caller asked.
    local = read_local_schemas(document)
    if local.json_schema:
        named = [_Named(name, f"{LOCAL_KIND}/{name}", pointer) for name, pointer in local.definitions.items()]
        named.append(_Named(local.title, LOCAL_KIND, local.prefix))
    else:
        named = [_Named(name, f"{LOCAL_KIND}/{name}", pointer) for name, pointer in _components(local.spec).items()]
    source = SchemaSourceInfo(
        kind=LOCAL_KIND,
        source_format=JSON_SCHEMA_FORMAT if local.json_schema else "openapi",
        projected=False,
        coordinates=local_coordinates(document, local.spec),
    )
    return VersionSchemas(source, local.spec, local.prefix, named)


def _revision_schemas(base: str, revision: ResolvedRevisionModel, *, tenant_id: str) -> VersionSchemas:
    """The schemas of a stored version.

    Args:
        base: The version's reference, as requested.
        revision: The resolved version.
        tenant_id: The caller's tenant.

    Returns:
        Those of its OpenAPI document or its JSON Schema file, else its types.

    Raises:
        SchemaReferenceError: 422 for a version whose schema is an XML grammar.
    """
    if revision.xml_schema_text is not None:
        raise SchemaReferenceError(
            "This version's schema is an XML grammar, which checks a whole document: there is no schema to look for. "
            "Send the payload as XML, without `detect`.",
            status_code=422,
        )
    document = revision_spec_document(revision, tenant_id=tenant_id)
    files = json_schema_files(revision) if document is None else None
    prefix = files.root if files is not None else ""
    pointers: Dict[str, str] = {}
    if document is not None:
        pointers = _components(document)
    elif files is not None:
        document = files.document
        pointers = {pointer_name(files.root): files.root, **files.definitions}
    source = SchemaSourceInfo(
        kind=revision.reference.kind,
        source_format=revision.source_format,
        projected=document is None,
        coordinates=revision.coordinates,
    )
    if document is None:
        return VersionSchemas(source, revision=revision)
    lookup = type_lookup(revision.api)
    named: List[_Named] = []
    for name, pointer in pointers.items():
        found = lookup.get(name)
        # A type's reference is read back by its name, then its key, and must land on this very schema.
        lands = found is not None and "/" not in found.key and (found.name == name or found.name not in pointers)
        named.append(_Named(name, f"{base}/{found.key}" if found is not None and lands else None, pointer))
    return VersionSchemas(source, document, prefix, named)


# ------------------------------------------------------------------------------- trying them


def suggest_schemas(
    schemas: VersionSchemas,
    schema_ref: str,
    payload: Any,
    *,
    policy: CheckPolicy,
    mode: str,
    time_budget_seconds: float,
) -> List[SchemaSuggestion]:
    """Try every named schema and rank them.

    Args:
        schemas: The schemas (:func:`read_version_schemas`).
        schema_ref: The version's reference, as requested.
        payload: The parsed JSON payload.
        policy: The profile and ignore rules each one is judged under.
        mode: The reading.
        time_budget_seconds: How long all of them may take together.

    Returns:
        One suggestion per schema, best first.

    Raises:
        CheckError: 413 ``contracts-check-over-time-budget`` when they are not all tried in time; 422 for a
            payload nested too deeply to check.
    """
    total = len(schemas.named)
    if schemas.revision is not None:
        total = sum(1 for item in schemas.revision.api.types if item.key)
    over_time = CheckError(
        413,
        CODE_OVER_TIME_BUDGET,
        f"The payload was not tried against all {total:,} schemas within {time_budget_seconds:g} seconds; nothing "
        "is answered. Name the schema to check against.",
        schemas=total,
    )
    ranked: List[Tuple[Tuple[Any, ...], SchemaSuggestion]] = []
    with bounded_validation(time_budget_seconds) as budget:
        try:
            tried = (
                _try_types(schemas.revision, schema_ref.strip("/"), payload, policy, mode)
                if schemas.revision is not None
                else _try_document(schemas, payload, policy, mode)
            )
            ranked.extend(tried)
        except ValidationBudgetError as exc:
            raise over_time from exc
        except RecursionError as exc:
            raise CheckError(422, CODE_REQUEST_INVALID, "The payload is nested too deeply to check.") from exc
    if budget.expired:
        raise over_time
    return [suggestion for _, suggestion in sorted(ranked, key=lambda item: item[0])]


def _try_document(
    schemas: VersionSchemas, payload: Any, policy: CheckPolicy, mode: str
) -> Iterator[Tuple[Tuple[Any, ...], SchemaSuggestion]]:
    """Try each schema of an OpenAPI document or a JSON Schema file."""
    checker = SchemaChecker(schemas.document or {})
    prefix = schemas.prefix
    for item in schemas.named:
        check_validation_budget()
        check = checker.check(item.pointer, payload, mode=mode)
        pointer = check.schema.pointer
        if prefix and (pointer == prefix or pointer.startswith(f"{prefix}/")):
            pointer = pointer[len(prefix) :]
        shape = _shape(checker.spec.schemas, item.pointer, payload, mode)
        yield _ranked(item.name, item.ref, pointer, check, judge_schema(check, policy), None, shape)


def _try_types(
    revision: ResolvedRevisionModel, base: str, payload: Any, policy: CheckPolicy, mode: str
) -> Iterator[Tuple[Tuple[Any, ...], SchemaSuggestion]]:
    """Try each type of a version of another format, in the way a check against it does."""
    for item in revision.api.types:
        if not item.key:
            continue
        check_validation_budget()
        resolved = resolve_revision_type(revision, item.key)
        found = check_in_format(resolved, payload, mode=mode)
        ref = f"{base}/{item.key}" if "/" not in item.key else None
        try:
            # What a type declares is read from its projection, whatever language judged the payload.
            members = {"schema.json": json.dumps(resolved.document)}
            files = as_openapi("schema.json", members, title=item.name or item.key)
            shape = _shape(ProviderSchemas(files.document), files.root, payload, mode)
        except JsonSchemaError:  # pragma: no cover - the projection writes plain 2020-12
            shape = (0, 0, False)
        verdict = judge_schema(found.check, policy)
        yield _ranked(item.name or item.key, ref, None, found.check, verdict, found.held_back, shape)


def _shape(schemas: ProviderSchemas, pointer: str, payload: Any, mode: str) -> Tuple[int, int, bool]:
    """What a schema says about a payload's properties.

    Returns:
        How many of them it declares, how many there are, and whether it accepts nearly anything.
    """
    side = RESPONSE if mode == CONSUMER else REQUEST
    declared, total = ExtraProperties(schemas, side).declared_count(pointer, payload)
    return declared, total, accepts_nearly_anything(schemas, pointer)


def _ranked(
    name: str,
    ref: Optional[str],
    pointer: Optional[str],
    check: SchemaCheck,
    verdict: ExchangeVerdict,
    held_back: Optional[str],
    shape: Tuple[int, int, bool],
) -> Tuple[Tuple[Any, ...], SchemaSuggestion]:
    """One tried schema as a suggestion, with its place in the order.

    Args:
        name: The schema's name.
        ref: The reference that names it.
        pointer: Its pointer in the user's document, when it has one.
        check: The check.
        verdict: The judged check.
        held_back: Why a payload no rule failed is still not *passed*.
        shape: From :func:`_shape`.

    Returns:
        The sort key and the suggestion.
    """
    declared, total, anything = shape
    counting = [finding for finding in verdict.findings if finding.ignored is None]
    errors = sum(1 for finding in counting if finding.severity == SEVERITY_ERROR)
    outcome = VERDICT_UNCHECKED if held_back is not None and verdict.verdict == VERDICT_PASSED else verdict.verdict
    if outcome == VERDICT_PASSED:
        group = 0
    elif errors:
        group = 2
    else:
        group = 1 if check.checked else 3
    suggestion = SchemaSuggestion(
        name=name,
        ref=ref,
        pointer=pointer,
        verdict=outcome,
        errors=errors,
        findings=len(counting),
        declared_properties=declared,
        payload_properties=total,
        accepts_nearly_anything=anything,
        confident=outcome == VERDICT_PASSED and not anything and declared * 2 > total,
        reason=(held_back or verdict.reason) if outcome == VERDICT_UNCHECKED else None,
    )
    return (anything, group, len(counting), -declared, name, ref or "", pointer or ""), suggestion


def detection_reason(suggestions: Sequence[SchemaSuggestion]) -> str:
    """Why the payload stays unchecked, with what it seems to fit.

    Args:
        suggestions: Every suggestion, best first.

    Returns:
        One or two sentences.
    """
    tried = f"{len(suggestions):,} schema{'' if len(suggestions) == 1 else 's'}"
    confident = [item.name for item in suggestions if item.confident]
    if not confident:
        return f"No schema was named. Of {tried} tried, none clearly fits this payload. Name one to check against it."
    more = f" and {len(confident) - _MAX_NAMED:,} more" if len(confident) > _MAX_NAMED else ""
    names = ", ".join(f"'{name}'" for name in confident[:_MAX_NAMED])
    return f"No schema was named. Of {tried} tried, the payload fits {names}{more}. Name one to check against it."


# ------------------------------------------------------------------------------- schemas that say nothing


def accepts_nearly_anything(schemas: ProviderSchemas, pointer: str) -> bool:
    """Whether a schema constrains no value beyond being an object or an array.

    ``{}``, ``{type: object}``, ``additionalProperties: true`` and an object whose properties are all optional
    and free are such schemas; one with a ``required`` property, a typed property or an ``enum`` is not.

    Args:
        schemas: The document's schemas.
        pointer: The schema's pointer.

    Returns:
        True for such a schema. ``anyOf`` / ``oneOf`` need one branch like that, ``allOf`` all of them.
    """
    return _open(schemas, pointer, {}, 0)


def _open(schemas: ProviderSchemas, pointer: str, seen: Dict[str, bool], depth: int) -> bool:
    """:func:`accepts_nearly_anything` for one schema below the one asked about.

    Args:
        schemas: The document's schemas.
        pointer: The schema's pointer.
        seen: The answers so far, so that a shared schema is read once. One still being read counts as
            open: a cycle adds no constraint of its own.
        depth: How far below the first schema this one is; past :data:`_MAX_DEPTH` it counts as constrained.

    Returns:
        Whether it constrains nothing.
    """
    if pointer in seen:
        return seen[pointer]
    check_validation_budget()
    seen[pointer] = True
    node = schemas.node(pointer, normalized=True)
    if isinstance(node, Mapping):
        seen[pointer] = depth < _MAX_DEPTH and _constrains_nothing(schemas, pointer, node, seen, depth + 1)
    else:
        seen[pointer] = node is True
    return seen[pointer]


def _constrains_nothing(
    schemas: ProviderSchemas, pointer: str, node: Mapping[str, Any], seen: Dict[str, bool], depth: int
) -> bool:
    """Whether no keyword of a schema object constrains a value (see :func:`_open` for the arguments)."""
    every: List[str] = []
    choices: List[List[str]] = []
    for key, value in node.items():
        if key in _ANNOTATIONS or key.startswith("x-"):
            continue
        if key == "type":
            if not {"object", "array"} & set(value if isinstance(value, list) else [value]):
                return False
        elif key == "required":
            if value != []:
                return False
        elif key == "$ref":
            if not isinstance(value, str) or not value.startswith("#/"):
                return False
            every.append(unquote(value[1:]))
        elif key in ("properties", "patternProperties") and isinstance(value, Mapping):
            every.extend(join_pointer(pointer, key, name) for name in value)
        elif key in ("allOf", "anyOf", "oneOf") and isinstance(value, list):
            members = [join_pointer(pointer, key, position) for position in range(len(value))]
            if key == "allOf":
                every.extend(members)
            else:
                choices.append(members)
        elif key in ("additionalProperties", "unevaluatedProperties", "items", "unevaluatedItems"):
            every.append(join_pointer(pointer, key))
        else:
            return False
    # What the schema itself says is read first, so most schemas are answered without following any other.
    return all(_open(schemas, at, seen, depth) for at in every) and all(
        any(_open(schemas, at, seen, depth) for at in members) for members in choices
    )
