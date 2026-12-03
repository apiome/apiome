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
   (SCT-2.4). An exchange with ``protocol: message`` (SCT-8.1) is resolved to a channel and a
   message of the revision's AsyncAPI document instead and checked by
   :mod:`app.contract_check_message`; one with ``protocol: graphql`` (SCT-8.2) is checked against
   the revision's GraphQL schema by :mod:`app.contract_check_graphql`; one with ``protocol: grpc``
   (SCT-8.3) against its protobuf descriptors by :mod:`app.contract_check_grpc`. Each of the three is
   read only when a batch needs it.
   The whole batch is checked within ``contracts_check_time_budget_seconds`` or refused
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
from typing import Any, Callable, Dict, List, Literal, Mapping, Optional, Sequence, Tuple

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
from .contract_check_graphql import (
    NO_GRAPHQL_SCHEMA,
    OUTCOME_NO_SCHEMA,
    GraphqlChecker,
    graphql_checker,
    is_graphql_exchange,
)
from .contract_check_grpc import (
    GRPC_SOURCE_FORMATS,
    OUTCOME_NO_DESCRIPTORS,
    GrpcChecker,
    GrpcSource,
    grpc_checker,
    grpc_source_of_model,
    is_grpc_exchange,
)
from .contract_check_message import (
    METHOD_MESSAGE,
    OUTCOME_NO_CHANNEL,
    MessageChecker,
    is_asyncapi_document,
    is_message_exchange,
)
from .contract_check_payload_formats import ProtoCompiler
from .contract_check_policy import CheckPolicy, PolicyError, judge_exchange, parse_ignore_rules
from .contract_check_request import RequestChecker
from .contract_check_resolve import OperationIndex, Resolution, resolve_exchanges
from .contract_check_response import PROVIDER, ResponseChecker
from .contract_credentials import mask_target
from .contract_exchange import (
    MAX_EXCHANGES,
    PROTOCOL_GRPC,
    PROTOCOL_HTTP,
    ExchangeParseError,
    parse_exchange_json,
)
from .contract_exchange_sources import parse_exchange_input
from .contract_local_document import LocalDocument
from .contract_payload import parse_payload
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
    "NO_OPERATIONS",
    "OUTCOME_NO_OPERATIONS",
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
    "read_payloads",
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

