"""``/v1/tenants/{tenant}/contracts`` — saved contracts over REST, SCT-3.2 (#7386).

Create, read, update, delete and restore contracts; add, edit, reorder, enable / disable and delete
their cases; list and read their revisions. The SCT-3.1 store (:mod:`app.contract_store`) keeps the
rows; :mod:`app.contract_service` does the steps around it.

* **Permissions** (``docs/contracts-permission-matrix.json``): ``contracts:view`` reads,
  ``contracts:create`` creates, ``contracts:edit`` changes a contract and its cases,
  ``contracts:delete`` deletes and restores. API keys: ``contracts:read`` for reads,
  ``contracts:write`` for create and edit; delete and restore take a full-access key.
* **Audit**: every write appends one ``access_audit`` row
  (:func:`app.contracts_audit.record_contract_audit`) — no payload, only ids, the handle, the change
  and the fields named.
* **Optimistic concurrency**: a read of a contract or its cases answers ``ETag: "<revision hash>"``;
  a case write that sends it back as ``If-Match`` is refused with ``412`` when the cases changed in
  between. Without ``If-Match`` a write that races another is refused with ``409``.
* **Validation on write**: every exchange is redacted (SCT-3.7) and every case resolved against the
  contract's bound version; the result comes back as ``advice``. A case that resolves to no operation
  is saved and flagged, not refused.
* **Soft delete**: a deleted contract keeps its cases and revisions; ``?state=deleted`` lists it
  and ``POST …/restore`` brings it back.
"""

from __future__ import annotations

import base64
import binascii
import json
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .auth import validate_authentication
from .consumer_contract_store import actor_from_auth
from .contract_exchange import ExchangeParseError
from .contract_exchange_sources import parse_exchange_input
from .contract_model import (
    POLICY_LATEST_PUBLISHED,
    ContractFields,
    ContractInvalidError,
    ContractTooLargeError,
)
from .contract_service import (
    CODE_PRECONDITION_FAILED,
    add_cases,
    build_case_redactor,
    case_advice,
    etag,
    load_bound_version,
    parse_if_match,
    remove_case,
    reorder_cases,
    resolve_project_id,
    resolve_team_id,
    update_case,
)
from .contract_settings_service import workspace_defaults
from .contract_store import (
    ContractConflictError,
    ContractNotFoundError,
    create_contract,
    delete_contract,
    find_deleted_contract,
    list_cases,
    list_contracts,
    list_revisions,
    read_contract,
    read_revision,
    restore_contract,
    save_cases,
    update_contract,
)
from .contracts_audit import record_contract_audit
from .database import db
from .intake_scrub_policy import load_tenant_scrub_policy
from .permissions import Action, Resource, enforce_permission
from .revision_deprecation import is_uuid_string

__all__ = ["router"]

router = APIRouter(prefix="/v1/tenants", tags=["contracts"])

#: ``contracts-case-not-found``: no such case in the contract.
CODE_CASE_NOT_FOUND = "contracts-case-not-found"

#: The latest verdict of a contract that has never finished a run.
VERDICT_NEVER_RUN = "never-run"

#: The verdicts the list filters on.
Verdict = Literal["passed", "failed", "unchecked", "never-run"]

#: The largest page of contracts, and the default.
MAX_PAGE = 100
DEFAULT_PAGE = 50
#: The largest page of revisions, and the default.
MAX_REVISIONS_PAGE = 200
DEFAULT_REVISIONS_PAGE = 50

_SLUG_PATH = Path(..., description="The contract's handle.", examples=["checkout-flow"])
_IF_MATCH = Header(
    default=None,
    alias="If-Match",
    description="The `ETag` of a read (the latest revision's content hash). A different latest revision is `412`.",
)


# ------------------------------------------------------------------------------------- models


class ContractRef(BaseModel):
    """A bound project, owner team or consumer."""

    id: str
    slug: Optional[str] = None
    name: Optional[str] = None
    deleted: bool = False


class ContractRevisionHead(BaseModel):
    """The latest revision of a contract's cases."""

    number: Optional[int] = None
    content_hash: Optional[str] = Field(default=None, description="The `ETag` of the cases; send it as `If-Match`.")
    case_count: Optional[int] = None
    created_at: Optional[datetime] = None


class ContractLatestRun(BaseModel):
    """The newest finished run of a contract."""

    number: int
    verdict: Optional[str] = None
    finished_at: Optional[datetime] = None


class ContractOut(BaseModel):
    """A saved contract (its cases are listed separately)."""

    id: str
    slug: str
    name: str
    description: Optional[str] = None
    project: ContractRef
    binding: Literal["ok", "project-deleted"]
    version_policy: str = Field(description="`pinned:<version>`, `latest-published` or `every-version`.")
    profile: str
    mode: str
    ignore: List[Dict[str, Any]] = Field(default_factory=list)
    labels: List[str] = Field(default_factory=list)
    owner_team: Optional[ContractRef] = None
    consumer: Optional[ContractRef] = None
    revision: ContractRevisionHead
    latest_verdict: Verdict = Field(
        default=VERDICT_NEVER_RUN, description="The newest finished run's verdict; `never-run` when it has none."
    )
    latest_run: Optional[ContractLatestRun] = Field(default=None, description="The newest finished run, or `null`.")
    created_at: Optional[datetime] = None
    created_by_label: Optional[str] = None
    updated_at: Optional[datetime] = None
    updated_by_label: Optional[str] = None
    deleted_at: Optional[datetime] = None
    deleted_by_label: Optional[str] = None
    delete_reason: Optional[str] = None


class ContractPage(BaseModel):
    """One page of contracts."""

    items: List[ContractOut]
    next_cursor: Optional[str] = Field(
        default=None, description="Pass as `cursor` for the next page; `null` at the end."
    )


