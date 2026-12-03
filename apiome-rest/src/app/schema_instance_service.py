"""The schema instance-validation service — IXH-5.1 (#5113).

Orchestrates the one question the endpoint exists to answer: *does this payload satisfy the
schema at this reference?* Everything hard lives in the pieces this module composes —

* :mod:`app.schema_reference` turns the URL's reference into a schema (project version, catalog
  revision, or type-registry type);
* :mod:`app.intake_resource_guard` bounds the submitted payload before anything parses it;
* :mod:`app.schema_instance_validation` validates JSON with deterministic, ordered findings and
  bounded, cycle-safe ``$ref`` resolution;
* :mod:`app.xml_instance_validation` dispatches XML through the external-linter adapter seam.

— and this module owns the request/response contract that stitches them together.

**Failure shape.** A payload the service *cannot* check is not an HTTP error: the response is a
200 carrying ``ok = false``, ``valid = null``, and a stable
:mod:`app.intake_error_taxonomy` code with remediation — the same convention the IXH-2.1
pre-flight and IXH-3.1 preview manifest use, so a caller keys off the code rather than parsing
exception strings. Only *addressing* faults are HTTP errors: an unparseable reference is a 400,
a reference to something the tenant cannot see is a 404, a reference that resolves to material no
schema can be derived from is a 422.

**``valid`` is never guessed.** It is ``true`` only when a validator ran and found nothing,
``false`` only when a validator ran and found something, and ``null`` whenever no validator ran.
A deployment without ``xmllint`` therefore reports "not checked", never "fine".

Nothing here writes: no job, no revision, no audit row. The service is a pure read plus a
sandboxed subprocess for the XML path.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from .bounded_validation import ValidationBudgetError
from .contract_local_document import LocalDocument
from .import_source_pipeline import build_job_error
from .intake_resource_guard import (
    IntakeLimitError,
    guard_document_size,
    guard_document_text,
    guard_parsed_document,
    resolve_guard_profile,
)
from .models import SpecImportJobError
from .schema_instance_validation import (
    DEFAULT_MAX_FINDINGS,
    MAX_FINDINGS_CEILING,
    InstanceFinding,
    ValidationDiagnostic,
    validate_json_instance,
)
from .schema_local_document import resolve_local_schema
from .schema_reference import (
    ResolvedSchema,
    SchemaReferenceError,
    parse_schema_reference,
    resolve_schema_reference,
)
from .xml_instance_validation import validate_xml_instance

__all__ = [
    "MEDIA_TYPE_JSON",
    "MEDIA_TYPE_XML",
    # Re-exported so a route can catch the addressing fault without a second import.
    "SchemaReferenceError",
    "RequestFaultError",
    "SchemaInstanceValidationRequest",
    "SchemaInstanceValidationResponse",
    "SchemaSourceInfo",
    "SchemaSuggestion",
    "SchemaSuggestions",
    "json_instance",
    "not_serviceable",
    "resolve_instance_schema",
    "validate_resolved_instance",
    "validate_schema_instance",
]

MEDIA_TYPE_JSON = "application/json"
MEDIA_TYPE_XML = "application/xml"


class SchemaInstanceValidationRequest(BaseModel):
    """A payload to check against the schema named in the URL.

    Exactly one of ``instance`` and ``instance_text`` must be supplied. ``instance`` is the
    convenient form for a JSON payload a caller already holds as a value; ``instance_text`` is
    the exact-bytes form, and the only form an XML payload can take.
    """

    model_config = ConfigDict(extra="forbid")

    instance: Optional[Any] = Field(
        default=None,
        description=(
            "The payload as an already-parsed JSON value. Mutually exclusive with "
            "``instance_text``. Sending an explicit ``null`` here validates the JSON value "
            "``null``, which is a legitimate instance."
        ),
    )
    instance_text: Optional[str] = Field(
        default=None,
        description=(
            "The payload as raw text — JSON or XML, per ``media_type``. Mutually exclusive "
            "with ``instance``, and required for XML."
        ),
    )
    media_type: Literal["application/json", "application/xml"] = Field(
        default=MEDIA_TYPE_JSON,
        description="How ``instance_text`` should be read. XML requires ``instance_text``.",
    )
    max_findings: int = Field(
        default=DEFAULT_MAX_FINDINGS,
        ge=1,
        le=MAX_FINDINGS_CEILING,
        description="Cap on returned findings; the true total is always reported separately.",
    )
    assert_formats: bool = Field(
        default=False,
        description=(
            "Assert JSON Schema ``format`` rather than treating it as an annotation. Off by "
            "default: ``format`` is an annotation in every modern draft, and checkers whose "
            "optional dependency is absent are skipped silently, so an asserted-format pass is "
            "weaker evidence than a keyword pass."
        ),
    )
    pointer: Optional[str] = Field(
        default=None,
        max_length=2000,
        description=(
            "An RFC 6901 JSON Pointer to a schema of the version's OpenAPI document — or of its JSON Schema "
            "file, for a version imported from one — for a schema that has "
            "no name: `/paths/~1orders/post/requestBody/content/application~1json/schema`. It goes with a "
            "version reference (`project/{project_slug}/{version}`, `catalog/{item}/{version}`) in place of the "
            "type segment. `GET …/targets` lists them. A pointer to anything but a schema is refused."
        ),
    )
    profile: Optional[Literal["strict", "balanced", "lenient"]] = Field(
        default=None,
        description=(
            "Ask for a Contracts `report` under this strictness profile. `balanced` when only `mode` or "
            "`ignore` is sent."
        ),
    )
    mode: Optional[Literal["provider", "consumer"]] = Field(
        default=None,
        description=(
            "Ask for a Contracts `report` with this reading: `provider` (the schema as written, the default) or "
            "`consumer` (the payload lists what the consumer relies on: `required` is lifted, and a property the "
            "schema neither declares nor allows is an error)."
        ),
    )
    ignore: Optional[List[Dict[str, Any]]] = Field(
        default=None,
        max_length=500,
        description=(
            "Ask for a Contracts `report` with these ignore rules: `code`, `pointer`, `schema` (a component name "
            "or a pointer), a required `reason` and an optional `expires`. They change the report only."
        ),
    )

    spec_document: Optional[LocalDocument] = Field(
        default=None,
        description=(
            "A spec file to check against that is not imported: an OpenAPI 3.x, Swagger 2.0 or JSON Schema "
            "document, as `POST …/contracts/check` takes it. The reference is then `local` or "
            "`local/{schema name}`. It is read in memory for this request and never stored."
        ),
    )

    detect: bool = Field(
        default=False,
        description=(
            "Find the schema (SCT-9.12): try the JSON payload against every named schema and answer with a ranked "
            "`suggestions`. The reference then names a whole version (`project/{project_slug}/{version}`, "
            "`catalog/{item}/{version}`, or `local` with `spec_document`), without a type segment or `pointer`. "
            "Nothing is picked: `valid` is `null` and the `report`, which is always there, is `unchecked`."
        ),
    )

    @property
    def wants_report(self) -> bool:
        """Whether the answer has a Contracts report (SCT-9.3): one of its three options, or ``detect``, is set."""
        return self.detect or self.profile is not None or self.mode is not None or self.ignore is not None


class SchemaSourceInfo(BaseModel):
    """What the reference actually resolved to, echoed back so a caller can confirm it."""

    model_config = ConfigDict(extra="forbid")

    kind: str = Field(description="``project``, ``catalog``, ``registry``, or ``local`` (a ``spec_document``).")
    source_format: Optional[str] = Field(
        default=None, description="Import-source format key the schema derives from."
    )
    dialect: Optional[str] = Field(
        default=None, description="JSON Schema dialect the schema was validated under."
    )
    projected: bool = Field(
        description=(
            "Whether the schema was projected from the canonical model rather than used as "
            "stored. `false` for a registry type, and for a type of an OpenAPI 3.x or Swagger "
            "2.0 revision, which is checked against the schema the revision's OpenAPI document "
            "holds (every keyword the spec writes is enforced), and for a type of a revision imported "
            "from a JSON Schema file, which is checked against that file. `true` for other formats."
        )
    )
    coordinates: Dict[str, Any] = Field(
        default_factory=dict,
        description="Resolved coordinates — artifact id, revision id, version label, type key.",
    )


class SchemaSuggestion(BaseModel):
    """One named schema a payload was tried against — SCT-9.12 (#7487)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="The schema's name (``Order``).")
    ref: Optional[str] = Field(
        default=None,
        description="The reference that names it, to validate against it. ``null`` when only ``pointer`` does.",
    )
    pointer: Optional[str] = Field(
        default=None,
        description=(
            "Its JSON Pointer in the OpenAPI document or the JSON Schema file (empty for the file's own schema); "
            "``null`` for another format."
        ),
    )
    verdict: Literal["passed", "failed", "unchecked"] = Field(
        description="The verdict a check against this schema gives, under the request's profile, reading and rules."
    )
    errors: int = Field(description="How many findings are errors. Ignored ones are not counted.")
    findings: int = Field(description="How many findings there are. Ignored ones are not counted.")
    declared_properties: int = Field(description="How many of the payload's properties the schema declares.")
    payload_properties: int = Field(
        description="How many properties the payload has, in the objects the schema describes."
    )
    accepts_nearly_anything: bool = Field(
        description="Whether the schema constrains no value beyond being an object or an array. Such schemas rank last."
    )
    confident: bool = Field(
        description=(
            "Whether the payload passed, the schema does not accept nearly anything, and it declares more than half "
            "of the payload's properties. Never true for an empty object. Several schemas may be."
        )
    )
    reason: Optional[str] = Field(default=None, description="For ``unchecked``: what could not be checked.")


class SchemaSuggestions(BaseModel):
    """What ``detect`` found."""

    model_config = ConfigDict(extra="forbid")

    tried: int = Field(description="How many named schemas the payload was tried against: all there are.")
    schemas: List[SchemaSuggestion] = Field(
        description=(
            "The best 20, in a deterministic order: schemas that accept nearly anything last; passed, then no error "
            "but not checked in full, then with errors, then not checked; fewest findings; most of the payload's "
            "properties declared; name."
        )
    )


class SchemaInstanceValidationResponse(BaseModel):
    """The verdict on one payload."""

    model_config = ConfigDict(extra="forbid")

    ok: bool = Field(description="Whether the request was serviceable at all.")
    valid: Optional[bool] = Field(
        default=None,
        description=(
            "``true`` when a validator ran and found nothing, ``false`` when it ran and found "
            "something, ``null`` when no validator ran — never a stand-in for a pass."
        ),
    )
    validated: bool = Field(
        description="Whether a validator actually executed over the instance."
    )
    validator: Optional[str] = Field(
        default=None,
        description="Which validator ran (``jsonschema/2020-12``, ``xmllint.validate``).",
    )
    schema_ref: str = Field(description="The schema reference exactly as it was requested.")
    media_type: str = Field(description="How the instance was read.")
    source: Optional[SchemaSourceInfo] = Field(
        default=None, description="What the reference resolved to."
    )
    findings: List[InstanceFinding] = Field(
        default_factory=list,
        description=(
            "Ways the instance failed the schema, in a deterministic order: by instance "
            "pointer (array indices numerically), then schema pointer, keyword, and message."
        ),
    )
    total_findings: int = Field(
        default=0,
        description="How many findings existed before ``max_findings`` truncation.",
    )
    truncated: bool = Field(
        default=False, description="Whether ``findings`` was cut short by ``max_findings``."
    )
    diagnostics: List[ValidationDiagnostic] = Field(
        default_factory=list,
        description=(
            "Conditions that limited the check — an unresolvable ``$ref``, a bound that "
            "tripped, a source scalar with no JSON Schema equivalent, a missing toolchain. "
            "Never failures of the instance itself."
        ),
    )
    # ``SpecImportJobError`` is the shared carrier for an intake-taxonomy code, not an
    # import-only shape: reusing it keeps one error contract (and one builder) across every
    # surface that speaks the taxonomy, rather than minting a lookalike per endpoint.
    error: Optional[SpecImportJobError] = Field(
        default=None,
        description="Populated when ``ok`` is false: stable taxonomy code plus remediation.",
    )
    report: Optional[Dict[str, Any]] = Field(
        default=None,
        description=(
            "The Contracts verdict on the payload. Present only when `profile`, `mode` or `ignore` was sent. An "
            "entry of `apiome.contract.check-report/v1` with `kind: schema` and `target` (`name`, `pointer`) in "
            "place of an operation: `verdict` (`passed`, `failed` or `unchecked`), `profile`, `mode`, `findings` "
            "(`code`, `severity`, `exchangePointer` into the payload, `specPointer`, `specFragment`, …), "
            "`unchecked`, `expiredIgnores`, `counts` and, when there is something to say, `reason`. Every kind "
            "of schema is judged: one of an OpenAPI document or a JSON Schema file and a registry type as "
            "written; an Avro type and a Protobuf message in their JSON form, by the schema's own language "
            "(`specPointer` is then a path through its parts: `/types/shop.Order/fields/2/type`, "
            "`/messages/shop.Order/fields/id`); an XML payload by its XSD; any other format through a "
            "projection. Where part of a schema constrained nothing — a source scalar with no JSON Schema "
            "equivalent, a type set cut short — that part is listed in `unchecked` and the verdict is "
            "`unchecked`, never `passed`. Messages and reasons of these formats start with the format's name."
        ),
    )

    suggestions: Optional[SchemaSuggestions] = Field(
        default=None, description="The schemas the payload fits. Present only with ``detect``."
    )

    def to_json(self) -> Dict[str, Any]:
        """The response body: ``report`` and ``suggestions`` are left out, not ``null``, when not asked for."""
        absent = {name for name in ("report", "suggestions") if getattr(self, name) is None}
        return self.model_dump(mode="json", by_alias=True, exclude=absent or None)


async def validate_schema_instance(
    schema_ref: str,
    request: SchemaInstanceValidationRequest,
    *,
    tenant_id: str,
) -> SchemaInstanceValidationResponse:
    """Validate one payload against the schema at ``schema_ref``.

    Args:
        schema_ref: The reference from the URL path (see :mod:`app.schema_reference`).
        request: The payload and options.
        tenant_id: The caller's authenticated tenant; every schema lookup is scoped to it.

    Returns:
        The :class:`SchemaInstanceValidationResponse`.

    Raises:
        SchemaReferenceError: When the reference is malformed (400), names nothing visible
            (404), or resolves to material no schema can be derived from (422). The route maps
            its ``status_code`` straight through; every *other* failure is a 200 with
            ``ok = false``.
    """
    resolved = resolve_instance_schema(schema_ref, request, tenant_id=tenant_id)
    return await validate_resolved_instance(schema_ref, request, resolved)


def resolve_instance_schema(
    schema_ref: str, request: SchemaInstanceValidationRequest, *, tenant_id: str
) -> ResolvedSchema:
    """The schema a request names: its reference, and its ``pointer`` when it has one.

    Args:
        schema_ref: The reference from the URL path.
        request: The request (only ``pointer`` and ``spec_document`` are read).
        tenant_id: The caller's authenticated tenant.

    Returns:
        The resolved schema.

    Raises:
        SchemaReferenceError: As :func:`validate_schema_instance`.
        CheckError: 413 or 422 for a ``spec_document`` that is too large or cannot be read.
    """
    if request.spec_document is not None:
        return resolve_local_schema(schema_ref, request.spec_document, pointer=request.pointer)
    reference = parse_schema_reference(schema_ref)
    return resolve_schema_reference(reference, tenant_id=tenant_id, pointer=request.pointer)


async def validate_resolved_instance(
    schema_ref: str, request: SchemaInstanceValidationRequest, resolved: ResolvedSchema
) -> SchemaInstanceValidationResponse:
    """Validate one payload against a schema that is already resolved.

    Args:
        schema_ref: The reference as requested, echoed back.
        request: The payload and options.
        resolved: The schema (:func:`resolve_instance_schema`).

    Returns:
        The response, without a Contracts ``report`` (:mod:`app.schema_check_service` adds it).
    """
    reference = resolved.reference
    source = SchemaSourceInfo(
        kind=reference.kind,
        source_format=resolved.source_format,
        dialect=resolved.dialect,
        projected=resolved.projected,
        coordinates=resolved.coordinates,
    )

    if request.media_type == MEDIA_TYPE_XML:
        return await _validate_xml(schema_ref, request, resolved, source)
    return _validate_json(schema_ref, request, resolved, source)


# ===========================================================================
# Per-media-type paths
# ===========================================================================


def _validate_json(
    schema_ref: str,
    request: SchemaInstanceValidationRequest,
    resolved: ResolvedSchema,
    source: SchemaSourceInfo,
) -> SchemaInstanceValidationResponse:
    """Run the JSON path: guard, parse if needed, validate, and shape the response."""
    try:
        instance = json_instance(request)
    except RequestFaultError as fault:
        return not_serviceable(schema_ref, request, source, fault.code, str(fault))

    if resolved.document is None:
        return not_serviceable(
            schema_ref,
            request,
            source,
            "FORMAT_MISMATCH",
            "This reference resolves to an XML schema, which cannot validate a JSON payload. "
            "Send the instance as XML (`media_type: application/xml`), or reference a "
            "JSON-schema-backed type.",
        )

    try:
        result = validate_json_instance(
            resolved.document,
            instance,
            dialect=resolved.dialect,
            base_uri=resolved.base_uri,
            retrieve=resolved.retrieve,
            max_findings=request.max_findings,
            assert_formats=request.assert_formats,
        )
    except ValidationBudgetError:
        raise
    except Exception as exc:  # noqa: BLE001 - see below
        # A schema reached through a `$ref` is not looked at before the run, so a malformed one
        # (`required: "id"`) raises from inside a keyword. The payload was not checked, and the
        # response says so rather than failing the request.
        return SchemaInstanceValidationResponse(
            ok=True,
            valid=None,
            validated=False,
            validator=None,
            schema_ref=schema_ref,
            media_type=request.media_type,
            source=source,
            diagnostics=[
                *resolved.diagnostics,
                ValidationDiagnostic(
                    code="INPUT_SEMANTIC_INVALID",
                    message=(
                        "The stored schema is not a valid JSON Schema and cannot validate "
                        f"anything: {type(exc).__name__}: {exc}"
                    ),
                ),
            ],
        )
    return SchemaInstanceValidationResponse(
        ok=True,
        valid=result.valid,
        validated=result.validated,
        validator=result.validator,
        schema_ref=schema_ref,
        media_type=request.media_type,
        source=source.model_copy(update={"dialect": result.dialect}),
        findings=result.findings,
        total_findings=result.total_findings,
        truncated=result.truncated,
        diagnostics=[*resolved.diagnostics, *result.diagnostics],
    )


async def _validate_xml(
    schema_ref: str,
    request: SchemaInstanceValidationRequest,
    resolved: ResolvedSchema,
    source: SchemaSourceInfo,
) -> SchemaInstanceValidationResponse:
    """Run the XML path: guard, then dispatch through the external-linter adapter seam."""
    text = request.instance_text
    if not isinstance(text, str) or not text.strip():
        return not_serviceable(
            schema_ref,
            request,
            source,
            "INPUT_EMPTY",
            "An XML instance must be sent as `instance_text`, and must not be empty.",
        )
    try:
        _guard_text(text)
    except RequestFaultError as fault:
        return not_serviceable(schema_ref, request, source, fault.code, str(fault))

    if not resolved.xml_schema_text:
        return not_serviceable(
            schema_ref,
            request,
            source,
            "FORMAT_MISMATCH",
            "This reference does not resolve to an XML schema, so an XML payload cannot be "
            "checked against it. Send the instance as JSON (`media_type: application/json`), "
            "or reference an XSD- or WSDL-backed revision.",
        )

    result = await validate_xml_instance(
        resolved.xml_schema_text, text, max_findings=request.max_findings
    )
    return SchemaInstanceValidationResponse(
        ok=True,
        valid=result.valid,
        validated=result.validated,
        validator=result.validator,
        schema_ref=schema_ref,
        media_type=request.media_type,
        source=source.model_copy(update={"dialect": None}),
        findings=result.findings,
        total_findings=result.total_findings,
        truncated=result.truncated,
        diagnostics=[*resolved.diagnostics, *result.diagnostics],
    )


# ===========================================================================
# Instance intake
# ===========================================================================


class RequestFaultError(Exception):
    """A payload-level fault that becomes a 200 with ``ok = false``, not an HTTP error."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def json_instance(request: SchemaInstanceValidationRequest) -> Any:
    """Return the JSON value to validate, applying the intake guards on the way.

    Args:
        request: The incoming request.

    Returns:
        The parsed JSON instance.

    Raises:
        RequestFaultError: When neither or both instance forms were supplied, when the text is not
            JSON, or when an intake guard trips.
    """
    supplied = request.model_fields_set
    has_value = "instance" in supplied
    has_text = "instance_text" in supplied and request.instance_text is not None
    if has_value and has_text:
        raise RequestFaultError(
            "INPUT_SEMANTIC_INVALID",
            "Send either `instance` or `instance_text`, not both.",
        )
    if not has_value and not has_text:
        raise RequestFaultError(
            "INPUT_EMPTY",
            "Send the payload to validate as either `instance` or `instance_text`.",
        )

    if has_value:
        # An already-parsed value skipped the text guards, so it is bounded here. Only *size*
        # needs the text form (serializing is the only way to measure what was really sent);
        # the alias-expansion guard has nothing to do — a value decoded from JSON carries no
        # aliases — and depth is checked exactly on the value itself just below.
        try:
            serialized = json.dumps(request.instance, default=str)
        except (TypeError, ValueError) as exc:
            raise RequestFaultError(
                "INPUT_MALFORMED", f"The instance is not JSON-serializable: {exc}"
            ) from exc
        try:
            guard_document_size(
                serialized, source_label="instance", limits=resolve_guard_profile()
            )
        except IntakeLimitError as exc:
            raise RequestFaultError(exc.code, str(exc)) from exc
        _guard_value(request.instance)
        return request.instance

    text = request.instance_text or ""
    _guard_text(text)
    try:
        parsed = json.loads(text)
    except ValueError as exc:
        raise RequestFaultError(
            "INPUT_MALFORMED", f"The instance text is not valid JSON: {exc}"
        ) from exc
    _guard_value(parsed)
    return parsed


def _guard_text(text: str) -> None:
    """Apply the pre-parse intake guards (size, alias expansion, depth) to raw payload text."""
    try:
        guard_document_text(text, source_label="instance", limits=resolve_guard_profile())
    except IntakeLimitError as exc:
        raise RequestFaultError(exc.code, str(exc)) from exc


def _guard_value(parsed: Any) -> None:
    """Apply the exact post-parse depth, entity, and $ref guards to a parsed payload."""
    try:
        guard_parsed_document(parsed, source_label="instance", limits=resolve_guard_profile())
    except IntakeLimitError as exc:
        raise RequestFaultError(exc.code, str(exc)) from exc


def not_serviceable(
    schema_ref: str,
    request: SchemaInstanceValidationRequest,
    source: SchemaSourceInfo,
    code: str,
    message: str,
) -> SchemaInstanceValidationResponse:
    """Build the ``ok = false`` response: nothing was checked, and the code says why."""
    return SchemaInstanceValidationResponse(
        ok=False,
        valid=None,
        validated=False,
        validator=None,
        schema_ref=schema_ref,
        media_type=request.media_type,
        source=source,
        error=build_job_error(code, message),
    )
