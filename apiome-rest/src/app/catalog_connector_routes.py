"""Catalog connector endpoints — CDG-1.1 (#5952).

```
GET    /v1/tenants/{t}/connectors
POST   /v1/tenants/{t}/connectors
GET    /v1/tenants/{t}/connectors/{id}
PATCH  /v1/tenants/{t}/connectors/{id}
DELETE /v1/tenants/{t}/connectors/{id}
POST   /v1/tenants/{t}/connectors/{id}/sync
GET    /v1/tenants/{t}/connectors/{id}/items
GET    /v1/tenants/{t}/connectors/{id}/runs
PUT    /v1/tenants/{t}/connectors/{id}/credentials
POST   /v1/tenants/{t}/connectors/dry-run
GET    /v1/tenants/{t}/refresh-runs
POST   /v1/tenants/{t}/connectors/{id}/items/{itemId}/link
POST   /v1/tenants/{t}/connectors/{id}/items/{itemId}/ignore
POST   /v1/tenants/{t}/connectors/{id}/items/{itemId}/unignore
POST   /v1/tenants/{t}/connectors/{id}/items/{itemId}/import
```

**Dry run and the ledger** (CDG-1.7): ``POST …/connectors/dry-run`` asks the provider for the
inventory a connector *would* sync, with credentials used for that call only — nothing is stored.
``GET …/refresh-runs`` is the one ledger of Git refresh jobs and connector runs, interleaved, each
labelled with its source.

**Item actions** (CDG-1.6) are what a person does with a shadow-API report row: link it to a
catalog item or Project, ignore it with a reason (kept, and the row reappears when the gateway
serves it on another host), stop ignoring it, or import it now. Nothing is linked without one of
these calls.

**Scoped by the authenticated tenant.** As on every ``/v1/tenants/{t}`` surface, the tenant in
the URL is informational; the caller's tenant scopes every read and write, so another tenant's
connector id is a 404.

**Permissions are the existing** ``imports`` **resource**: ``view`` lists and reads,
``create`` registers, ``edit`` updates, syncs and replaces credentials, ``delete`` deletes.

**Credentials are write-only.** ``PUT …/credentials`` seals the fields with the MCP credential
envelope and returns only their names; no route returns a credential, and the router uses
:class:`~app.redacted_validation_route.RedactedValidationRoute` so a malformed request's 422 does
not echo one either.

**Kinds may dry-run.** A kind whose source registered a connection check (``aws-apigateway``:
assume the role, ``GetAccount``) runs it on create and whenever the scope or base URL changes; a
failure is a 422 ``connector-check-failed`` whose ``detail.reason`` names the missing permission.
A kind that assumes a role stores no credential, so ``PUT …/credentials`` is a 422
``connector-credentials-refused``.

**Base URLs pass the SSRF rule** (:func:`app.catalog_connectors.check_connector_base_url`): a
private-range URL is a 422 with ``detail.reason = "private-address"`` unless the operator
allowlisted the range.

**Every mutation is audited** to the workflow audit under ``repository.connector.*``, so the
repository audit export carries it; no audit row holds a credential.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable, Dict, Mapping, Optional, TypeVar
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.concurrency import run_in_threadpool

from . import catalog_connector_store as store
from . import shadow_api_store
from .auth import validate_authentication
from .catalog_connector_sync import (
    check_connector_connection,
    connector_accepts_credentials,
    dry_run_connector,
    run_connector_sync,
    syncable_kinds,
    validate_connector_scope,
)
from .catalog_connectors import (
    CODE_CREDENTIALS_REFUSED,
    CODE_ENCRYPTION_UNCONFIGURED,
    CODE_INVALID,
    CODE_KIND_UNSUPPORTED,
    CODE_NAME_TAKEN,
    CODE_NOT_FOUND,
    CODE_SYNC_RUNNING,
    ITEM_STATUSES,
    KINDS,
    TRIGGER_MANUAL,
    ConnectorCreate,
    ConnectorCredentialsOut,
    ConnectorCredentialsPut,
    ConnectorDryRunOut,
    ConnectorDryRunRequest,
    ConnectorError,
    ConnectorItemIgnore,
    ConnectorItemLink,
    ConnectorItemOut,
    ConnectorItemPage,
    ConnectorListResponse,
    ConnectorOut,
    ConnectorRunOut,
    ConnectorRunPage,
    ConnectorUpdate,
    RefreshRunOut,
    RefreshRunPage,
    connector_base_url_from_settings,
    validate_credentials,
    validate_name,
    validate_scope,
)
from .database import db
from .keyset_pagination import (
    MAX_REVISION_PAGE_LIMIT,
    cursor_query,
    encode_key_cursor,
    include_total_query,
    limit_query,
    offset_query,
    page_of,
    parse_key_cursor,
    parse_time_id_cursor,
    time_id_key,
)
from .permissions import Action, Resource, enforce_permission
from .redacted_validation_route import RedactedValidationRoute

logger = logging.getLogger(__name__)

__all__ = [
    "AUDIT_CREATE",
    "AUDIT_CREDENTIALS",
    "AUDIT_DELETE",
    "AUDIT_ITEM_IGNORED",
    "AUDIT_ITEM_LINKED",
    "AUDIT_ITEM_UNIGNORED",
    "AUDIT_UPDATE",
    "router",
]

router = APIRouter(prefix="/v1/tenants", tags=["api-sources"], route_class=RedactedValidationRoute)

#: Workflow-audit actions this module writes (the sync engine writes ``repository.connector.sync``).
AUDIT_CREATE = "repository.connector.created"
AUDIT_UPDATE = "repository.connector.updated"
AUDIT_DELETE = "repository.connector.deleted"
AUDIT_CREDENTIALS = "repository.connector.credentials_replaced"
AUDIT_ITEM_LINKED = "repository.connector.item_linked"
AUDIT_ITEM_IGNORED = "repository.connector.item_ignored"
AUDIT_ITEM_UNIGNORED = "repository.connector.item_unignored"

#: The feature is called API Sources (ENF-1.3, #7989). Every endpoint lives under ``/api-sources``;
#: the original ``/connectors`` paths stay as deprecated aliases so existing clients keep working.
_BASE = "/{tenant_slug}/api-sources"
_LEGACY_BASE = "/{tenant_slug}/connectors"

F = TypeVar("F", bound=Callable[..., Any])


def _both_paths(method: str, suffix: str, **kwargs: Any) -> Callable[[F], F]:
    """Register one endpoint under ``/api-sources`` and, marked deprecated, under ``/connectors``.

    Args:
        method: The router method to register with (``"get"``, ``"post"``, ``"put"``, ``"patch"``
            or ``"delete"``).
        suffix: The path after the collection base, for example ``"/{connector_id}/runs"``; empty for
            the collection itself.
        **kwargs: Keyword arguments passed unchanged to both registrations (``response_model``,
            ``status_code`` and so on).

    Returns:
        A decorator that registers the function twice and returns it unchanged.
    """

    def decorate(func: F) -> F:
        register = getattr(router, method)
        register(_BASE + suffix, **kwargs)(func)
        register(_LEGACY_BASE + suffix, deprecated=True, **kwargs)(func)
        return func

    return decorate

#: HTTP status per refusal code; anything else is a 422.
_STATUS_BY_CODE = {
    CODE_NOT_FOUND: 404,
    CODE_NAME_TAKEN: 409,
    CODE_SYNC_RUNNING: 409,
    CODE_KIND_UNSUPPORTED: 409,
    CODE_ENCRYPTION_UNCONFIGURED: 503,
}


def _iso(value: Any) -> Optional[str]:
    """ISO text for a timestamp, or ``None``."""
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _text(value: Any) -> Optional[str]:
    """``str(value)``, or ``None``."""
    return None if value is None else str(value)


def _refusal(exc: ConnectorError) -> HTTPException:
    """Map a connector refusal onto its status."""
    return HTTPException(status_code=_STATUS_BY_CODE.get(exc.code, 422), detail=exc.as_detail())


def _tenant_id(auth_data: Mapping[str, Any]) -> str:
    """The authenticated tenant id, or a 403."""
    tenant_id = auth_data.get("tenant_id")
    if not tenant_id:
        raise HTTPException(status_code=403, detail="No tenant context for this API source.")
    return str(tenant_id)


def _connector_out(row: Mapping[str, Any]) -> ConnectorOut:
    """Project a connector row (credentials are never in it, only whether they exist)."""
    return ConnectorOut(
        id=str(row["id"]),
        kind=str(row["kind"]),
        name=str(row["name"]),
        base_url=row.get("base_url"),
        scope=dict(row.get("scope") or {}),
        refresh_interval_seconds=row.get("refresh_interval_seconds"),
        conflict_policy=str(row.get("conflict_policy")),
        status=str(row.get("status")),
        has_credentials=bool(row.get("has_credentials")),
        syncable=str(row["kind"]) in syncable_kinds(),
        last_run_at=_iso(row.get("last_run_at")),
        created_by=_text(row.get("created_by")),
        created_at=_iso(row.get("created_at")),
        updated_at=_iso(row.get("updated_at")),
    )


def _item_out(row: Mapping[str, Any]) -> ConnectorItemOut:
    """Project an inventory row."""
    return ConnectorItemOut(
        id=str(row["id"]),
        remote_id=str(row["remote_id"]),
        remote_name=row.get("remote_name"),
        environment=row.get("environment"),
        hosts=list(row.get("hosts") or []),
        base_path=row.get("base_path"),
        remote_revision=row.get("remote_revision"),
        remote_updated_at=_iso(row.get("remote_updated_at")),
        imported_revision=row.get("imported_revision"),
        status=str(row.get("status")),
        project_id=_text(row.get("project_id")),
        first_seen_at=_iso(row.get("first_seen_at")),
        last_seen_at=_iso(row.get("last_seen_at")),
        deployment=dict(row.get("deployment") or {}),
        ignored_reason=row.get("ignored_reason"),
        ignored_at=_iso(row.get("ignored_at")),
        linked_at=_iso(row.get("linked_at")),
        mcp_endpoint_id=_text(row.get("mcp_endpoint_id")),
        discovered_reason=row.get("discovered_reason"),
    )


def _run_out(row: Mapping[str, Any]) -> ConnectorRunOut:
    """Project a connector run row of the refresh ledger."""
    summary = row.get("run_summary") if isinstance(row.get("run_summary"), dict) else {}
    return ConnectorRunOut(
        id=str(row["id"]),
        connector_id=str(row["connector_id"]),
        refresh_source=str(row.get("refresh_source") or "connector"),
        trigger=summary.get("trigger"),
        status=str(row.get("status")),
        error_class=row.get("error_class"),
        http_status=row.get("http_status"),
        error_message=row.get("error_message"),
        pull_count=int(row.get("pull_count") or 0),
        summary=summary,
        created_by=_text(row.get("created_by")),
        started_at=_iso(row.get("started_at") or row.get("created_at")),
        finished_at=_iso(row.get("finished_at")),
    )


def _require_connector(tenant_id: str, connector_id: UUID) -> Dict[str, Any]:
    """The tenant's live connector, or a 404."""
    row = store.get_connector(db, tenant_id, str(connector_id))
    if row is None:
        raise _refusal(ConnectorError(CODE_NOT_FOUND, "Connector not found."))
    return row