class ContractCaseOut(BaseModel):
    """A case: an SCT-1.3 exchange, a workflow trace, or a payload for a schema, with its name, expectation,
    tags and enabled flag."""

    id: str
    position: int
    kind: Literal["exchange", "trace", "schema"] = Field(
        default="exchange",
        description=(
            "`exchange`: one exchange; `trace`: a recorded run of an Arazzo workflow; `schema`: a payload "
            "checked against a schema of the version."
        ),
    )
    name: str
    exchange: Optional[Dict[str, Any]] = Field(
        default=None,
        description="The redacted `apiome.contract.exchange/v1` exchange (`null` for a trace or a schema case).",
    )
    trace: Optional[Dict[str, Any]] = Field(
        default=None,
        description="The redacted `apiome.contract.trace/v1` document of a trace case (`null` for the other kinds).",
    )
    payload: Optional[Dict[str, Any]] = Field(
        default=None,
        description=(
            "The redacted `apiome.contract.payload/v1` document of a schema case: `schema` (a component schema's "
            "name, or a JSON Pointer), `body`, `name` and `expect` (`null` for the other kinds)."
        ),
    )
    expect: str
    operation: Optional[Dict[str, Any]] = None
    tags: List[str] = Field(default_factory=list)
    enabled: bool = True
    redactions: List[str] = Field(
        default_factory=list,
        description=(
            "JSON pointers into `exchange` (into `trace` for a trace case, into `payload` for a schema case) whose "
            "values were redacted."
        ),
    )
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class ContractCaseList(BaseModel):
    """A contract's cases, in order (at most 500)."""

    items: List[ContractCaseOut]
    revision: ContractRevisionHead


class CaseAdviceOut(BaseModel):
    """What one case resolves to in the bound version."""

    id: Optional[str] = None
    position: Optional[int] = None
    name: Optional[str] = None
    resolved: bool
    outcome: str = Field(
        description=(
            "`matched`, `no-path`, `no-method`, `ambiguous`, `hint-mismatch`, …; for a schema case `schema` (the "
            "version has its schema) or `schema-missing`; `no-operations` for an exchange or trace case of a "
            "version that declares nothing to call."
        )
    )
    reason: str
    operation: Optional[Dict[str, Any]] = None


class ContractAdvice(BaseModel):
    """The cases resolved against the contract's bound version (advice, never a refusal)."""

    status: Literal["resolved", "unavailable"]
    reference: Optional[str] = Field(default=None, description="The `project/{slug}/{version}` the policy names.")
    version: Optional[Dict[str, Any]] = None
    reason: Optional[str] = Field(default=None, description="Why the version could not be read (`unavailable`).")
    unresolved: int = 0
    cases: List[CaseAdviceOut] = Field(default_factory=list)


class ContractWriteOut(BaseModel):
    """The result of a write: the contract, its cases and the advice when cases were checked."""

    contract: ContractOut
    cases: Optional[List[ContractCaseOut]] = None
    advice: Optional[ContractAdvice] = None
    revision_created: bool = Field(default=False, description="Whether the write added a revision.")


class ContractRevisionSummary(BaseModel):
    """One revision, without its cases."""

    number: int
    content_hash: str
    case_count: int
    author_label: Optional[str] = None
    message: Optional[str] = None
    created_at: Optional[datetime] = None


class ContractRevisionPage(BaseModel):
    """One page of revisions, newest first."""

    items: List[ContractRevisionSummary]
    next_before: Optional[int] = Field(
        default=None, description="Pass as `before` for the next page; `null` at the end."
    )


class ContractRevisionOut(ContractRevisionSummary):
    """One revision with its cases exactly as they were saved."""

    cases: List[Dict[str, Any]]


_SETTINGS_DOC = {
    "name": "Display name (1–255 characters).",
    "description": "Free text (at most 5,000 characters).",
    "project": "The bound project: its id or slug.",
    "version_policy": "`pinned:<version label or revision id>`, `latest-published` (default) or `every-version`.",
    "profile": "`strict`, `balanced` (default) or `lenient`.",
    "mode": "`provider` (default) or `consumer`.",
    "ignore": "Ignore rules, as a check takes them (`code`, `pointer`, `operation`, `reason`, `expires`).",
    "owner_team": "The owner team: its id or slug.",
    "consumer": "A consumer of the registry: its id.",
    "labels": "Free-form labels (at most 50).",
}


class _CaseSource(BaseModel):
    """Cases as objects, or raw text read by an SCT-1.3 reader."""

    cases: Optional[List[Dict[str, Any]]] = Field(
        default=None,
        description=(
            "Cases: `apiome.contract.exchange/v1` exchanges with optional `tags` and `enabled`, trace cases "
            '`{kind: "trace", trace, name, tags, enabled}` holding an `apiome.contract.trace/v1` document, or schema '
            'cases `{kind: "schema", payload, tags, enabled}` holding an `apiome.contract.payload/v1` document '
            "(its `schema`, `body`, `name` and `expect`)."
        ),
    )
    input: Optional[str] = Field(
        default=None,
        description=(
            "Raw text to read cases from: exchange JSON, a HAR capture, HTTP messages, a curl command, event "
            "messages (`message`), GraphQL calls (`graphql`) or gRPC calls (`grpc`)."
        ),
    )
    source: Optional[Literal["json", "har", "http", "curl", "message", "graphql", "grpc"]] = Field(
        default=None, description="How to read `input`; detected when left out."
    )
    message: Optional[str] = Field(default=None, max_length=1000, description="The revision's message.")

    @model_validator(mode="after")
    def _one_source(self) -> "_CaseSource":
        """At most one of ``cases`` and ``input``; ``source`` only with ``input``."""
        if self.cases is not None and self.input is not None:
            raise ValueError("send `cases` or `input`, not both")
        if self.source is not None and self.input is None:
            raise ValueError("`source` says how to read `input`")
        return self