#: Why no exchange can be checked against a version that declares nothing to call.
NO_OPERATIONS = (
    "This version declares no HTTP operations, no AsyncAPI channels, no GraphQL schema and no "
    "gRPC service, so there is nothing to check an exchange against."
)
#: The resolution outcome of every exchange checked against such a version (SCT-9.6).
OUTCOME_NO_OPERATIONS = "no-operations"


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
            "(at most 5,000). Exactly one of `exchanges` and `input`, or neither with `payloads`."
        ),
    )
    payloads: Optional[List[Dict[str, Any]]] = Field(
        default=None,
        min_length=1,
        max_length=MAX_EXCHANGES,
        description=(
            "Payloads with no request or response around them, each an `apiome.contract.payload/v1` document: "
            "`schema` (a component schema's name or a JSON Pointer), `body`, and optionally `name` and `expect`. "
            "Alone, or beside `exchanges` or `input`. They are judged as the schema cases of a saved contract are."
        ),
    )
    input: Optional[str] = Field(
        default=None,
        description=(
            "Raw text to read the exchanges from: exchange JSON, a HAR capture, HTTP messages, a curl "
            "command, event messages (`message`), GraphQL calls (`graphql`) or gRPC calls (`grpc`)."
        ),
    )
    source: Optional[Literal["json", "har", "http", "curl", "message", "graphql", "grpc"]] = Field(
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
        """One of ``exchanges`` and ``input``, or ``payloads``; ``source`` only with ``input``."""
        none_given = self.exchanges is None and self.input is None
        if (none_given and self.payloads is None) or (self.exchanges is not None and self.input is not None):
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
        The exchanges, in input order (1 to 5,000; none when the request has only ``payloads``).

    Raises:
        CheckError: 413 ``contracts-check-limit-exceeded`` over 5,000 exchanges or a body over
            2 MiB; 422 ``contracts-check-input-unreadable`` for anything else the reader refuses,
            with its ``reason`` code and, when known, ``line``, ``index`` and ``location``.
    """
    if body.input is None and body.exchanges is None:
        return []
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


def read_payloads(body: CheckRequestBody) -> List[Dict[str, Any]]:
    """Read the payload documents of a request into canonical ones (SCT-9.7).

    Args:
        body: The validated body.

    Returns:
        The documents, in input order (none when the request has no ``payloads``).

    Raises:
        CheckError: 413 ``contracts-check-limit-exceeded`` for a body over 2 MiB; 422
            ``contracts-check-input-unreadable`` for anything else the reader refuses, with its
            ``reason`` code, ``index`` and ``location`` (``payloads[2].schema``).
    """
    documents: List[Dict[str, Any]] = []
    for index, value in enumerate(body.payloads or []):
        try:
            documents.append(parse_payload(value))
        except ExchangeParseError as exc:
            status, code = (413, CODE_LIMIT_EXCEEDED) if exc.code == "LIMIT_EXCEEDED" else (422, CODE_INPUT_UNREADABLE)
            where = f"payloads[{index}]"
            location = f"{where}.{exc.location}" if exc.location else where
            raise CheckError(status, code, f"{where}: {exc}", reason=exc.code, index=index, location=location) from exc
    return documents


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
        asyncapi: The revision's AsyncAPI document, which ``protocol: message`` exchanges are
            checked against (SCT-8.1) — when it is already known.
        asyncapi_loader: Reads that document on first use, so a batch without messages never
            pays for it. Returns ``None`` when the revision has no channels.
        graphql: The revision's GraphQL schema as SDL, which ``protocol: graphql`` exchanges are
            checked against (SCT-8.2) — when it is already known.
        graphql_loader: Reads that schema on first use; ``None`` when the revision has none.
        grpc: The revision's protobuf descriptors, which ``protocol: grpc`` exchanges are checked
            against (SCT-8.3) — when they are already known.
        grpc_loader: Reads them on first use; ``None`` when the revision is not protobuf.
        unreadable: Why no exchange can be checked against the revision — it declares no HTTP
            operations, channels, GraphQL schema or gRPC service — or ``None``. Only a spec read
            with ``require_operations=False`` has it (SCT-9.6): its schemas can still be checked,
            and every exchange is ``unchecked`` with this reason.
    """

    ref: str
    document: Mapping[str, Any]
    coordinates: Dict[str, Any] = field(default_factory=dict)
    xml_schema: Optional[str] = None
    asyncapi: Optional[Mapping[str, Any]] = None
    asyncapi_loader: Optional[Callable[[], Optional[Mapping[str, Any]]]] = field(
        default=None, compare=False, repr=False
    )
    _asyncapi_loaded: List[Optional[Mapping[str, Any]]] = field(default_factory=list, compare=False, repr=False)
    graphql: Optional[str] = None
    graphql_loader: Optional[Callable[[], Optional[str]]] = field(default=None, compare=False, repr=False)
    _graphql_loaded: List[Optional[str]] = field(default_factory=list, compare=False, repr=False)
    grpc: Optional[GrpcSource] = field(default=None, compare=False, repr=False)
    grpc_loader: Optional[Callable[[], Optional[GrpcSource]]] = field(default=None, compare=False, repr=False)
    _grpc_loaded: List[Optional[GrpcSource]] = field(default_factory=list, compare=False, repr=False)
    unreadable: Optional[str] = None

    def asyncapi_document(self) -> Optional[Mapping[str, Any]]:
        """The revision's AsyncAPI document, read once.

        Returns:
            The document, or ``None`` when the revision declares no channels.
        """
        if self.asyncapi is not None:
            return self.asyncapi
        if self.asyncapi_loader is None:
            return None
        if not self._asyncapi_loaded:
            self._asyncapi_loaded.append(self.asyncapi_loader())
        return self._asyncapi_loaded[0]

    def graphql_sdl(self) -> Optional[str]:
        """The revision's GraphQL schema, read once.

        Returns:
            The SDL, or ``None`` when the revision has no GraphQL schema.
        """
        if self.graphql is not None:
            return self.graphql
        if self.graphql_loader is None:
            return None
        if not self._graphql_loaded:
            self._graphql_loaded.append(self.graphql_loader())
        return self._graphql_loaded[0]

    def grpc_source(self) -> Optional[GrpcSource]:
        """The revision's protobuf descriptors, read once.

        Returns:
            The descriptors (or why there are none), or ``None`` when the revision is not protobuf.
        """
        if self.grpc is not None:
            return self.grpc
        if self.grpc_loader is None:
            return None
        if not self._grpc_loaded:
            self._grpc_loaded.append(self.grpc_loader())
        return self._grpc_loaded[0]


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


def load_spec(ref: str, *, tenant_id: str, database: Any, require_operations: bool = True) -> CheckSpec:
    """Resolve a spec reference to the OpenAPI document a check runs against.

    Args:
        ref: ``project/{slug}/{version}`` or ``catalog/{item}/{version}``.
        tenant_id: The caller's tenant; every lookup is scoped to it.
        database: The database layer.
        require_operations: ``False`` reads a revision with nothing to check an exchange against all
            the same, for its schemas (SCT-9.6); the spec's ``unreadable`` then says why.

    Returns:
        The spec.

    Raises:
        CheckError: 400 ``contracts-check-reference-invalid`` for a malformed, ``registry`` or
            type-qualified reference; 404 ``contracts-check-reference-not-found`` when it names
            nothing visible; 422 ``contracts-check-spec-unreadable`` when the revision has
            no HTTP operations, AsyncAPI channels or GraphQL schema to check against, and is not
            protobuf (unless ``require_operations`` is ``False``).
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
        require_operations=require_operations,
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
    require_operations: bool = True,
) -> CheckSpec:
    """The OpenAPI document of one revision, as a check reads it (what other protocols are checked against on demand).

    Args:
        ref: The reference to report (as sent, or built for an inferred version).
        revision_id: The revision.
        kind: ``project`` or ``catalog``.
        artifact: The project or catalog item row (its ``id``, and ``slug`` when known).
        tenant_id: The caller's tenant.
        database: The database layer.
        label: How a message names the artifact (``project 'petstore'``).
        version: How a message names the version (the reference's ``{version}``).
        require_operations: ``False`` answers a revision with nothing to check an exchange against
            too, with ``unreadable`` set to the reason (SCT-9.6: its schemas can still be checked).

    Returns:
        The spec.

    Raises:
        CheckError: 404 when the revision is not the artifact's; 422
            ``contracts-check-spec-unreadable`` when it declares no HTTP operations, no AsyncAPI
            channels and no GraphQL schema, and is not protobuf — unless ``require_operations`` is
            ``False``.
    """
    projection = database.get_version_source_projection(revision_id, tenant_id)
    if projection is None or str(projection.get("id")) != str(artifact["id"]):
        raise CheckError(
            404,
            CODE_REFERENCE_NOT_FOUND,
            f"Version {version or revision_id!r} was not found for {label or kind}.",
        )
    pinned = SchemaReference(
        kind=kind, raw=ref, artifact=str(artifact.get("slug") or artifact["id"]), version=revision_id
    )
    asyncapi: Optional[Mapping[str, Any]] = None
    unreadable: Optional[str] = None

    def load_asyncapi() -> Optional[Mapping[str, Any]]:
        return revision_asyncapi(pinned, tenant_id=tenant_id)

    graphql: Optional[str] = None

    def load_graphql() -> Optional[str]:
        return revision_graphql(pinned, tenant_id=tenant_id)

    protobuf = str(projection.get("source_format") or "").lower() in GRPC_SOURCE_FORMATS

    def load_grpc() -> Optional[GrpcSource]:
        return revision_grpc(pinned, tenant_id=tenant_id) if protobuf else None

    rendered = rendered_document(revision_id, KIND_OPENAPI_MEMBERS, tenant_id=tenant_id, database=database)
    document = rendered.json() if rendered is not None else None
    if not isinstance(document, Mapping) or not isinstance(document.get("paths"), Mapping) or not document["paths"]:
        # No HTTP operations: the version can still be checked when it declares channels (SCT-8.1) or
        # a GraphQL schema (SCT-8.2), or is protobuf (SCT-8.3: its descriptors are read on the first call,
        # and calls are unchecked when they cannot be built).
        graphql = None if protobuf else load_graphql()
        asyncapi = load_asyncapi() if graphql is None and not protobuf else None
        if asyncapi is None and graphql is None and not protobuf:
            if require_operations:
                raise CheckError(422, CODE_SPEC_UNREADABLE, NO_OPERATIONS)
            unreadable = NO_OPERATIONS
        document = document if isinstance(document, Mapping) else {}
    coordinates = {
        "kind": kind,
        "artifactId": str(artifact["id"]),
        "artifactSlug": projection.get("project_slug") or artifact.get("slug"),
        "revisionId": revision_id,
        "versionLabel": projection.get("version_label"),
        "sha256": rendered.sha256 if rendered is not None else None,
    }
    xml_schema = _xml_schema(pinned, revision_id, projection, tenant_id=tenant_id)
    return CheckSpec(
        ref=ref,
        document=document,
        coordinates=coordinates,
        xml_schema=xml_schema,
        asyncapi=asyncapi,
        asyncapi_loader=load_asyncapi,
        graphql=graphql,
        graphql_loader=load_graphql,
        grpc_loader=load_grpc,
        unreadable=unreadable,
    )


def asyncapi_of_model(api: Any) -> Optional[Dict[str, Any]]:
    """The AsyncAPI document of a canonical model, or ``None`` when it declares no channels.

    The document the version was imported from is used when it is AsyncAPI, so a finding's spec
    pointer points into what the user wrote. A version imported from another event format is
    written as AsyncAPI by the emitter.

    Args:
        api: The revision's canonical model.

    Returns:
        The AsyncAPI 2.x or 3.x document, or ``None``.
    """
    raw = getattr(api, "raw", None)
    if is_asyncapi_document(raw):
        return dict(raw)
    if not getattr(api, "channels", None):
        return None
    from .asyncapi_emitter import AsyncApiEmitter  # noqa: PLC0415 - only for versions with channels

    try:
        document = AsyncApiEmitter().emit(api).document
    except Exception:  # noqa: BLE001 - a model the emitter refuses has no AsyncAPI form
        return None
    return dict(document) if is_asyncapi_document(document) else None


def revision_asyncapi(reference: Any, *, tenant_id: str) -> Optional[Dict[str, Any]]:
    """The AsyncAPI document of a revision, or ``None`` when it has none.

    Args:
        reference: The reference, pinned to the resolved revision.
        tenant_id: The caller's tenant.

    Returns:
        The document (see :func:`asyncapi_of_model`), or ``None`` when the revision's model cannot
        be rebuilt or declares no channels.
    """
    try:
        return asyncapi_of_model(resolve_revision_model(reference, tenant_id=tenant_id).api)
    except SchemaReferenceError:
        return None


def graphql_of_model(api: Any) -> Optional[str]:
    """The GraphQL schema of a canonical model, or ``None`` when it was not imported as one.

    Args:
        api: The revision's canonical model.

    Returns:
        The SDL the GraphQL importer keeps on the model (subgraphs merged, applied directives kept).
    """
    raw = getattr(api, "raw", None)
    sdl = raw.get("sdl") if isinstance(raw, Mapping) else None
    return sdl if isinstance(sdl, str) and sdl.strip() else None


def revision_graphql(reference: Any, *, tenant_id: str) -> Optional[str]:
    """The GraphQL schema of a revision, or ``None`` when it has none.

    Args:
        reference: The reference, pinned to the resolved revision.
        tenant_id: The caller's tenant.

    Returns:
        The SDL (see :func:`graphql_of_model`), or ``None`` when the revision's model cannot be
        rebuilt or is not GraphQL.
    """
    try:
        return graphql_of_model(resolve_revision_model(reference, tenant_id=tenant_id).api)
    except SchemaReferenceError:
        return None


def revision_grpc(reference: Any, *, tenant_id: str) -> GrpcSource:
    """The protobuf descriptors of a protobuf revision.

    Args:
        reference: The reference, pinned to the resolved revision.
        tenant_id: The caller's tenant.

    Returns:
        The descriptors (see :func:`app.contract_check_grpc.grpc_source_of_model`); a source with a
        ``reason`` when the revision's ``.proto`` files cannot be compiled.
    """
    try:
        source = grpc_source_of_model(resolve_revision_model(reference, tenant_id=tenant_id).api)
    except SchemaReferenceError as exc:
        return GrpcSource(reason=f"its protobuf descriptors cannot be built ({str(exc).rstrip('.')})")
    return source or GrpcSource(reason="its source carries no compiled descriptors")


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


def _is_http(exchange: Mapping[str, Any]) -> bool:
    """Whether an exchange is an HTTP call: no event message, no GraphQL call and no gRPC call."""
    return exchange.get("protocol", PROTOCOL_HTTP) == PROTOCOL_HTTP


def _operation_key(operation: Mapping[str, Any]) -> Tuple[str, str, str]:
    """The sort key of an operation dict: path template, then method — then, for the messages of
    one channel (which share both), the message's key."""
    message = str(operation.get("message") or "") if operation.get("protocol") == "message" else ""
    return (str(operation.get("path")), str(operation.get("method")), message)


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
    by_operation: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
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


def _coverage(
    index: OperationIndex,
    entries: Sequence[Mapping[str, Any]],
    messages: Optional[MessageChecker] = None,
    graphql: Optional[GraphqlChecker] = None,
    grpc: Optional[GrpcChecker] = None,
) -> Dict[str, Any]:
    """Which operations — and, when messages were checked, which messages — the exchanges reached.

    Args:
        index: The version's operation index.
        entries: The per-exchange report entries.
        messages: The version's message checker, when the batch held ``protocol: message``
            exchanges and the version has an AsyncAPI document; its messages are then listed
            after the operations (``method: MESSAGE``, ``path`` the channel's address).
        graphql: The version's GraphQL checker, when the batch held ``protocol: graphql`` exchanges
            and the version has a schema; its root fields are then listed too. A call that selects
            several counts for each.
        grpc: The version's gRPC checker, when the batch held ``protocol: grpc`` exchanges and the
            version has descriptors; its unary methods are then listed too.

    Returns:
        ``total`` operations, ``touched`` operations, ``ratio`` (0–1, 4 decimals) and
        ``operations``: every operation with its ``exchanges`` count (0 = not reached).
    """
    reached: Dict[Tuple[str, str], int] = {}
    reached_messages: Dict[str, int] = {}
    reached_fields: Dict[str, int] = {}
    for entry in entries:
        operation = entry["resolution"].get("operation")
        if operation is None:
            continue
        if operation.get("protocol") == "message":
            reached_messages[operation["pointer"]] = reached_messages.get(operation["pointer"], 0) + 1
        elif operation.get("protocol") == "graphql":
            for coordinate in operation["fields"]:
                reached_fields[coordinate] = reached_fields.get(coordinate, 0) + 1
        else:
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
    for message in messages.messages() if messages is not None else []:
        operations.append({**message.to_dict(), "exchanges": reached_messages.get(message.pointer, 0)})
    for root_field in graphql.root_fields() if graphql is not None else []:
        reached_by = reached_fields.get(str(root_field.operation_id), 0)
        operations.append({**root_field.to_dict(), "exchanges": reached_by})
    for rpc in grpc.methods() if grpc is not None else []:
        operations.append({**rpc.to_dict(), "exchanges": reached.get((rpc.path, rpc.method), 0)})
    total = len(operations)
    touched = sum(1 for operation in operations if operation["exchanges"])
    return {
        "total": total,
        "touched": touched,
        "ratio": round(touched / total, 4) if total else 0.0,
        "operations": operations,
    }


def report_coverage(
    document: Mapping[str, Any],
    entries: Sequence[Mapping[str, Any]],
    asyncapi: Optional[Mapping[str, Any]] = None,
    graphql: Optional[str] = None,
    grpc: Optional[GrpcSource] = None,
) -> Dict[str, Any]:
    """Which operations of a document a set of report entries reached (see :func:`_coverage`).

    Used by a contract run (SCT-3.3), which checks its cases in chunks and builds the coverage of
    the whole run at the end.

    Args:
        document: The version's OpenAPI document.
        entries: The report entries of every exchange checked.
        asyncapi: The version's AsyncAPI document, when the run checked messages (SCT-8.1).
        graphql: The version's GraphQL schema (SDL), when the run checked GraphQL calls (SCT-8.2).
        grpc: The version's protobuf descriptors, when the run checked gRPC calls (SCT-8.3).

    Returns:
        ``total``, ``touched``, ``ratio`` and ``operations``.
    """
    messages = MessageChecker(asyncapi) if asyncapi is not None else None
    index = OperationIndex.from_document(document)
    return _coverage(index, entries, messages, graphql_checker(graphql), grpc_checker(grpc)[0])


def _entry(index: int, exchange: Mapping[str, Any], resolution: Any, verdict: Any, response_key: Any) -> Dict[str, Any]:
    """One exchange's report entry.

    Args:
        index: Its 0-based position in the input.
        exchange: The exchange.
        resolution: Its resolution.
        verdict: Its judged verdict.
        response_key: The response object its status selected, or ``None``.

    Returns:
        ``index``, ``name`` (when given), ``request`` (method and target, for reading the report —
        ``MESSAGE`` and the channel for a message, with ``protocol: "message"``; a GraphQL call has
        ``protocol: "graphql"``, and a gRPC call ``GRPC`` and its procedure path with
        ``protocol: "grpc"``), ``resolution``,
        then the verdict's fields and ``responseKey`` when set.
    """
    request = exchange.get("request") or {}
    entry: Dict[str, Any] = {"index": index}
    if exchange.get("name"):
        entry["name"] = exchange["name"]
    if is_message_exchange(exchange):
        # A message is shown where a request's method and target are: MESSAGE and its channel.
        message = exchange.get("message") or {}
        entry["protocol"] = "message"
        entry["request"] = {
            "method": METHOD_MESSAGE.upper(),
            "target": message.get("channel") or message.get("messageId"),
        }
    elif is_grpc_exchange(exchange):
        called = exchange.get("operation") or {}
        entry["protocol"] = PROTOCOL_GRPC
        entry["request"] = {"method": "GRPC", "target": f"/{called.get('service')}/{called.get('method')}"}
    elif request:
        if is_graphql_exchange(exchange):
            entry["protocol"] = "graphql"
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
    proto_compiler: Optional[ProtoCompiler] = None,
    extra_checks: Optional[Sequence[Optional[Any]]] = None,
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
        proto_compiler: Compiles a Protobuf message payload's ``.proto`` schema (tests inject a
            fake; default ``buf``).
        extra_checks: One more check per exchange, by position (``None`` for none), judged with
            the engine's own under the same profile and ignore rules — a live run's comparison
            with the stored response (SCT-8.4). Read only for an exchange that resolved.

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
    http_resolutions = iter(
        resolve_exchanges(index, [exchange for exchange in exchanges if _is_http(exchange)], base_path=base_path)
    )
    # The AsyncAPI document is read only when the batch holds a message (SCT-8.1).
    has_messages = any(is_message_exchange(exchange) for exchange in exchanges)
    asyncapi = spec.asyncapi_document() if has_messages else None
    messages = MessageChecker(asyncapi, proto_compiler=proto_compiler) if asyncapi is not None else None

    # So is the GraphQL schema, for a GraphQL call (SCT-8.2).
    has_graphql = any(is_graphql_exchange(exchange) for exchange in exchanges)
    graphql = graphql_checker(spec.graphql_sdl()) if has_graphql else None

    # And the protobuf descriptors, for a gRPC call (SCT-8.3).
    has_grpc = any(is_grpc_exchange(exchange) for exchange in exchanges)
    grpc, no_grpc = grpc_checker(spec.grpc_source()) if has_grpc else (None, "")

    entries: List[Dict[str, Any]] = []
    verdicts: List[Any] = []
    for position, exchange in enumerate(exchanges):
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
        if spec.unreadable is not None:
            # A version read for its schemas only (SCT-9.6): no exchange lands anywhere.
            if _is_http(exchange):
                next(http_resolutions)
            resolution = Resolution(OUTCOME_NO_OPERATIONS, spec.unreadable)
        elif is_message_exchange(exchange):
            if messages is None:
                resolution = Resolution(
                    OUTCOME_NO_CHANNEL,
                    "This version declares no AsyncAPI channels, so a message cannot be checked against it.",
                )
            else:
                resolution = messages.resolve(exchange, mode=mode)
                if resolution.resolved:
                    checks.append(messages.check(exchange, resolution, mode=mode))
        elif is_graphql_exchange(exchange):
            if graphql is None:
                resolution = Resolution(OUTCOME_NO_SCHEMA, NO_GRAPHQL_SCHEMA)
            else:
                resolution = graphql.resolve(exchange)
                if resolution.resolved:
                    checks.append(graphql.check(exchange, resolution, mode=mode))
        elif is_grpc_exchange(exchange):
            if grpc is None:
                resolution = Resolution(OUTCOME_NO_DESCRIPTORS, no_grpc)
            else:
                resolution = grpc.resolve(exchange)
                if resolution.resolved:
                    checks.append(grpc.check(exchange, resolution, mode=mode))
        else:
            resolution = next(http_resolutions)
        if resolution.resolved and _is_http(exchange):
            if exchange.get("request"):
                checks.append(requests.check(exchange, resolution))
            if exchange.get("response"):
                response_check = responses.check(exchange, resolution, mode=mode)
                response_key = response_check.response_key
                checks.append(response_check)
        extra = extra_checks[position] if extra_checks is not None and position < len(extra_checks) else None
        if extra is not None and resolution.resolved:
            checks.append(extra)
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
        "coverage": _coverage(index, entries, messages, graphql, grpc),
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