def _audit(tenant_id: str, action: str, actor_id: Optional[str], detail: Dict[str, Any]) -> None:
    """Write one metadata-only workflow-audit row."""
    db.insert_workflow_audit(tenant_id, None, None, action, "success", actor_id, detail)


@_both_paths("get", "", response_model=ConnectorListResponse, response_model_by_alias=True)
def list_connectors(
    tenant_slug: str,
    limit: int = limit_query(MAX_REVISION_PAGE_LIMIT, maximum=MAX_REVISION_PAGE_LIMIT),
    cursor: Optional[str] = cursor_query(),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> ConnectorListResponse:
    """List the tenant's catalog connectors (``imports:view``).

    Also returns every connector kind and the kinds this deployment can sync. By name, at most
    1,000 a page: pass the previous page's ``nextCursor`` as ``cursor`` until ``hasMore`` is false;
    a malformed cursor is a 400.
    """
    _ = tenant_slug
    tenant_id = _tenant_id(auth_data)
    enforce_permission(db, auth_data, Resource.IMPORTS, Action.VIEW, target="connectors")
    after = store.CONNECTORS_ORDER.parse(cursor)
    rows = store.list_connectors(db, tenant_id, limit=limit + 1, cursor=after)
    page = store.CONNECTORS_ORDER.page(rows, limit)
    return ConnectorListResponse(
        connectors=[_connector_out(r) for r in page.items],
        kinds=list(KINDS),
        syncable_kinds=syncable_kinds(),
        has_more=page.has_more,
        next_cursor=page.next_cursor,
    )


@_both_paths("post", "/dry-run", response_model=ConnectorDryRunOut, response_model_by_alias=True)
async def dry_run_connector_route(
    tenant_slug: str,
    body: ConnectorDryRunRequest,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> ConnectorDryRunOut:
    """Ask the provider once what a connector would sync, storing nothing (``imports:create``).

    The add-connector flow calls this before saving: the kind, base URL, scope and credentials are
    checked exactly as on create, then the source lists its inventory and the answer is the item
    count, a sample of up to 20 items and the source's findings. The credentials are used for this
    call only — never stored, logged or returned. A provider refusal is a 422
    ``connector-check-failed`` whose ``reason`` is the error class (``auth``, ``not-found``, …) and whose
    message is the provider's; a kind with no source on this deployment is a 409.
    """
    _ = tenant_slug
    tenant_id = _tenant_id(auth_data)
    await run_in_threadpool(enforce_permission, db, auth_data, Resource.IMPORTS, Action.CREATE, target="connectors")
    try:
        scope = validate_scope(body.scope)
        base_url = connector_base_url_from_settings(body.base_url) if body.base_url else None
        validate_connector_scope(body.kind, scope, base_url)
        credentials = validate_credentials(body.credentials) if body.credentials else None
        if credentials and not connector_accepts_credentials(body.kind):
            raise ConnectorError(
                CODE_CREDENTIALS_REFUSED, f"Connectors of kind {body.kind!r} take no stored credential."
            )
        result = await asyncio.to_thread(
            dry_run_connector,
            {"id": "dry-run", "tenant_id": tenant_id, "kind": body.kind, "name": "dry run", "base_url": base_url,
             "scope": scope},
            credentials,
        )
    except ConnectorError as exc:
        raise _refusal(exc) from exc
    return ConnectorDryRunOut(**{
        "item_count": result["itemCount"],
        "items": [
            {"remote_id": i["remoteId"], "name": i.get("name"), "environment": i.get("environment"),
             "revision": i.get("revision")}
            for i in result["items"]
        ],
        "truncated": result["truncated"],
        "findings": result["findings"],
    })


@router.get("/{tenant_slug}/refresh-runs", response_model=RefreshRunPage, response_model_by_alias=True)
def list_refresh_runs(
    tenant_slug: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
    connector: Optional[UUID] = Query(None, description="Only this connector's runs."),
    source: Optional[str] = Query(None, description="git | connector (both when omitted)."),
    limit: int = limit_query(),
    cursor: Optional[str] = cursor_query(),
    include_total: bool = include_total_query(),
    offset: int = offset_query(),
) -> RefreshRunPage:
    """The refresh ledger: Git refresh jobs and connector runs, interleaved newest first (``imports:view``).

    Each run says its ``source`` — ``git`` (with the repository, branch and path) or ``connector`` (with
    the connector's name and kind) — so one list can badge both. ``connector`` narrows it to one
    connector (a 404 for an unknown one).

    Pages by ``cursor``: pass the previous page's ``nextCursor`` until ``hasMore`` is false. The
    ``total`` is counted, up to 10,000, only when ``include_total`` is set (#7196).
    """
    _ = tenant_slug
    tenant_id = _tenant_id(auth_data)
    enforce_permission(db, auth_data, Resource.IMPORTS, Action.VIEW, target="refresh-runs")
    source_f = (source or "").strip() or None
    if source_f is not None and source_f not in ("git", "connector"):
        raise HTTPException(status_code=400, detail="Invalid source: expected git or connector")
    connector_id = str(connector) if connector else None
    if connector is not None:
        _require_connector(tenant_id, connector)
    after = parse_time_id_cursor(cursor)
    # One row past the page answers "is there more?" without counting (#7196).
    page = page_of(
        store.list_refresh_runs(
            db,
            tenant_id,
            connector_id=connector_id,
            source=source_f,
            limit=limit + 1,
            offset=offset,
            cursor=after,
        ),
        limit,
        time_id_key(),
    )
    total = (
        store.count_refresh_runs(db, tenant_id, connector_id=connector_id, source=source_f)
        if include_total
        else None
    )
    return RefreshRunPage(
        runs=[_ledger_out(r) for r in page.items],
        total=total,
        limit=limit,
        offset=0 if after else offset,
        has_more=page.has_more,
        next_cursor=page.next_cursor,
    )


def _ledger_out(row: Mapping[str, Any]) -> RefreshRunOut:
    """Project one ledger row (Git job or connector run)."""
    summary = row.get("run_summary") if isinstance(row.get("run_summary"), dict) else {}
    return RefreshRunOut(
        id=str(row["id"]),
        source=str(row.get("refresh_source") or "git"),
        status=str(row.get("status")),
        reason=row.get("refresh_reason"),
        trigger=summary.get("trigger"),
        connector_id=_text(row.get("connector_id")),
        connector_name=row.get("connector_name"),
        connector_kind=row.get("connector_kind"),
        repository_id=_text(row.get("repository_id")),
        repository_name=row.get("repository_full_name"),
        branch=row.get("branch"),
        path=row.get("path"),
        error_class=row.get("error_class"),
        http_status=row.get("http_status"),
        error_message=row.get("error_message"),
        pull_count=int(row.get("pull_count") or 0),
        summary=summary,
        created_at=_iso(row.get("created_at")),
        started_at=_iso(row.get("started_at") or row.get("created_at")),
        finished_at=_iso(row.get("finished_at")),
    )


@_both_paths("post", "", response_model=ConnectorOut, response_model_by_alias=True, status_code=201)
async def create_connector(
    tenant_slug: str,
    body: ConnectorCreate,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> ConnectorOut:
    """Register a catalog connector (``imports:create``).

    The base URL, when given, must pass the SSRF rule: a private-range URL is a 422 with
    ``detail.reason = "private-address"`` unless the operator allowlisted the range. Credentials
    are not accepted here; store them with ``PUT …/credentials``.
    """
    _ = tenant_slug
    tenant_id = _tenant_id(auth_data)
    actor_id = await run_in_threadpool(
        enforce_permission, db, auth_data, Resource.IMPORTS, Action.CREATE, target="connectors"
    )
    try:
        name = validate_name(body.name)
        scope = validate_scope(body.scope)
        base_url = connector_base_url_from_settings(body.base_url) if body.base_url else None
        validate_connector_scope(body.kind, scope, base_url)
        await asyncio.to_thread(check_connector_connection, {"kind": body.kind, "scope": scope, "base_url": base_url})
        row = await run_in_threadpool(
            store.create_connector,
            db,
            tenant_id,
            kind=body.kind,
            name=name,
            base_url=base_url,
            scope=scope,
            refresh_interval_seconds=body.refresh_interval_seconds,
            conflict_policy=body.conflict_policy,
            status=body.status,
            created_by=actor_id,
        )
    except ConnectorError as exc:
        raise _refusal(exc) from exc
    await run_in_threadpool(
        _audit, tenant_id, AUDIT_CREATE, actor_id, {"connectorId": str(row["id"]), "kind": body.kind, "name": name}
    )
    return _connector_out(row)


@_both_paths("get", "/{connector_id}", response_model=ConnectorOut, response_model_by_alias=True)
def get_connector(
    tenant_slug: str,
    connector_id: UUID,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> ConnectorOut:
    """Read one connector (``imports:view``). ``hasCredentials`` says whether one is stored."""
    _ = tenant_slug
    tenant_id = _tenant_id(auth_data)
    enforce_permission(db, auth_data, Resource.IMPORTS, Action.VIEW, target=f"connector:{connector_id}")
    return _connector_out(_require_connector(tenant_id, connector_id))


@_both_paths("patch", "/{connector_id}", response_model=ConnectorOut, response_model_by_alias=True)
async def update_connector(
    tenant_slug: str,
    connector_id: UUID,
    body: ConnectorUpdate,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> ConnectorOut:
    """Update a connector (``imports:edit``). The kind cannot change.

    ``status`` takes ``active`` or ``paused``; ``failing`` is set by runs only. Setting
    ``baseUrl`` re-runs the SSRF check.
    """
    _ = tenant_slug
    tenant_id = _tenant_id(auth_data)
    actor_id = await run_in_threadpool(
        enforce_permission, db, auth_data, Resource.IMPORTS, Action.EDIT, target=f"connector:{connector_id}"
    )
    existing = await run_in_threadpool(_require_connector, tenant_id, connector_id)
    sent = body.model_dump(exclude_unset=True)
    changes: Dict[str, Any] = {}
    try:
        if "name" in sent:
            if body.name is None:
                raise ConnectorError(CODE_INVALID, "Connector name cannot be cleared.")
            changes["name"] = validate_name(body.name)
        if "base_url" in sent:
            changes["base_url"] = connector_base_url_from_settings(body.base_url) if body.base_url else None
        if "scope" in sent:
            changes["scope"] = validate_scope(body.scope)
        if "scope" in changes or "base_url" in changes:
            merged = {
                "kind": str(existing["kind"]),
                "scope": changes.get("scope", existing.get("scope") or {}),
                "base_url": changes.get("base_url", existing.get("base_url")),
            }
            validate_connector_scope(merged["kind"], merged["scope"], merged["base_url"])
            await asyncio.to_thread(check_connector_connection, merged)
        if "refresh_interval_seconds" in sent:
            changes["refresh_interval_seconds"] = body.refresh_interval_seconds
        for field_name in ("conflict_policy", "status"):
            if field_name in sent:
                if sent[field_name] is None:
                    raise ConnectorError(CODE_INVALID, f"{field_name} cannot be cleared.")
                changes[field_name] = sent[field_name]
        row = await run_in_threadpool(store.update_connector, db, tenant_id, str(connector_id), changes)
    except ConnectorError as exc:
        raise _refusal(exc) from exc
    if row is None:
        raise _refusal(ConnectorError(CODE_NOT_FOUND, "Connector not found."))
    if changes:
        await run_in_threadpool(
            _audit,
            tenant_id,
            AUDIT_UPDATE,
            actor_id,
            {"connectorId": str(connector_id), "fields": sorted(changes)},
        )
    return _connector_out(row)


@_both_paths("delete", "/{connector_id}", status_code=204)
def delete_connector(
    tenant_slug: str,
    connector_id: UUID,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Response:
    """Delete a connector (``imports:delete``).

    The connector stops syncing and its credential is destroyed. Its inventory, its runs and the
    catalog items it imported are kept.
    """
    _ = tenant_slug
    tenant_id = _tenant_id(auth_data)
    actor_id = enforce_permission(db, auth_data, Resource.IMPORTS, Action.DELETE, target=f"connector:{connector_id}")
    row = store.soft_delete_connector(db, tenant_id, str(connector_id))
    if row is None:
        raise _refusal(ConnectorError(CODE_NOT_FOUND, "Connector not found."))
    _audit(tenant_id, AUDIT_DELETE, actor_id, {"connectorId": str(connector_id), "name": row.get("name")})
    return Response(status_code=204)


@_both_paths("post", "/{connector_id}/sync", response_model=ConnectorRunOut, response_model_by_alias=True)
async def sync_connector(
    tenant_slug: str,
    connector_id: UUID,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> ConnectorRunOut:
    """Sync a connector now (``imports:edit``) and return the finished run.

    A manual sync runs even when the connector is paused and is not limited by the tenant quota
    (like Git "Refresh now"), but its pulls still count against it. A provider failure is not an
    HTTP error: the run comes back ``failed`` with ``errorClass`` and ``httpStatus``. A kind with
    no source on this deployment, or a sync already running, is a 409.
    """
    _ = tenant_slug
    tenant_id = _tenant_id(auth_data)
    actor_id = await run_in_threadpool(
        enforce_permission, db, auth_data, Resource.IMPORTS, Action.EDIT, target=f"connector:{connector_id}"
    )
    connector = await run_in_threadpool(_require_connector, tenant_id, connector_id)
    try:
        result = await asyncio.to_thread(
            run_connector_sync, db, connector, trigger=TRIGGER_MANUAL, actor_id=actor_id
        )
    except ConnectorError as exc:
        raise _refusal(exc) from exc
    rows = await run_in_threadpool(store.list_runs, db, tenant_id, str(connector_id), limit=1, offset=0)
    run = next((r for r in rows if str(r["id"]) == result.run_id), None)
    if run is None:
        raise HTTPException(status_code=500, detail="The run finished but could not be read back.")
    return _run_out(run)


@_both_paths("get", "/{connector_id}/items", response_model=ConnectorItemPage, response_model_by_alias=True)
def list_connector_items(
    tenant_slug: str,
    connector_id: UUID,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
    status: Optional[str] = Query(None, description="discovered | imported | ignored | missing"),
    limit: int = limit_query(),
    cursor: Optional[str] = cursor_query(),
    include_total: bool = include_total_query(),
    offset: int = offset_query(),
) -> ConnectorItemPage:
    """List the remote APIs a connector has seen (``imports:view``).

    ``catalogItemId`` links an imported API to its catalog item. An API that left the inventory
    is ``missing``; it is never deleted.

    Pages by ``cursor``: pass the previous page's ``nextCursor`` until ``hasMore`` is false. The
    ``total`` is counted, up to 10,000, only when ``include_total`` is set (#7196).
    """
    _ = tenant_slug
    tenant_id = _tenant_id(auth_data)
    enforce_permission(db, auth_data, Resource.IMPORTS, Action.VIEW, target=f"connector:{connector_id}")
    _require_connector(tenant_id, connector_id)
    status_f = (status or "").strip() or None
    if status_f is not None and status_f not in ITEM_STATUSES:
        raise HTTPException(status_code=400, detail=f"Invalid status: expected one of {list(ITEM_STATUSES)}")
    after = parse_key_cursor(cursor, 2)
    if after is not None and not all(isinstance(value, str) for value in after):
        raise HTTPException(status_code=400, detail="Invalid cursor: not an inventory cursor")
    # One row past the page answers "is there more?" without counting (#7196).
    page = page_of(
        store.list_items(
            db, str(connector_id), status=status_f, limit=limit + 1, offset=offset, cursor=after
        ),
        limit,
        lambda row: encode_key_cursor([row["sort_key"], row["remote_id"]]),
    )
    total = store.count_items(db, str(connector_id), status=status_f) if include_total else None
    return ConnectorItemPage(
        items=[_item_out(r) for r in page.items],
        total=total,
        limit=limit,
        offset=0 if after else offset,
        has_more=page.has_more,
        next_cursor=page.next_cursor,
    )


@_both_paths("get", "/{connector_id}/runs", response_model=ConnectorRunPage, response_model_by_alias=True)
def list_connector_runs(
    tenant_slug: str,
    connector_id: UUID,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
    limit: int = limit_query(),
    cursor: Optional[str] = cursor_query(),
    include_total: bool = include_total_query(),
    offset: int = offset_query(),
) -> ConnectorRunPage:
    """List a connector's sync runs, newest first (``imports:view``).

    Runs are rows of the same refresh ledger Git refresh jobs use (``refreshSource:
    "connector"``), and their pulls count against the same tenant quota.

    Pages by ``cursor``: pass the previous page's ``nextCursor`` until ``hasMore`` is false. The
    ``total`` is counted, up to 10,000, only when ``include_total`` is set (#7196).
    """
    _ = tenant_slug
    tenant_id = _tenant_id(auth_data)
    enforce_permission(db, auth_data, Resource.IMPORTS, Action.VIEW, target=f"connector:{connector_id}")
    _require_connector(tenant_id, connector_id)
    after = parse_time_id_cursor(cursor)
    # One row past the page answers "is there more?" without counting (#7196).
    page = page_of(
        store.list_runs(
            db, tenant_id, str(connector_id), limit=limit + 1, offset=offset, cursor=after
        ),
        limit,
        time_id_key(),
    )
    total = store.count_runs(db, tenant_id, str(connector_id)) if include_total else None
    return ConnectorRunPage(
        runs=[_run_out(r) for r in page.items],
        total=total,
        limit=limit,
        offset=0 if after else offset,
        has_more=page.has_more,
        next_cursor=page.next_cursor,
    )


@_both_paths(
    "put",
    "/{connector_id}/credentials",
    response_model=ConnectorCredentialsOut,
    response_model_by_alias=True,
)
def put_connector_credentials(
    tenant_slug: str,
    connector_id: UUID,
    body: ConnectorCredentialsPut,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> ConnectorCredentialsOut:
    """Store or replace a connector's credential (``imports:edit``).

    The fields are sealed on arrival and the previous credential, if any, is replaced as a whole;
    there is no partial edit. The response names the stored fields and never their values. A 503
    means this deployment has no credential encryption key (``APIOME_MCP_CREDENTIAL_ENCRYPTION_KEYS``).
    """
    from .mcp_credential_crypto import CredentialEncryptionError, seal_credential_payload

    _ = tenant_slug
    tenant_id = _tenant_id(auth_data)
    actor_id = enforce_permission(db, auth_data, Resource.IMPORTS, Action.EDIT, target=f"connector:{connector_id}")
    connector = _require_connector(tenant_id, connector_id)
    if not connector_accepts_credentials(str(connector["kind"])):
        raise _refusal(
            ConnectorError(
                CODE_CREDENTIALS_REFUSED,
                f"{connector['kind']} connectors store no credential: Apiome assumes the role named in "
                "the scope instead, so long-lived keys are never accepted.",
            )
        )
    try:
        plain = validate_credentials(body.credentials)
    except ConnectorError as exc:
        raise _refusal(exc) from exc
    try:
        sealed, key_version = seal_credential_payload(plain)
    except CredentialEncryptionError as exc:
        raise _refusal(
            ConnectorError(
                CODE_ENCRYPTION_UNCONFIGURED,
                "Credential encryption is not configured on this deployment; set "
                "APIOME_MCP_CREDENTIAL_ENCRYPTION_KEYS.",
            )
        ) from exc
    finally:
        # Drop the plaintext reference as soon as it is sealed.
        fields = sorted(plain)
        plain = {}
    row = store.put_credentials(
        db, str(connector_id), encrypted_payload=sealed, key_version=key_version, created_by=actor_id
    )
    _audit(
        tenant_id,
        AUDIT_CREDENTIALS,
        actor_id,
        {"connectorId": str(connector_id), "fields": fields, "keyVersion": key_version},
    )
    return ConnectorCredentialsOut(
        connector_id=str(connector_id),
        has_credentials=True,
        fields=fields,
        replaced_at=_iso(row.get("replaced_at")),
    )


# ---------------------------------------------------------------------------------------
# Item actions (CDG-1.6: the shadow-API report's "Link to item" / "Ignore" / "Import")
# ---------------------------------------------------------------------------------------


def _require_item(tenant_id: str, connector_id: UUID, item_id: UUID) -> Dict[str, Any]:
    """The connector's inventory row, or a 404."""
    row = shadow_api_store.get_item(db, tenant_id, str(connector_id), str(item_id))
    if row is None:
        raise _refusal(ConnectorError(CODE_NOT_FOUND, "Connector item not found."))
    return row


def _reload_item(tenant_id: str, connector_id: UUID, item_id: UUID) -> ConnectorItemOut:
    return _item_out(_require_item(tenant_id, connector_id, item_id))


@_both_paths(
    "post",
    "/{connector_id}/items/{item_id}/link", response_model=ConnectorItemOut, response_model_by_alias=True
)
def link_connector_item(
    tenant_slug: str,
    connector_id: UUID,
    item_id: UUID,
    body: ConnectorItemLink,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> ConnectorItemOut:
    """Link an inventory row to a catalog item or Project (``imports:edit``).

    The row becomes ``imported``, and the gateway's current revision becomes its freshness anchor,
    so drift is measured from now. The target must be a live catalog item or Project of the tenant
    (404 otherwise). Linking is always a person's decision: the shadow-API report only suggests.
    """
    _ = tenant_slug
    tenant_id = _tenant_id(auth_data)
    actor_id = enforce_permission(db, auth_data, Resource.IMPORTS, Action.EDIT, target=f"connector:{connector_id}")
    _require_connector(tenant_id, connector_id)
    item = _require_item(tenant_id, connector_id, item_id)
    target = db.get_project_core(str(body.catalog_item_id), tenant_id)
    if not target or target.get("deleted_at"):
        raise _refusal(ConnectorError(CODE_NOT_FOUND, "Catalog item or Project not found."))
    shadow_api_store.link_item(db, str(item_id), project_id=str(body.catalog_item_id), actor_id=actor_id)
    _audit(
        tenant_id,
        AUDIT_ITEM_LINKED,
        actor_id,
        {
            "connectorId": str(connector_id),
            "itemId": str(item_id),
            "remoteId": item.get("remote_id"),
            "catalogItemId": str(body.catalog_item_id),
            "previousCatalogItemId": _text(item.get("project_id")),
        },
    )
    return _reload_item(tenant_id, connector_id, item_id)


@_both_paths(
    "post",
    "/{connector_id}/items/{item_id}/ignore", response_model=ConnectorItemOut, response_model_by_alias=True
)
def ignore_connector_item(
    tenant_slug: str,
    connector_id: UUID,
    item_id: UUID,
    body: ConnectorItemIgnore,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> ConnectorItemOut:
    """Ignore an inventory row, with a reason (``imports:edit``).

    An ignored row is never fetched by a sync and leaves the report's Shadow and Possible-matches
    sections. Its reason is kept, with the hosts and base path it had: when the gateway serves it
    somewhere else, the report shows it again with the reason beside it.
    """
    _ = tenant_slug
    tenant_id = _tenant_id(auth_data)
    actor_id = enforce_permission(db, auth_data, Resource.IMPORTS, Action.EDIT, target=f"connector:{connector_id}")
    _require_connector(tenant_id, connector_id)
    item = _require_item(tenant_id, connector_id, item_id)
    reason = body.reason.strip()
    if not reason:
        raise _refusal(ConnectorError(CODE_INVALID, "A reason is required to ignore an API."))
    shadow_api_store.ignore_item(db, str(item_id), reason=reason, actor_id=actor_id)
    _audit(
        tenant_id,
        AUDIT_ITEM_IGNORED,
        actor_id,
        {"connectorId": str(connector_id), "itemId": str(item_id), "remoteId": item.get("remote_id"), "reason": reason},
    )
    return _reload_item(tenant_id, connector_id, item_id)


@_both_paths(
    "post",
    "/{connector_id}/items/{item_id}/unignore", response_model=ConnectorItemOut, response_model_by_alias=True
)
def unignore_connector_item(
    tenant_slug: str,
    connector_id: UUID,
    item_id: UUID,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> ConnectorItemOut:
    """Stop ignoring an inventory row (``imports:edit``); its reason is cleared."""
    _ = tenant_slug
    tenant_id = _tenant_id(auth_data)
    actor_id = enforce_permission(db, auth_data, Resource.IMPORTS, Action.EDIT, target=f"connector:{connector_id}")
    _require_connector(tenant_id, connector_id)
    item = _require_item(tenant_id, connector_id, item_id)
    shadow_api_store.unignore_item(db, str(item_id))
    _audit(
        tenant_id,
        AUDIT_ITEM_UNIGNORED,
        actor_id,
        {"connectorId": str(connector_id), "itemId": str(item_id), "remoteId": item.get("remote_id")},
    )
    return _reload_item(tenant_id, connector_id, item_id)


@_both_paths(
    "post",
    "/{connector_id}/items/{item_id}/import", response_model=ConnectorRunOut, response_model_by_alias=True
)
async def import_connector_item(
    tenant_slug: str,
    connector_id: UUID,
    item_id: UUID,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> ConnectorRunOut:
    """Import one inventory row now (``imports:edit``) and return the finished run.

    The connector syncs with only this API selected: its inventory is listed as usual, and this
    API is fetched and imported even when it is ignored, not newer than its last import, or a
    revision the connector would not import by default. A kind with no source on this deployment,
    or a sync already running, is a 409.
    """
    _ = tenant_slug
    tenant_id = _tenant_id(auth_data)
    actor_id = await run_in_threadpool(
        enforce_permission, db, auth_data, Resource.IMPORTS, Action.EDIT, target=f"connector:{connector_id}"
    )
    connector = await run_in_threadpool(_require_connector, tenant_id, connector_id)
    item = await run_in_threadpool(_require_item, tenant_id, connector_id, item_id)
    try:
        result = await asyncio.to_thread(
            run_connector_sync,
            db,
            connector,
            trigger=TRIGGER_MANUAL,
            actor_id=actor_id,
            only_remote_ids=[str(item["remote_id"])],
        )
    except ConnectorError as exc:
        raise _refusal(exc) from exc
    rows = await run_in_threadpool(store.list_runs, db, tenant_id, str(connector_id), limit=1, offset=0)
    run = next((r for r in rows if str(r["id"]) == result.run_id), None)
    if run is None:
        raise HTTPException(status_code=500, detail="The run finished but could not be read back.")
    return _run_out(run)