class ContractCreateBody(_CaseSource):
    """The body of ``POST …/contracts``."""

    model_config = ConfigDict(extra="forbid")

    slug: str = Field(
        description="The handle: lowercase letters, digits and inner hyphens (1–128).", examples=["checkout-flow"]
    )
    name: str = Field(description=_SETTINGS_DOC["name"], examples=["Checkout flow"])
    project: str = Field(description=_SETTINGS_DOC["project"], examples=["petstore"])
    description: Optional[str] = Field(default=None, description=_SETTINGS_DOC["description"])
    version_policy: str = Field(default=POLICY_LATEST_PUBLISHED, description=_SETTINGS_DOC["version_policy"])
    profile: Optional[str] = Field(
        default=None, description=_SETTINGS_DOC["profile"] + " Left out: the workspace's default (SCT-6.8)."
    )
    mode: Optional[str] = Field(
        default=None, description=_SETTINGS_DOC["mode"] + " Left out: the workspace's default (SCT-6.8)."
    )
    ignore: List[Dict[str, Any]] = Field(default_factory=list, description=_SETTINGS_DOC["ignore"])
    owner_team: Optional[str] = Field(default=None, description=_SETTINGS_DOC["owner_team"])
    consumer: Optional[str] = Field(default=None, description=_SETTINGS_DOC["consumer"])
    labels: List[str] = Field(default_factory=list, description=_SETTINGS_DOC["labels"])


class ContractUpdateBody(BaseModel):
    """The body of ``PATCH …/contracts/{slug}``: only the fields sent change."""

    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(default=None, description=_SETTINGS_DOC["name"])
    description: Optional[str] = Field(default=None, description=_SETTINGS_DOC["description"] + " `null` clears it.")
    project: Optional[str] = Field(default=None, description=_SETTINGS_DOC["project"])
    version_policy: Optional[str] = Field(default=None, description=_SETTINGS_DOC["version_policy"])
    profile: Optional[str] = Field(default=None, description=_SETTINGS_DOC["profile"])
    mode: Optional[str] = Field(default=None, description=_SETTINGS_DOC["mode"])
    ignore: Optional[List[Dict[str, Any]]] = Field(default=None, description=_SETTINGS_DOC["ignore"])
    owner_team: Optional[str] = Field(default=None, description=_SETTINGS_DOC["owner_team"] + " `null` clears it.")
    consumer: Optional[str] = Field(default=None, description=_SETTINGS_DOC["consumer"] + " `null` clears it.")
    labels: Optional[List[str]] = Field(default=None, description=_SETTINGS_DOC["labels"])


class ContractCasesAddBody(_CaseSource):
    """The body of ``POST …/contracts/{slug}/cases``: one or many cases."""

    model_config = ConfigDict(extra="forbid")

    position: Optional[int] = Field(
        default=None, ge=0, description="Where the first new case goes (0-based); the end when left out."
    )


class ContractCaseUpdateBody(BaseModel):
    """The body of ``PATCH …/cases/{case_id}``: only the fields sent change."""

    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = None
    expect: Optional[Literal["valid", "invalid"]] = None
    operation: Optional[Dict[str, Any]] = Field(default=None, description="The operation hint; `null` removes it.")
    protocol: Optional[str] = None
    request: Optional[Dict[str, Any]] = None
    response: Optional[Dict[str, Any]] = None
    event: Optional[Dict[str, Any]] = Field(
        default=None,
        description=(
            "A message case's whole `message` object — channel, messageId, key, correlationId, headers, payload "
            "(message cases only; named `event` because `message` is the revision's message)."
        ),
    )
    trace: Optional[Dict[str, Any]] = Field(
        default=None, description="A trace case's whole `apiome.contract.trace/v1` document (trace cases only)."
    )
    payload: Optional[Dict[str, Any]] = Field(
        default=None,
        description=(
            "A schema case's whole `apiome.contract.payload/v1` document (schema cases only). A `name` or `expect` "
            "it leaves out is kept."
        ),
    )
    tags: Optional[List[str]] = None
    enabled: Optional[bool] = Field(default=None, description="`false` disables the case: a run skips it.")
    message: Optional[str] = Field(default=None, max_length=1000, description="The revision's message.")


class ContractCasesReorderBody(BaseModel):
    """The body of ``POST …/cases/reorder``."""

    model_config = ConfigDict(extra="forbid")

    order: List[str] = Field(description="Every case id of the contract, once each, in the new order.")
    message: Optional[str] = Field(default=None, max_length=1000, description="The revision's message.")


# ------------------------------------------------------------------------------------ helpers


def _tenant_id(auth_data: Dict[str, Any]) -> str:
    """The authenticated tenant, or ``403``."""
    tenant_id = auth_data.get("tenant_id")
    if not tenant_id:
        raise HTTPException(status_code=403, detail="No tenant context for this credential.")
    return str(tenant_id)


def _http_error(exc: Exception) -> HTTPException:
    """A store or model error as the HTTP error it answers.

    Args:
        exc: The error.

    Returns:
        ``404`` not found; ``409`` conflict (with ``current_hash``); ``413`` too large; ``422``
        invalid (with ``location``).
    """
    if isinstance(exc, ContractNotFoundError):
        return HTTPException(status_code=404, detail={"code": exc.code, "message": str(exc)})
    if isinstance(exc, ContractConflictError):
        detail: Dict[str, Any] = {"code": exc.code, "message": str(exc)}
        if exc.current_hash:
            detail["current_hash"] = exc.current_hash
        return HTTPException(status_code=409, detail=detail)
    if isinstance(exc, ContractTooLargeError):
        return HTTPException(status_code=413, detail={"code": exc.code, "message": str(exc), "location": exc.location})
    if isinstance(exc, ContractInvalidError):
        return HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc), "location": exc.location})
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail={"code": CODE_CASE_NOT_FOUND, "message": str(exc)})
    raise exc


