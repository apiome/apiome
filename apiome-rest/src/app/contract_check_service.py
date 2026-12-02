"""Check exchanges against a version, statelessly — SCT-2.5 (#7382).

The service behind ``POST /v1/tenants/{tenant}/contracts/check``. It ties the check engine of
SCT-EPIC-2 together and stores nothing:

1. **The request** (:func:`parse_check_request`): a spec reference, the exchanges — an
   ``apiome.contract.exchange/v1`` document (or one exchange, or an array) in ``exchanges``, or raw
   text in ``input`` with an optional ``source`` (``json`` · ``har`` · ``http`` · ``curl``; detected
   when left out) — and the options ``profile``, ``mode``, ``ignore`` and ``base_path``.
2. **The spec** (:func:`load_spec`): ``project/{slug}/{version}`` or ``catalog/{item}/{version}``,
   where ``{version}`` is a version label (a draft's included), a revision id, ``latest`` (the
   newest revision) or ``latest-published`` (the newest published revision of a project). The
   revision's OpenAPI document as a workspace member reads it (drafts and ``x-private`` operations
   included) is what every exchange is checked against.
3. **The check** (:func:`check_exchanges`): each exchange is resolved to an operation (SCT-2.1),
   its request and response checked (SCT-2.2 / 2.3), and the profile and ignore rules applied
   (SCT-2.4). The whole batch is checked within ``contracts_check_time_budget_seconds`` or refused
   — never answered in part.
4. **The report**: one entry per exchange (verdict, resolution, findings), a summary (counts by
   verdict, by operation and by code), ``coverage`` (every operation of the version and how many
   exchanges reached it) and the expired ignore rules. :mod:`app.contract_check_report` renders the
   same report as JUnit, Markdown and SARIF.

Every refusal is a :class:`CheckError` with a stable ``code``; the route turns it into the error
envelope (``detail: {code, message, …}``).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Literal, Mapping, Optional, Sequence, Tuple

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .contract_check_common import XmlSchemaValidator
from .contract_check_findings import (
    DEFAULT_PROFILE,
    SEVERITY_ERROR,
    VERDICT_FAILED,
    VERDICT_PASSED,
    VERDICT_UNCHECKED,
    VERDICTS,
)
from .contract_check_policy import CheckPolicy, PolicyError, judge_exchange, parse_ignore_rules
from .contract_check_request import RequestChecker
from .contract_check_resolve import OperationIndex, resolve_exchanges
from .contract_check_response import PROVIDER, ResponseChecker
from .contract_credentials import mask_target
from .contract_exchange import ExchangeParseError, parse_exchange_json
from .contract_exchange_sources import parse_exchange_input
from .contract_local_document import LocalDocument
from .export_source import ExportSourceError, resolve_revision_id
from .rendered_documents import KIND_OPENAPI_MEMBERS, rendered_document
from .schema_reference import (
    KIND_CATALOG,
    KIND_REGISTRY,
    LATEST_VERSION_TOKEN,
    SchemaReference,
    SchemaReferenceError,
    load_reference_artifact,
    parse_schema_reference,
    resolve_revision_model,
)
from .xml_instance_validation import XML_SCHEMA_SOURCE_FORMATS

__all__ = [
    "CODE_INPUT_UNREADABLE",
    "CODE_LIMIT_EXCEEDED",
    "CODE_OVER_TIME_BUDGET",
    "CODE_POLICY_INVALID",
    "CODE_REFERENCE_INVALID",
    "CODE_REFERENCE_NOT_FOUND",
    "CODE_REQUEST_INVALID",
    "CODE_SPEC_UNREADABLE",
    "LATEST_PUBLISHED_TOKEN",
    "REPORT_FORMAT",
    "CheckError",
    "CheckRequestBody",
    "CheckSpec",
    "check_exchanges",
    "build_policy",
    "load_spec",
    "operation_label",
    "parse_check_request",
    "read_exchanges",
    "report_coverage",
]

#: The version token naming a project's newest published revision.
LATEST_PUBLISHED_TOKEN = "latest-published"

#: The report's ``format`` value; a later, incompatible shape gets a new one.
REPORT_FORMAT = "apiome.contract.check-report/v1"

CODE_REQUEST_INVALID = "contracts-check-request-invalid"
CODE_INPUT_UNREADABLE = "contracts-check-input-unreadable"
CODE_LIMIT_EXCEEDED = "contracts-check-limit-exceeded"
CODE_POLICY_INVALID = "contracts-check-policy-invalid"
CODE_REFERENCE_INVALID = "contracts-check-reference-invalid"
CODE_REFERENCE_NOT_FOUND = "contracts-check-reference-not-found"
CODE_SPEC_UNREADABLE = "contracts-check-spec-unreadable"
CODE_OVER_TIME_BUDGET = "contracts-check-over-time-budget"


class CheckError(Exception):
    """A check request refused as a whole.

    Attributes:
        status_code: The HTTP status (400, 404, 413 or 422).
        code: A stable code (``contracts-check-…``).
        message: One sentence saying what to fix.
        extra: More fields for the error detail (``location``, ``line``, ``index``, …).
    """

    def __init__(self, status_code: int, code: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.extra = {key: value for key, value in extra.items() if value is not None}

    def detail(self) -> Dict[str, Any]:
        """The error detail: ``code``, ``message`` and the extra fields.

        Returns:
            The detail object.
        """
        return {"code": self.code, "message": self.message, **self.extra}


# =============================================================================================
# The request
# =============================================================================================


class CheckRequestBody(BaseModel):
    """The body of ``POST …/contracts/check``."""

    model_config = ConfigDict(extra="forbid")

    spec: Optional[str] = Field(
        default=None,
        min_length=3,
        max_length=500,
        description=(
            "The version to check against: `project/{slug}/{version}` or `catalog/{item}/{version}`; "
            "`{version}` is a version label (drafts included), a revision id, `latest` or "
            "`latest-published` (projects only). Exactly one of `spec` and `spec_document`."
        ),
        examples=["project/petstore/1.0.0"],
    )
    spec_document: Optional[LocalDocument] = Field(
        default=None,
        description=(
            "A spec file to check against instead of a version (SCT-5.7): an OpenAPI 3.x or Swagger document, "
            "normalized in memory by the import's normalizer and never stored."
        ),
    )
    exchanges: Optional[Any] = Field(
        default=None,
        description=(
            "An `apiome.contract.exchange/v1` document, one exchange, or an array of exchanges "
            "(at most 5,000). Exactly one of `exchanges` and `input`."
        ),
    )
    input: Optional[str] = Field(
        default=None,
        description=(
            "Raw text to read the exchanges from: exchange JSON, a HAR capture, HTTP messages or a curl command."
        ),
    )
    source: Optional[Literal["json", "har", "http", "curl"]] = Field(
        default=None, description="How to read `input`; detected when left out. Only with `input`."
    )
    profile: Literal["strict", "balanced", "lenient"] = Field(
        default=DEFAULT_PROFILE, description="The strictness profile: what severity each rule code has."
    )
    mode: Literal["provider", "consumer"] = Field(
        default=PROVIDER,
        description="How responses are read: `provider` (must satisfy the schema) or `consumer` (fields relied on).",
    )
    ignore: Optional[List[Dict[str, Any]]] = Field(
        default=None,
        max_length=500,
        description="Ignore rules: `code`, `pointer`, `operation`, a required `reason` and an optional `expires`.",
    )
    base_path: Optional[str] = Field(
        default=None,
        max_length=500,
        description="A base path to remove from every request path instead of the spec's servers (`/v2`).",
    )

    @model_validator(mode="after")
    def _one_input(self) -> "CheckRequestBody":
        """Exactly one of ``exchanges`` and ``input``; ``source`` only with ``input``."""
        if (self.exchanges is None) == (self.input is None):
            raise ValueError("send exactly one of `exchanges` (a document) and `input` (raw text)")
        if (self.spec is None) == (self.spec_document is None):
            raise ValueError("send exactly one of `spec` (a version reference) and `spec_document` (a spec file)")
        if self.source is not None and self.input is None:
            raise ValueError("`source` says how to read `input`; leave it out with `exchanges`")
        return self


def parse_check_request(data: bytes) -> CheckRequestBody:
    """Read the request body.

    Args:
        data: The body bytes (already within the body limit).

    Returns:
        The validated body.

    Raises:
        CheckError: 422 ``contracts-check-request-invalid`` for a body that is not JSON or does not
            fit :class:`CheckRequestBody` (the first problem is named).
    """
    try:
        value = json.loads(data.decode("utf-8") if data else "")
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CheckError(422, CODE_REQUEST_INVALID, f"The request body is not JSON ({exc}).") from exc
    try:
        return CheckRequestBody.model_validate(value)
    except ValidationError as exc:
        first = exc.errors()[0]
        location = ".".join(str(part) for part in first.get("loc", ()))
        message = str(first.get("msg", "invalid")).removeprefix("Value error, ")
        raise CheckError(
            422, CODE_REQUEST_INVALID, f"{location or 'body'}: {message}", location=location or None
        ) from exc


def read_exchanges(body: CheckRequestBody) -> List[Dict[str, Any]]:
    """Read the exchanges of a request into canonical exchanges.

    Args:
        body: The validated body.

    Returns:
        The exchanges, in input order (1 to 5,000).

    Raises:
        CheckError: 413 ``contracts-check-limit-exceeded`` over 5,000 exchanges or a body over
            2 MiB; 422 ``contracts-check-input-unreadable`` for anything else the reader refuses,
            with its ``reason`` code and, when known, ``line``, ``index`` and ``location``.
    """
    try:
        if body.input is not None:
            document = parse_exchange_input(body.input, source=body.source)
        else:
            document = parse_exchange_json(json.dumps(body.exchanges))
    except ExchangeParseError as exc:
        status, code = (413, CODE_LIMIT_EXCEEDED) if exc.code == "LIMIT_EXCEEDED" else (422, CODE_INPUT_UNREADABLE)
        raise CheckError(
            status,
            code,
            str(exc),
            reason=exc.code,
            line=exc.line,
            index=exc.index,
            location=exc.location,
        ) from exc
    return list(document["exchanges"])


def build_policy(body: Any) -> CheckPolicy:
    """The profile and ignore rules of a request.

    Args:
        body: The validated body — any request with ``profile`` and ``ignore`` (a check's, or a
            trace check's).

    Returns:
        The policy.

    Raises:
        CheckError: 422 ``contracts-check-policy-invalid`` naming the ignore rule to fix.
    """
    try:
        return CheckPolicy(profile=body.profile, ignore=parse_ignore_rules(body.ignore))
    except PolicyError as exc:
        raise CheckError(422, CODE_POLICY_INVALID, str(exc)) from exc


# =============================================================================================
# The spec
# =============================================================================================


@dataclass(frozen=True)
class CheckSpec:
    """The revision a check runs against.

    Attributes:
        ref: The reference as sent.
        document: The revision's OpenAPI document (the workspace members' rendering).
        coordinates: ``kind``, ``artifactId``, ``artifactSlug``, ``revisionId``, ``versionLabel``,
            ``published`` and the document's ``sha256``.
        xml_schema: The revision's XML Schema when its source is one (XSD, or a WSDL carrying
            one); XML bodies are validated against it (SCT-2.6).
    """

    ref: str
    document: Mapping[str, Any]
    coordinates: Dict[str, Any] = field(default_factory=dict)
    xml_schema: Optional[str] = None


def _revision_id(reference: Any, artifact: Mapping[str, Any], *, tenant_id: str, database: Any) -> str:
    """The revision a reference's ``{version}`` names.

    Args:
        reference: The parsed reference.
        artifact: Its project or catalog item row.
        tenant_id: The caller's tenant.
        database: The database layer.

    Returns:
        The revision id.

    Raises:
        CheckError: 400 for ``latest-published`` on a catalog item; 404 when nothing matches.
    """
    token = reference.version.strip().lower()
    artifact_id = str(artifact["id"])
    if token == LATEST_PUBLISHED_TOKEN:
        if reference.kind == KIND_CATALOG:
            raise CheckError(
                400,
                CODE_REFERENCE_INVALID,
                "A Catalog item is never published; use `latest` or a version label.",
            )
        revision = database.get_latest_published_revision_id_for_project(artifact_id, tenant_id)
        if not revision:
            raise CheckError(
                404, CODE_REFERENCE_NOT_FOUND, f"Project {reference.artifact!r} has no published version yet."
            )
        return str(revision)
    try:
        return resolve_revision_id(tenant_id, artifact_id, None if token == LATEST_VERSION_TOKEN else reference.version)
    except ExportSourceError as exc:
        raise CheckError(404, CODE_REFERENCE_NOT_FOUND, str(exc)) from exc


def load_spec(ref: str, *, tenant_id: str, database: Any) -> CheckSpec:
    """Resolve a spec reference to the OpenAPI document a check runs against.

    Args:
        ref: ``project/{slug}/{version}`` or ``catalog/{item}/{version}``.
        tenant_id: The caller's tenant; every lookup is scoped to it.
        database: The database layer.

    Returns:
        The spec.

    Raises:
        CheckError: 400 ``contracts-check-reference-invalid`` for a malformed, ``registry`` or
            type-qualified reference; 404 ``contracts-check-reference-not-found`` when it names
            nothing visible; 422 ``contracts-check-spec-unreadable`` when the revision has no
            HTTP operations to check against.
    """
    reference, artifact, revision_id = resolve_reference_revision(ref, tenant_id=tenant_id, database=database)
    return spec_for_revision(
        ref,
        revision_id,
        kind=reference.kind,
        artifact=artifact,
        tenant_id=tenant_id,
        database=database,
        label=f"{reference.kind} {reference.artifact!r}",
        version=reference.version,
    )


def resolve_reference_revision(ref: str, *, tenant_id: str, database: Any) -> Tuple[Any, Mapping[str, Any], str]:
    """Resolve a ``project/…`` or ``catalog/…`` version reference to its revision.

    The first half of :func:`load_spec`, shared with the trace check (SCT-4.3), which names the
    version holding a stored Arazzo workflow the same way.

    Args:
        ref: ``project/{slug}/{version}`` or ``catalog/{item}/{version}``.
        tenant_id: The caller's tenant; every lookup is scoped to it.
        database: The database layer.

    Returns:
        ``(reference, artifact row, revision id)``.

    Raises:
        CheckError: 400 ``contracts-check-reference-invalid`` or 404
            ``contracts-check-reference-not-found``, as :func:`load_spec`.
    """
    try:
        reference = parse_schema_reference(ref)
        if reference.kind == KIND_REGISTRY:
            raise CheckError(400, CODE_REFERENCE_INVALID, "Name a version: `project/…` or `catalog/…`.")
        if reference.type_name is not None:
            raise CheckError(
                400,
                CODE_REFERENCE_INVALID,
                "Name a whole version; drop the trailing type segment "
                f"(`{reference.kind}/{reference.artifact}/{reference.version}`).",
            )
        artifact = load_reference_artifact(reference, tenant_id=tenant_id)
    except SchemaReferenceError as exc:
        code = CODE_REFERENCE_NOT_FOUND if exc.status_code == 404 else CODE_REFERENCE_INVALID
        raise CheckError(404 if exc.status_code == 404 else 400, code, str(exc)) from exc
    revision_id = _revision_id(reference, artifact, tenant_id=tenant_id, database=database)
    projection = database.get_version_source_projection(revision_id, tenant_id)
    if projection is None or str(projection.get("id")) != str(artifact["id"]):
        raise CheckError(
            404,
            CODE_REFERENCE_NOT_FOUND,
            f"Version {reference.version!r} was not found for {reference.kind} {reference.artifact!r}.",
        )
    return reference, artifact, revision_id


def spec_for_revision(
    ref: str,
    revision_id: str,
    *,
    kind: str,
    artifact: Mapping[str, Any],
    tenant_id: str,
    database: Any,
    label: Optional[str] = None,
    version: Optional[str] = None,
) -> CheckSpec:
    """The OpenAPI document of one revision, as a check reads it.

    Args:
        ref: The reference to report (as sent, or built for an inferred version).
        revision_id: The revision.
        kind: ``project`` or ``catalog``.
        artifact: The project or catalog item row (its ``id``, and ``slug`` when known).
        tenant_id: The caller's tenant.
        database: The database layer.
        label: How a message names the artifact (``project 'petstore'``).
        version: How a message names the version (the reference's ``{version}``).

    Returns:
        The spec.

    Raises:
        CheckError: 404 when the revision is not the artifact's; 422
            ``contracts-check-spec-unreadable`` when it declares no HTTP operations.
    """
    projection = database.get_version_source_projection(revision_id, tenant_id)
    if projection is None or str(projection.get("id")) != str(artifact["id"]):
        raise CheckError(
            404,
            CODE_REFERENCE_NOT_FOUND,
            f"Version {version or revision_id!r} was not found for {label or kind}.",
        )
    rendered = rendered_document(revision_id, KIND_OPENAPI_MEMBERS, tenant_id=tenant_id, database=database)
    document = rendered.json() if rendered is not None else None
    if not isinstance(document, Mapping) or not isinstance(document.get("paths"), Mapping) or not document["paths"]:
        raise CheckError(
            422,
            CODE_SPEC_UNREADABLE,
            "This version declares no HTTP operations, so there is nothing to check an exchange against.",
        )
    coordinates = {
        "kind": kind,
        "artifactId": str(artifact["id"]),
        "artifactSlug": projection.get("project_slug") or artifact.get("slug"),
        "revisionId": revision_id,
        "versionLabel": projection.get("version_label"),
        "sha256": rendered.sha256 if rendered is not None else None,
    }
    pinned = SchemaReference(
        kind=kind, raw=ref, artifact=str(artifact.get("slug") or artifact["id"]), version=revision_id
    )
    xml_schema = _xml_schema(pinned, revision_id, projection, tenant_id=tenant_id)
    return CheckSpec(ref=ref, document=document, coordinates=coordinates, xml_schema=xml_schema)


def _xml_schema(reference: Any, revision_id: str, projection: Mapping[str, Any], *, tenant_id: str) -> Optional[str]:
    """The revision's XML Schema text, when its source is an XSD or a WSDL.

    Args:
        reference: The reference, pinned to the resolved revision.
        revision_id: The resolved revision.
        projection: Its source projection (``source_format``).
        tenant_id: The caller's tenant.

    Returns:
        The grammar text, or ``None`` for any other source (or one that cannot be rebuilt — the
        XML bodies are then read through the OpenAPI ``xml`` object instead).
    """
    if str(projection.get("source_format") or "").lower() not in XML_SCHEMA_SOURCE_FORMATS:
        return None
    try:
        return resolve_revision_model(reference, tenant_id=tenant_id).xml_schema_text
    except SchemaReferenceError:
        return None


# =============================================================================================
# The check
# =============================================================================================


def _operation_key(operation: Mapping[str, Any]) -> Tuple[str, str]:
    """The sort key of an operation dict: path template, then method."""
    return (str(operation.get("path")), str(operation.get("method")))


def _overall(counts: Mapping[str, int]) -> str:
    """The batch's verdict: failed when any exchange failed, passed when any passed, else unchecked."""
    if counts.get(VERDICT_FAILED):
        return VERDICT_FAILED
    return VERDICT_PASSED if counts.get(VERDICT_PASSED) else VERDICT_UNCHECKED


def _summary(entries: Sequence[Mapping[str, Any]], verdicts: Sequence[Any]) -> Dict[str, Any]:
    """Counts by verdict, by operation and by code.

    Args:
        entries: The per-exchange report entries.
        verdicts: The matching :class:`~app.contract_check_policy.ExchangeVerdict` objects.

    Returns:
        ``exchanges``, ``byVerdict``, ``unresolved``, ``byOperation`` (sorted by path, method)
        and ``byCode`` (sorted by code; ``count``, ``errors`` that count, ``ignored``).
    """
    by_verdict = {name: 0 for name in VERDICTS}
    by_operation: Dict[Tuple[str, str], Dict[str, Any]] = {}
    by_code: Dict[str, Dict[str, Any]] = {}
    unresolved = 0
    for entry, verdict in zip(entries, verdicts):
        by_verdict[verdict.verdict] += 1
        operation = entry["resolution"].get("operation")
        if operation is None:
            unresolved += 1
        else:
            key = _operation_key(operation)
            row = by_operation.setdefault(
                key,
                {
                    "method": operation["method"],
                    "path": operation["path"],
                    "operationId": operation.get("operationId"),
                    **{name: 0 for name in VERDICTS},
                },
            )
            row[verdict.verdict] += 1
        for finding in verdict.findings:
            code_row = by_code.setdefault(finding.code, {"code": finding.code, "count": 0, "errors": 0, "ignored": 0})
            code_row["count"] += 1
            if finding.ignored is not None:
                code_row["ignored"] += 1
            elif finding.severity == SEVERITY_ERROR:
                code_row["errors"] += 1
    return {
        "exchanges": len(entries),
        "byVerdict": by_verdict,
        "unresolved": unresolved,
        "byOperation": [by_operation[key] for key in sorted(by_operation)],
        "byCode": [by_code[code] for code in sorted(by_code)],
    }


def _coverage(index: OperationIndex, entries: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Which operations of the version the exchanges reached.

    Args:
        index: The version's operation index.
        entries: The per-exchange report entries.

    Returns:
        ``total`` operations, ``touched`` operations, ``ratio`` (0–1, 4 decimals) and
        ``operations``: every operation with its ``exchanges`` count (0 = not reached).
    """
    reached: Dict[Tuple[str, str], int] = {}
    for entry in entries:
        operation = entry["resolution"].get("operation")
        if operation is not None:
            key = (operation["path"], operation["method"].lower())
            reached[key] = reached.get(key, 0) + 1
    operations: List[Dict[str, Any]] = []
    for ref in index.operations():
        operations.append(
            {
                "method": ref.method.upper(),
                "path": ref.path,
                "operationId": ref.operation_id,
                "exchanges": reached.get((ref.path, ref.method), 0),
            }
        )
    total = len(operations)
    touched = sum(1 for operation in operations if operation["exchanges"])
    return {
        "total": total,
        "touched": touched,
        "ratio": round(touched / total, 4) if total else 0.0,
        "operations": operations,
    }


def report_coverage(document: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Which operations of a document a set of report entries reached (see :func:`_coverage`).

    Used by a contract run (SCT-3.3), which checks its cases in chunks and builds the coverage of
    the whole run at the end.

    Args:
        document: The version's OpenAPI document.
        entries: The report entries of every exchange checked.

    Returns:
        ``total``, ``touched``, ``ratio`` and ``operations``.
    """
    return _coverage(OperationIndex.from_document(document), entries)


def _entry(index: int, exchange: Mapping[str, Any], resolution: Any, verdict: Any, response_key: Any) -> Dict[str, Any]:
    """One exchange's report entry.

    Args:
        index: Its 0-based position in the input.
        exchange: The exchange.
        resolution: Its resolution.
        verdict: Its judged verdict.
        response_key: The response object its status selected, or ``None``.

    Returns:
        ``index``, ``name`` (when given), ``request`` (method and target, for reading the report),
        ``resolution``, then the verdict's fields and ``responseKey`` when set.
    """
    request = exchange.get("request") or {}
    entry: Dict[str, Any] = {"index": index}
    if exchange.get("name"):
        entry["name"] = exchange["name"]
    if request:
        # The target is echoed with its credential query values masked (SCT-3.7).
        target = mask_target(request.get("url") or request.get("path"))
        entry["request"] = {"method": request.get("method"), "target": target}
    entry["resolution"] = resolution.to_dict()
    entry.update(verdict.to_dict())
    if response_key is not None:
        entry["responseKey"] = response_key
    return entry


def check_exchanges(
    spec: CheckSpec,
    exchanges: Sequence[Mapping[str, Any]],
    *,
    policy: Optional[CheckPolicy] = None,
    mode: str = PROVIDER,
    base_path: Optional[str] = None,
    time_budget_seconds: Optional[float] = None,
    today: Optional[date] = None,
    clock: Any = time.monotonic,
    xml_validator: Optional[XmlSchemaValidator] = None,
) -> Dict[str, Any]:
    """Check a batch of exchanges against a spec and build the report.

    Args:
        spec: The spec (from :func:`load_spec`, or built directly in tests).
        exchanges: Canonical exchanges.
        policy: The profile and ignore rules (default: ``balanced``, none).
        mode: ``provider`` or ``consumer`` — how responses are read.
        base_path: A base path replacing the spec's servers.
        time_budget_seconds: The wall-clock budget; ``None`` for none.
        today: The day of the check, for ignore-rule expiry (default: today in UTC).
        clock: A monotonic clock (seconds), for tests.
        xml_validator: Runs XML Schema validation (tests inject a fake; default ``xmllint``).

    Returns:
        The report: ``format``, ``spec`` (reference and coordinates), ``profile``, ``mode``,
        ``basePath``, ``verdict`` of the batch, ``summary``, ``coverage``, ``expiredIgnores`` and
        ``exchanges`` (one entry per exchange, in input order).

    Raises:
        CheckError: 413 ``contracts-check-over-time-budget`` when the batch is not checked within
            the budget — nothing of it is answered.
    """
    started = clock()
    active = policy or CheckPolicy()
    day = today or datetime.now(timezone.utc).date()
    index = OperationIndex.from_document(spec.document)
    requests = RequestChecker(spec.document, xml_schema=spec.xml_schema, xml_validator=xml_validator)
    responses = ResponseChecker(spec.document, xml_schema=spec.xml_schema, xml_validator=xml_validator)
    resolutions = resolve_exchanges(index, exchanges, base_path=base_path)

    entries: List[Dict[str, Any]] = []
    verdicts: List[Any] = []
    for position, (exchange, resolution) in enumerate(zip(exchanges, resolutions)):
        if time_budget_seconds is not None and clock() - started > time_budget_seconds:
            raise CheckError(
                413,
                CODE_OVER_TIME_BUDGET,
                f"The batch was not checked within {time_budget_seconds:g} seconds "
                f"({position:,} of {len(exchanges):,} exchanges); nothing is answered. "
                "Split it into smaller batches.",
                checked=position,
                exchanges=len(exchanges),
            )
        checks: List[Any] = []
        response_key = None
        if resolution.resolved:
            if exchange.get("request"):
                checks.append(requests.check(exchange, resolution))
            if exchange.get("response"):
                response_check = responses.check(exchange, resolution, mode=mode)
                response_key = response_check.response_key
                checks.append(response_check)
        verdict = judge_exchange(exchange, resolution, checks, active, today=day)
        verdicts.append(verdict)
        entries.append(_entry(position, exchange, resolution, verdict, response_key))

    summary = _summary(entries, verdicts)
    return {
        "format": REPORT_FORMAT,
        "spec": {"ref": spec.ref, **spec.coordinates},
        "profile": active.profile,
        "mode": mode,
        "basePath": base_path,
        "verdict": _overall(summary["byVerdict"]),
        "summary": summary,
        "coverage": _coverage(index, entries),
        "expiredIgnores": [rule.to_dict() for rule in active.expired_rules(day)],
        "exchanges": entries,
    }


def operation_label(operation: Optional[Mapping[str, Any]]) -> str:
    """``METHOD /path`` of an operation dict, or ``unresolved``.

    Args:
        operation: The operation, or ``None``.

    Returns:
        The label.
    """
    if not operation:
        return "unresolved"
    return f"{operation.get('method')} {operation.get('path')}"