_ERRORS = (ContractNotFoundError, ContractConflictError, ContractInvalidError, LookupError)


def _precondition_failed(current_hash: Optional[str]) -> HTTPException:
    """``412``: the cases changed since the caller read them."""
    return HTTPException(
        status_code=412,
        detail={
            "code": CODE_PRECONDITION_FAILED,
            "message": "The contract's cases changed since they were read; read them again and retry.",
            "current_hash": current_hash,
        },
    )


def _out(contract: Dict[str, Any]) -> Dict[str, Any]:
    """A stored contract with its latest verdict: the newest finished run's, else ``never-run``."""
    latest = contract.get("latest_run")
    verdict = latest.get("verdict") if latest else None
    return {**contract, "latest_verdict": verdict or VERDICT_NEVER_RUN}


def _set_etag(response: Response, contract: Dict[str, Any]) -> None:
    """Answer the contract's revision hash as ``ETag``."""
    tag = etag((contract.get("revision") or {}).get("content_hash"))
    if tag:
        response.headers["ETag"] = tag


def _read_input(text: str, source: Optional[str]) -> List[Dict[str, Any]]:
    """Read raw text into exchanges with an SCT-1.3 reader.

    Raises:
        ContractTooLargeError: Over 5,000 exchanges or a body over 2 MiB.
        ContractInvalidError: Text the reader cannot read (``location: input``).
    """
    try:
        document = parse_exchange_input(text, source=source)
    except ExchangeParseError as exc:
        error_type = ContractTooLargeError if exc.code == "LIMIT_EXCEEDED" else ContractInvalidError
        raise error_type(str(exc), location="input") from exc
    return list(document["exchanges"])


def _new_cases(body: _CaseSource) -> List[Any]:
    """The cases a body sends, as objects or read from ``input``."""
    if body.input is not None:
        return _read_input(body.input, body.source)
    return list(body.cases or [])


def _entropy(tenant_id: str) -> bool:
    """Whether the workspace's intake scrub policy runs the high-entropy heuristic."""
    return bool(load_tenant_scrub_policy(tenant_id).entropy_detection)


def _project_stub(tenant_id: str, project_id: str, version_policy: str) -> Dict[str, Any]:
    """Enough of a not-yet-saved contract for :func:`load_bound_version`."""
    rows = db.execute_query(
        "SELECT slug FROM apiome.projects WHERE id = %s::uuid AND tenant_id = %s::uuid AND deleted_at IS NULL",
        (project_id, tenant_id),
    )
    slug = dict(rows[0])["slug"] if rows else None
    return {"project": {"slug": slug, "deleted": slug is None}, "version_policy": version_policy}


def _live(tenant_id: str, slug: str) -> Dict[str, Any]:
    """A live contract by handle (``404`` otherwise)."""
    try:
        return read_contract(db.execute_query, tenant_id, slug=slug)
    except ContractNotFoundError as exc:
        raise _http_error(exc) from exc


def _save(
    tenant_id: str,
    slug: str,
    auth_data: Dict[str, Any],
    user_id: str,
    build: Any,
    *,
    if_match: Optional[str],
    message: Optional[str],
    change: str,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], Dict[str, Any], bool]:
    """Read the cases, build the new list, redact, save, audit and advise.

    Args:
        tenant_id: The caller's tenant.
        slug: The live contract's handle.
        auth_data: The authenticated principal.
        user_id: The acting user (from :func:`enforce_permission`).
        build: ``(current cases) -> (new list, previous)`` (see :mod:`app.contract_service`).
        if_match: The ``If-Match`` header.
        message: The revision's message.
        change: The audit row's ``change`` (``cases-add``, ``case-update``, …).

    Returns:
        ``(contract, cases, advice, revision_created)``.

    Raises:
        HTTPException: 404, 409, 412, 413 or 422.
    """
    try:
        expected = parse_if_match(if_match)
        contract = read_contract(db.execute_query, tenant_id, slug=slug)
        head = contract["revision"]["content_hash"]
        if expected is not None and expected != head:
            raise _precondition_failed(head)
        current = list_cases(db.execute_query, tenant_id, contract["id"])
        cases, previous = build(current)
        bound = load_bound_version(contract, tenant_id, db)
        redact = build_case_redactor(bound, entropy_detection=_entropy(tenant_id), previous=previous)
        saved, created = save_cases(
            db,
            tenant_id,
            slug,
            cases,
            actor=actor_from_auth(auth_data, user_id),
            redact=redact,
            message=message,
            expected_hash=head,
        )
    except ContractConflictError as exc:
        if if_match is not None and parse_if_match(if_match) is not None:
            raise _precondition_failed(exc.current_hash) from exc
        raise _http_error(exc) from exc
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    stored = list_cases(db.execute_query, tenant_id, saved["id"])
    if created:
        record_contract_audit(
            db,
            auth_data,
            "contracts.contract.update",
            contract_id=saved["id"],
            detail={
                "slug": slug,
                "change": change,
                "case_count": len(stored),
                "revision_id": str(saved["revision"]["number"]),
                "route": "contracts",
            },
        )
    return saved, stored, case_advice(bound, stored), created


def _bindings(tenant_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
    """Request fields as store fields: ``project`` → ``project_id`` (by id or slug), and so on."""
    out: Dict[str, Any] = {}
    for key, value in values.items():
        if key == "project":
            out["project_id"] = resolve_project_id(db.execute_query, tenant_id, value)
        elif key == "owner_team":
            out["owner_team_id"] = resolve_team_id(db.execute_query, tenant_id, value) if value is not None else None
        elif key == "consumer":
            if value is not None and not is_uuid_string(str(value)):
                raise ContractInvalidError("a consumer is named by its id", location="consumer")
            out["consumer_id"] = value
        elif key in ("ignore", "labels"):
            out[key] = tuple(value or ())
        else:
            out[key] = value
    return out


def _encode_cursor(contract: Dict[str, Any]) -> str:
    """The opaque cursor after a contract: base64url of ``[slug, id]``."""
    raw = json.dumps([contract["slug"], contract["id"]]).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(cursor: Optional[str]) -> Optional[Tuple[str, str]]:
    """Read a cursor from :func:`_encode_cursor` (``422`` when it is not one)."""
    if not cursor:
        return None
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        slug, contract_id = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if not isinstance(slug, str) or not is_uuid_string(str(contract_id)):
            raise ValueError("not a cursor")
        return slug, str(contract_id)
    except (ValueError, TypeError, binascii.Error, UnicodeDecodeError) as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "contracts-contract-invalid",
                "message": "not a cursor from this list",
                "location": "cursor",
            },
        ) from exc


# ---------------------------------------------------------------------------------- contracts


@router.get(
    "/{tenant_slug}/contracts",
    summary="List contracts",
    description=(
        "One page of the workspace's saved contracts, ordered by handle.\n\n"
        "Filters: `q` (a substring of the handle, name or description), `project` and `owner` (an id or a slug), "
        "`label` (exact), `verdict` (the newest finished run's; `never-run` for a contract with none) and "
        "`state=deleted` (the deleted contracts, to restore one). Pages hold at most 100; follow `next_cursor`.\n\n"
        "Requires `contracts:view`; API keys need `contracts:read`."
    ),
    response_model=ContractPage,
)
def list_saved_contracts(
    tenant_slug: str,
    q: Optional[str] = Query(
        default=None, max_length=200, description="A substring of the handle, name or description."
    ),
    project: Optional[str] = Query(
        default=None, max_length=200, description="Only contracts bound to this project (id or slug)."
    ),
    owner: Optional[str] = Query(
        default=None, max_length=200, description="Only contracts owned by this team (id or slug)."
    ),
    label: Optional[str] = Query(default=None, max_length=100, description="Only contracts carrying this label."),
    verdict: Optional[Verdict] = Query(default=None, description="Only contracts whose latest run has this verdict."),
    state: Literal["live", "deleted"] = Query(default="live", description="`deleted` lists the deleted contracts."),
    limit: int = Query(default=DEFAULT_PAGE, ge=1, le=MAX_PAGE, description="Page size (at most 100)."),
    cursor: Optional[str] = Query(default=None, max_length=1000, description="`next_cursor` of the previous page."),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """List the workspace's contracts.

    Args:
        tenant_slug: The tenant in the URL (the credential's tenant scopes every lookup).
        q: Search text.
        project: Project filter.
        owner: Owner team filter.
        label: Label filter.
        verdict: Latest-verdict filter.
        state: ``live`` or ``deleted``.
        limit: Page size.
        cursor: The previous page's ``next_cursor``.
        auth_data: The authenticated principal.

    Returns:
        ``{items, next_cursor}``.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.CONTRACTS, Action.VIEW)
    tenant_id = _tenant_id(auth_data)
    after = _decode_cursor(cursor)
    try:
        project_id = resolve_project_id(db.execute_query, tenant_id, project) if project else None
        team_id = resolve_team_id(db.execute_query, tenant_id, owner) if owner else None
    except ContractInvalidError:
        return {"items": [], "next_cursor": None}
    rows = list_contracts(
        db.execute_query,
        tenant_id,
        search=(q or "").strip() or None,
        project_id=project_id,
        owner_team_id=team_id,
        label=(label or "").strip() or None,
        verdict=verdict,
        deleted=state == "deleted",
        limit=limit + 1,
        after=after,
    )
    page = rows[:limit]
    return {
        "items": [_out(row) for row in page],
        "next_cursor": _encode_cursor(page[-1]) if len(rows) > limit and page else None,
    }


@router.post(
    "/{tenant_slug}/contracts",
    status_code=201,
    summary="Create a contract",
    description=(
        "Save a contract bound to a project, with its first cases (revision 1, possibly with no cases).\n\n"
        "Cases come as `cases` (exchanges with optional `tags` and `enabled`) or as raw `input` text "
        "(exchange JSON, a HAR capture, HTTP messages or a curl command; `source` says which). Every exchange is "
        "redacted before it is stored. Each case is resolved against the version the policy names and the result "
        "is returned as `advice`: a case that resolves to no operation is saved and flagged.\n\n"
        "At most 500 cases (`413`). A handle another contract has, or a deleted one still holds, is `409`. "
        "Requires `contracts:create`; "
        "API keys need `contracts:write`."
    ),
    response_model=ContractWriteOut,
)
def create_saved_contract(
    tenant_slug: str,
    response: Response,
    body: ContractCreateBody = Body(...),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Create a contract.

    Args:
        tenant_slug: The tenant in the URL.
        response: The response (its ``ETag`` is set).
        body: The contract and its first cases.
        auth_data: The authenticated principal.

    Returns:
        ``{contract, cases, advice, revision_created}``.

    Raises:
        HTTPException: 409, 413 or 422.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.CONTRACTS, Action.CREATE)
    tenant_id = _tenant_id(auth_data)
    try:
        values = _bindings(
            tenant_id,
            body.model_dump(include={"project", "owner_team", "consumer", "ignore", "labels"}, exclude_none=True),
        )
        defaults = workspace_defaults(db.execute_query, tenant_id)
        fields = ContractFields(
            name=body.name,
            description=body.description,
            version_policy=body.version_policy,
            profile=body.profile or defaults["profile"],
            mode=body.mode or defaults["mode"],
            **values,
        )
        cases = _new_cases(body)
        bound = load_bound_version(_project_stub(tenant_id, fields.project_id, body.version_policy), tenant_id, db)
        redact = build_case_redactor(bound, entropy_detection=_entropy(tenant_id), previous=[None] * len(cases))
        contract = create_contract(
            db,
            tenant_id,
            body.slug,
            fields,
            cases,
            actor=actor_from_auth(auth_data, user_id),
            redact=redact,
            message=body.message,
        )
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    stored = list_cases(db.execute_query, tenant_id, contract["id"])
    record_contract_audit(
        db,
        auth_data,
        "contracts.contract.create",
        contract_id=contract["id"],
        detail={"slug": contract["slug"], "case_count": len(stored), "revision_id": "1", "route": "contracts"},
    )
    _set_etag(response, contract)
    return {
        "contract": _out(contract),
        "cases": stored,
        "advice": case_advice(bound, stored),
        "revision_created": True,
    }


@router.get(
    "/{tenant_slug}/contracts/{contract_slug}",
    summary="Read a contract",
    description=(
        "A live contract's settings, binding and latest revision. `ETag` is the latest revision's content hash: "
        "send it as `If-Match` on a case write. Requires `contracts:view`; API keys need `contracts:read`."
    ),
    response_model=ContractOut,
)
def read_saved_contract(
    tenant_slug: str,
    response: Response,
    contract_slug: str = _SLUG_PATH,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Read one contract.

    Args:
        tenant_slug: The tenant in the URL.
        response: The response (its ``ETag`` is set).
        contract_slug: The handle.
        auth_data: The authenticated principal.

    Returns:
        The contract.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.CONTRACTS, Action.VIEW)
    contract = _live(_tenant_id(auth_data), contract_slug)
    _set_etag(response, contract)
    return _out(contract)


@router.patch(
    "/{tenant_slug}/contracts/{contract_slug}",
    summary="Edit a contract",
    description=(
        "Change a contract's settings: only the fields sent change; the handle never does. Its cases and revisions "
        "are untouched. When the project or the version policy changes, the cases are resolved against the newly "
        "bound version and returned as `advice`. Requires `contracts:edit`; API keys need `contracts:write`."
    ),
    response_model=ContractWriteOut,
)
def update_saved_contract(
    tenant_slug: str,
    response: Response,
    contract_slug: str = _SLUG_PATH,
    body: ContractUpdateBody = Body(...),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Edit a contract's settings.

    Args:
        tenant_slug: The tenant in the URL.
        response: The response (its ``ETag`` is set).
        contract_slug: The handle.
        body: The fields to change.
        auth_data: The authenticated principal.

    Returns:
        ``{contract, advice}`` (``advice`` only when the binding changed).

    Raises:
        HTTPException: 404 or 422.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.CONTRACTS, Action.EDIT)
    tenant_id = _tenant_id(auth_data)
    sent = body.model_dump(exclude_unset=True)
    if not sent:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "contracts-contract-invalid",
                "message": "name at least one field to change",
                "location": "body",
            },
        )
    try:
        changes = _bindings(tenant_id, sent)
        contract = update_contract(db, tenant_id, contract_slug, changes, actor=actor_from_auth(auth_data, user_id))
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    record_contract_audit(
        db,
        auth_data,
        "contracts.contract.update",
        contract_id=contract["id"],
        detail={"slug": contract["slug"], "change": "settings", "fields": sorted(sent), "route": "contracts"},
    )
    advice = None
    if {"project", "version_policy"} & set(sent):
        stored = list_cases(db.execute_query, tenant_id, contract["id"])
        advice = case_advice(load_bound_version(contract, tenant_id, db), stored)
    _set_etag(response, contract)
    return {"contract": _out(contract), "advice": advice, "revision_created": False}


@router.delete(
    "/{tenant_slug}/contracts/{contract_slug}",
    summary="Delete a contract",
    description=(
        "Soft-delete a contract: it leaves the list and its handle stays reserved, and its cases and revisions are "
        "kept. `GET …/contracts?state=deleted` lists it and `POST …/{id}/restore` brings it back. Requires "
        "`contracts:delete`; API keys must be full access."
    ),
    response_model=ContractOut,
)
def delete_saved_contract(
    tenant_slug: str,
    contract_slug: str = _SLUG_PATH,
    reason: Optional[str] = Query(default=None, max_length=500, description="Why (kept with the contract)."),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Soft-delete a contract.

    Args:
        tenant_slug: The tenant in the URL.
        contract_slug: The handle.
        reason: Why it is deleted.
        auth_data: The authenticated principal.

    Returns:
        The deleted contract (its ``id`` is what restore takes).

    Raises:
        HTTPException: 404 or 422.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.CONTRACTS, Action.DELETE)
    tenant_id = _tenant_id(auth_data)
    try:
        contract = delete_contract(
            db, tenant_id, contract_slug, actor=actor_from_auth(auth_data, user_id), reason=reason
        )
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    record_contract_audit(
        db,
        auth_data,
        "contracts.contract.delete",
        contract_id=contract["id"],
        detail={"slug": contract["slug"], "reason": contract.get("delete_reason"), "route": "contracts"},
    )
    return _out(contract)


@router.post(
    "/{tenant_slug}/contracts/{contract_slug}/restore",
    summary="Restore a deleted contract",
    description=(
        "Bring a deleted contract back with its cases and every revision. Name it by its id, or by the handle it "
        "had (the most recently deleted contract with that handle). A live contract that has taken the handle "
        "since is `409`. Requires `contracts:delete`; API keys must be full access."
    ),
    response_model=ContractOut,
)
def restore_saved_contract(
    tenant_slug: str,
    response: Response,
    contract_slug: str = Path(..., description="The deleted contract's id, or the handle it had."),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Restore a soft-deleted contract.

    Args:
        tenant_slug: The tenant in the URL.
        response: The response (its ``ETag`` is set).
        contract_slug: The id, or the handle it had.
        auth_data: The authenticated principal.

    Returns:
        The restored contract.

    Raises:
        HTTPException: 404 or 409.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.CONTRACTS, Action.DELETE)
    tenant_id = _tenant_id(auth_data)
    try:
        contract_id = (
            contract_slug
            if is_uuid_string(contract_slug)
            else find_deleted_contract(db.execute_query, tenant_id, contract_slug)
        )
        if contract_id is None:
            raise ContractNotFoundError(f"No deleted contract '{contract_slug}' in this workspace.")
        contract = restore_contract(db, tenant_id, contract_id, actor=actor_from_auth(auth_data, user_id))
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    record_contract_audit(
        db,
        auth_data,
        "contracts.contract.update",
        contract_id=contract["id"],
        detail={"slug": contract["slug"], "change": "restore", "route": "contracts"},
    )
    _set_etag(response, contract)
    return _out(contract)


# -------------------------------------------------------------------------------------- cases


@router.get(
    "/{tenant_slug}/contracts/{contract_slug}/cases",
    summary="List a contract's cases",
    description=(
        "Every case of the contract, in order (at most 500), with the latest revision. `ETag` is that revision's "
        "content hash. Requires `contracts:view`; API keys need `contracts:read`."
    ),
    response_model=ContractCaseList,
)
def list_contract_cases(
    tenant_slug: str,
    response: Response,
    contract_slug: str = _SLUG_PATH,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """List a contract's cases.

    Args:
        tenant_slug: The tenant in the URL.
        response: The response (its ``ETag`` is set).
        contract_slug: The handle.
        auth_data: The authenticated principal.

    Returns:
        ``{items, revision}``.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.CONTRACTS, Action.VIEW)
    tenant_id = _tenant_id(auth_data)
    contract = _live(tenant_id, contract_slug)
    _set_etag(response, contract)
    return {"items": list_cases(db.execute_query, tenant_id, contract["id"]), "revision": contract["revision"]}


def _case_write(
    response: Response,
    saved: Dict[str, Any],
    stored: List[Dict[str, Any]],
    advice: Dict[str, Any],
    created: bool,
    only: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """The answer of a case write: the contract, the cases (or just ``only``), the advice."""
    _set_etag(response, saved)
    cases = [case for case in stored if only is None or case["id"] in only]
    return {"contract": _out(saved), "cases": cases, "advice": advice, "revision_created": created}


@router.post(
    "/{tenant_slug}/contracts/{contract_slug}/cases",
    status_code=201,
    summary="Add cases",
    description=(
        "Add one or many cases, at the end or at `position`: as `cases` (exchanges with optional `tags` and "
        '`enabled`, trace cases, or schema cases `{kind: "schema", payload}` — a payload checked against a schema '
        "of the version) or as raw `input` (exchange JSON, a HAR capture, HTTP messages or a curl command). The cases "
        "are redacted, saved as a new revision and resolved against the bound version (`advice`). Send the `ETag` "
        "of your read as `If-Match` to be refused (`412`) when someone else changed the cases first. At most 500 "
        "cases in a contract (`413`). Requires `contracts:edit`; API keys need `contracts:write`."
    ),
    response_model=ContractWriteOut,
)
def add_contract_cases(
    tenant_slug: str,
    response: Response,
    contract_slug: str = _SLUG_PATH,
    body: ContractCasesAddBody = Body(...),
    if_match: Optional[str] = _IF_MATCH,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Add cases to a contract.

    Args:
        tenant_slug: The tenant in the URL.
        response: The response (its ``ETag`` is set).
        contract_slug: The handle.
        body: The cases and where they go.
        if_match: The revision hash the caller read.
        auth_data: The authenticated principal.

    Returns:
        ``{contract, cases (the added ones), advice, revision_created}``.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.CONTRACTS, Action.EDIT)
    tenant_id = _tenant_id(auth_data)
    try:
        new = _new_cases(body)
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    if not new:
        raise HTTPException(
            status_code=422,
            detail={"code": "contracts-contract-invalid", "message": "send at least one case", "location": "cases"},
        )
    before: List[str] = []

    def build(current: List[Dict[str, Any]]) -> Any:
        before.extend(case["id"] for case in current)
        return add_cases(current, new, position=body.position)

    saved, stored, advice, created = _save(
        tenant_id, contract_slug, auth_data, user_id, build, if_match=if_match, message=body.message, change="cases-add"
    )
    added = [case["id"] for case in stored if case["id"] not in before]
    return _case_write(response, saved, stored, advice, created, only=added)


@router.post(
    "/{tenant_slug}/contracts/{contract_slug}/cases/reorder",
    summary="Reorder cases",
    description=(
        "Put the cases in a new order: `order` names every case id once. Saved as a new revision. Honors "
        "`If-Match`. Requires `contracts:edit`; API keys need `contracts:write`."
    ),
    response_model=ContractWriteOut,
)
def reorder_contract_cases(
    tenant_slug: str,
    response: Response,
    contract_slug: str = _SLUG_PATH,
    body: ContractCasesReorderBody = Body(...),
    if_match: Optional[str] = _IF_MATCH,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Reorder a contract's cases.

    Args:
        tenant_slug: The tenant in the URL.
        response: The response (its ``ETag`` is set).
        contract_slug: The handle.
        body: The new order.
        if_match: The revision hash the caller read.
        auth_data: The authenticated principal.

    Returns:
        ``{contract, cases, advice, revision_created}``.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.CONTRACTS, Action.EDIT)
    saved, stored, advice, created = _save(
        _tenant_id(auth_data),
        contract_slug,
        auth_data,
        user_id,
        lambda current: reorder_cases(current, body.order),
        if_match=if_match,
        message=body.message,
        change="cases-reorder",
    )
    return _case_write(response, saved, stored, advice, created)


@router.patch(
    "/{tenant_slug}/contracts/{contract_slug}/cases/{case_id}",
    summary="Edit, enable or disable a case",
    description=(
        "Change one case: `name`, `expect`, `operation` (`null` removes the hint), `request`, `response`, `tags` "
        "or `enabled` (`false` disables it: a run skips it). A trace case changes `name`, `trace` (the whole "
        "document), `tags` or `enabled`. A schema case changes `name`, `expect`, `payload` (the whole document), "
        "`tags` or `enabled`. An edited exchange, trace or payload is redacted again. Saved as a new "
        "revision; honors `If-Match`. Requires `contracts:edit`; API keys need `contracts:write`."
    ),
    response_model=ContractWriteOut,
)
def update_contract_case(
    tenant_slug: str,
    response: Response,
    contract_slug: str = _SLUG_PATH,
    case_id: str = Path(..., description="The case's id."),
    body: ContractCaseUpdateBody = Body(...),
    if_match: Optional[str] = _IF_MATCH,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Edit one case.

    Args:
        tenant_slug: The tenant in the URL.
        response: The response (its ``ETag`` is set).
        contract_slug: The handle.
        case_id: The case.
        body: The fields to change.
        if_match: The revision hash the caller read.
        auth_data: The authenticated principal.

    Returns:
        ``{contract, cases (the edited one), advice, revision_created}``.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.CONTRACTS, Action.EDIT)
    changes = body.model_dump(exclude_unset=True)
    message = changes.pop("message", None)
    change = "case-enable" if set(changes) == {"enabled"} else "case-update"
    saved, stored, advice, created = _save(
        _tenant_id(auth_data),
        contract_slug,
        auth_data,
        user_id,
        lambda current: update_case(current, case_id, changes),
        if_match=if_match,
        message=message,
        change=change,
    )
    return _case_write(response, saved, stored, advice, created, only=[case_id])


@router.delete(
    "/{tenant_slug}/contracts/{contract_slug}/cases/{case_id}",
    summary="Delete a case",
    description=(
        "Remove one case. Saved as a new revision; earlier revisions keep the case. Honors `If-Match`. Requires "
        "`contracts:edit`; API keys need `contracts:write`."
    ),
    response_model=ContractWriteOut,
)
def delete_contract_case(
    tenant_slug: str,
    response: Response,
    contract_slug: str = _SLUG_PATH,
    case_id: str = Path(..., description="The case's id."),
    message: Optional[str] = Query(default=None, max_length=1000, description="The revision's message."),
    if_match: Optional[str] = _IF_MATCH,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Delete one case.

    Args:
        tenant_slug: The tenant in the URL.
        response: The response (its ``ETag`` is set).
        contract_slug: The handle.
        case_id: The case.
        message: The revision's message.
        if_match: The revision hash the caller read.
        auth_data: The authenticated principal.

    Returns:
        ``{contract, cases (the remaining ones), advice, revision_created}``.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.CONTRACTS, Action.EDIT)
    saved, stored, advice, created = _save(
        _tenant_id(auth_data),
        contract_slug,
        auth_data,
        user_id,
        lambda current: remove_case(current, case_id),
        if_match=if_match,
        message=message,
        change="case-delete",
    )
    return _case_write(response, saved, stored, advice, created)


# ---------------------------------------------------------------------------------- revisions


@router.get(
    "/{tenant_slug}/contracts/{contract_slug}/revisions",
    summary="List a contract's revisions",
    description=(
        "The contract's revisions, newest first, without their cases. Pages hold at most 200; follow "
        "`next_before`. Requires `contracts:view`; API keys need `contracts:read`."
    ),
    response_model=ContractRevisionPage,
)
def list_contract_revisions(
    tenant_slug: str,
    contract_slug: str = _SLUG_PATH,
    limit: int = Query(
        default=DEFAULT_REVISIONS_PAGE, ge=1, le=MAX_REVISIONS_PAGE, description="Page size (at most 200)."
    ),
    before: Optional[int] = Query(default=None, ge=1, description="`next_before` of the previous page."),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """List a contract's revisions.

    Args:
        tenant_slug: The tenant in the URL.
        contract_slug: The handle.
        limit: Page size.
        before: Only revisions numbered below this.
        auth_data: The authenticated principal.

    Returns:
        ``{items, next_before}``.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.CONTRACTS, Action.VIEW)
    tenant_id = _tenant_id(auth_data)
    contract = _live(tenant_id, contract_slug)
    rows = list_revisions(db.execute_query, tenant_id, contract["id"], limit=limit + 1, before=before)
    page = rows[:limit]
    return {"items": page, "next_before": page[-1]["number"] if len(rows) > limit and page else None}


@router.get(
    "/{tenant_slug}/contracts/{contract_slug}/revisions/{revision_number}",
    summary="Read a revision",
    description=(
        "One revision with its cases exactly as they were saved. Requires `contracts:view`; API keys need "
        "`contracts:read`."
    ),
    response_model=ContractRevisionOut,
)
def read_contract_revision(
    tenant_slug: str,
    contract_slug: str = _SLUG_PATH,
    revision_number: int = Path(..., ge=1, description="The revision number (1 is the first)."),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Read one revision.

    Args:
        tenant_slug: The tenant in the URL.
        contract_slug: The handle.
        revision_number: The revision.
        auth_data: The authenticated principal.

    Returns:
        The revision with its cases.

    Raises:
        HTTPException: 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.CONTRACTS, Action.VIEW)
    tenant_id = _tenant_id(auth_data)
    contract = _live(tenant_id, contract_slug)
    try:
        return read_revision(db.execute_query, tenant_id, contract["id"], revision_number)
    except ContractNotFoundError as exc:
        raise _http_error(exc) from exc
