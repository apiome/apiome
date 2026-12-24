"""Quality history read API and import capture — QOT-1.1 (#7923).

Every time a version is scored, apiome-rest appends a snapshot to ``apiome.quality_snapshot``
(:mod:`app.quality_snapshots`). These routes read that history, the same for everyone in the
workspace:

* ``GET /v1/tenants/{tenant_slug}/projects/{project_ref}/quality/history`` — one project's
  timeline, newest first;
* ``GET /v1/tenants/{tenant_slug}/quality/history`` — the workspace roll-up: every project's
  snapshots, newest first;
* ``GET /v1/tenants/{tenant_slug}/quality/as-of?at=…`` — each project's newest snapshot taken at
  or before an instant.

All three are keyset-paged (``limit`` ≤ 200, ``cursor`` / ``next_cursor`` / ``has_more``) and
bounded; the two timelines also take ``since`` / ``until``.

``POST /v1/tenants/{tenant_slug}/projects/{project_ref}/versions/{version_ref}/quality/snapshots``
scores a version on the server and records the snapshot. The apiome-ui import wizard and the
repository file import call it when an import finishes, so the score on record comes from the
same engine as every other score, never from the browser. A worker does the scoring (job kind
``lint.capture``, :mod:`app.lint_jobs`); the request only waits for it briefly.

**Authorization.** Reads need ``projects:view``; the capture needs ``imports:create``.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from .auth import validate_authentication
from .comment_store import resolve_project, resolve_version
from .comments import CommentValidationError
from .database import db
from .job_api import prefer_header, submit_responses
from .keyset_pagination import (
    DEFAULT_PAGE_LIMIT,
    MAX_PAGE_LIMIT,
    InvalidCursor,
    clamp_limit,
    decode_key_cursor,
    encode_key_cursor,
    page_of,
    parse_time_id_cursor,
    time_id_key,
)
from .lint_jobs import QualityCaptureAccepted, finish_quality_capture, submit_quality_capture
from .permissions import Action, Resource, enforce_permission
from .quality_snapshots import SOURCE_IMPORT, SOURCE_REPOSITORY, snapshot_out

__all__ = [
    "QualitySnapshotOut",
    "QualitySnapshotPage",
    "router",
]

router = APIRouter(prefix="/v1/tenants", tags=["quality-history"])


class QualitySnapshotOut(BaseModel):
    """One quality snapshot: a version's score at the moment it was scored."""

    id: str = Field(description="Snapshot id.")
    project_id: str = Field(description="The project.")
    version_id: str = Field(description="The scored revision (`versions.id`).")
    version_label: Optional[str] = Field(default=None, description="The revision's version label.")
    taken_at: str = Field(description="When the score was taken (ISO-8601).")
    source: str = Field(
        description="What scored it: import, edit, publish, scheduled, ci, repository or backfill."
    )
    actor_id: Optional[str] = Field(default=None, description="The user who caused it, when one did.")
    score: int = Field(description="Quality score, 0-100.")
    grade: str = Field(description="Grade A-F.")
    axis_scores: Dict[str, Any] = Field(default_factory=dict, description="Per-axis scores.")
    severity_counts: Dict[str, int] = Field(default_factory=dict, description="Findings by severity.")
    rule_counts: Dict[str, int] = Field(default_factory=dict, description="Findings by rule id.")
    report_fingerprint: Optional[str] = Field(default=None, description="The scored report's fingerprint.")
    style_guide_id: Optional[str] = Field(default=None, description="The style guide it was scored against.")
    style_guide_revision_id: Optional[str] = Field(
        default=None, description="The style-guide revision it was scored against."
    )
    policy_version_id: Optional[str] = Field(
        default=None, description="The policy pack in force for that guide when it was scored."
    )
    rules_versions_known: bool = Field(
        description="False when the style-guide and policy versions were not recorded (backfilled)."
    )
    coverage: Optional[Dict[str, Any]] = Field(
        default=None,
        description=(
            "How much was checked: `rules` (applicable, ran, skipped, errored) and `objects` "
            "(operations, schemas, parameters: total, examined, share). Null when not recorded."
        ),
    )
    incomplete: bool = Field(description="True when a rule errored: the score is not a complete one.")


class QualitySnapshotPage(BaseModel):
    """One page of snapshots."""

    items: List[QualitySnapshotOut]
    has_more: bool = Field(description="Whether another page exists.")
    next_cursor: Optional[str] = Field(default=None, description="Cursor of the next page.")


class QualitySnapshotCaptureIn(BaseModel):
    """What finished: an import, or an import from a repository file."""

    source: Literal["import", "repository"] = Field(
        default="import", description="`import` (default) or `repository`."
    )


def _tenant_id(auth_data: Dict[str, Any]) -> str:
    """The authenticated tenant, or a 403."""
    tenant_id = auth_data.get("tenant_id")
    if not tenant_id:
        raise HTTPException(status_code=403, detail="No tenant context for this credential.")
    return str(tenant_id)


def _instant(value: Optional[str], name: str) -> Optional[datetime]:
    """Parse an ISO-8601 query parameter; a bare date or naive time is read as UTC.

    Raises:
        HTTPException: 400 when it is not an ISO-8601 date or time.
    """
    if value is None or not str(value).strip():
        return None
    text = str(value).strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"`{name}` is not an ISO-8601 date or time.") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _project_id(tenant_id: str, project_ref: str) -> str:
    """Resolve a project slug or id within the tenant, or a 404."""
    try:
        return str(resolve_project(tenant_id, project_ref)["id"])
    except CommentValidationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _page(rows: List[Dict[str, Any]], limit: int) -> QualitySnapshotPage:
    """Cut a ``limit + 1`` timeline read into a page."""
    page = page_of(rows, limit, time_id_key("taken_at", "id"))
    return QualitySnapshotPage(
        items=[QualitySnapshotOut(**snapshot_out(row)) for row in page.items],
        has_more=page.has_more,
        next_cursor=page.next_cursor,
    )


_LIMIT = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT, description="Page size (at most 200).")
_CURSOR = Query(default=None, description="`next_cursor` of the previous page.")
_SINCE = Query(default=None, description="Only snapshots taken at or after this ISO-8601 instant.")
_UNTIL = Query(default=None, description="Only snapshots taken at or before this ISO-8601 instant.")


@router.get(
    "/{tenant_slug}/projects/{project_ref}/quality/history",
    response_model=QualitySnapshotPage,
    summary="A project's quality history",
    description=(
        "Every quality snapshot of the project's versions, newest first: one is recorded each "
        "time a version is scored (import, edit, publish, repository, and later scheduled and "
        "CI runs). Everyone in the workspace reads the same history. Scores are shown as "
        "recorded: a change to a style guide does not re-score versions already scored.\n\n"
        "Requires `projects:view`."
    ),
)
def get_project_quality_history(
    tenant_slug: str,
    project_ref: str,
    limit: int = _LIMIT,
    cursor: Optional[str] = _CURSOR,
    since: Optional[str] = _SINCE,
    until: Optional[str] = _UNTIL,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> QualitySnapshotPage:
    """Read one project's quality timeline.

    Args:
        tenant_slug: The tenant in the URL (the authenticated tenant scopes the read).
        project_ref: Project slug or id.
        limit: Page size.
        cursor: Continue after this cursor.
        since: Lower bound on ``taken_at``.
        until: Upper bound on ``taken_at``.
        auth_data: The authenticated principal.

    Returns:
        One page of snapshots.

    Raises:
        HTTPException: 400 bad cursor or instant, 403 no permission, 404 unknown project.
    """
    _ = tenant_slug
    enforce_permission(db, auth_data, Resource.PROJECTS, Action.VIEW)
    tenant_id = _tenant_id(auth_data)
    project_id = _project_id(tenant_id, project_ref)
    size = clamp_limit(limit)
    rows = db.list_project_quality_snapshots(
        tenant_id,
        project_id,
        limit=size + 1,
        cursor=parse_time_id_cursor(cursor),
        since=_instant(since, "since"),
        until=_instant(until, "until"),
    )
    return _page(rows, size)


@router.get(
    "/{tenant_slug}/quality/history",
    response_model=QualitySnapshotPage,
    summary="The workspace's quality history",
    description=(
        "The workspace roll-up: every project's quality snapshots, newest first. Use `since` "
        "and `until` to read a window.\n\nRequires `projects:view`."
    ),
)
def get_workspace_quality_history(
    tenant_slug: str,
    limit: int = _LIMIT,
    cursor: Optional[str] = _CURSOR,
    since: Optional[str] = _SINCE,
    until: Optional[str] = _UNTIL,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> QualitySnapshotPage:
    """Read the workspace's quality timeline.

    Args:
        tenant_slug: The tenant in the URL (the authenticated tenant scopes the read).
        limit: Page size.
        cursor: Continue after this cursor.
        since: Lower bound on ``taken_at``.
        until: Upper bound on ``taken_at``.
        auth_data: The authenticated principal.

    Returns:
        One page of snapshots.

    Raises:
        HTTPException: 400 bad cursor or instant, 403 no permission.
    """
    _ = tenant_slug
    enforce_permission(db, auth_data, Resource.PROJECTS, Action.VIEW)
    tenant_id = _tenant_id(auth_data)
    size = clamp_limit(limit)
    rows = db.list_tenant_quality_snapshots(
        tenant_id,
        limit=size + 1,
        cursor=parse_time_id_cursor(cursor),
        since=_instant(since, "since"),
        until=_instant(until, "until"),
    )
    return _page(rows, size)


@router.get(
    "/{tenant_slug}/quality/as-of",
    response_model=QualitySnapshotPage,
    summary="Each project's quality as of a date",
    description=(
        "Each project's newest quality snapshot taken at or before `at` (now when omitted), "
        "ordered by project id. A project with no snapshot by then is left out. `project` "
        "narrows it to one project.\n\nRequires `projects:view`."
    ),
)
def get_quality_as_of(
    tenant_slug: str,
    at: Optional[str] = Query(default=None, description="ISO-8601 instant; now when omitted."),
    project: Optional[str] = Query(default=None, description="Only this project (slug or id)."),
    limit: int = _LIMIT,
    cursor: Optional[str] = _CURSOR,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> QualitySnapshotPage:
    """Read each project's quality as of an instant.

    Args:
        tenant_slug: The tenant in the URL (the authenticated tenant scopes the read).
        at: The instant; now when omitted.
        project: Only this project, when given.
        limit: Page size.
        cursor: Continue after this cursor.
        auth_data: The authenticated principal.

    Returns:
        One page of snapshots, one per project.

    Raises:
        HTTPException: 400 bad cursor or instant, 403 no permission, 404 unknown project.
    """
    _ = tenant_slug
    enforce_permission(db, auth_data, Resource.PROJECTS, Action.VIEW)
    tenant_id = _tenant_id(auth_data)
    as_of = _instant(at, "at") or datetime.now(timezone.utc)
    project_id = _project_id(tenant_id, project) if project else None
    after: Optional[str] = None
    if cursor:
        try:
            after = str(decode_key_cursor(cursor, 1)[0])
        except InvalidCursor as exc:
            raise HTTPException(status_code=400, detail="Invalid cursor.") from exc
    size = clamp_limit(limit)
    rows = db.list_quality_as_of(
        tenant_id, as_of, limit=size + 1, after_project_id=after, project_id=project_id
    )
    page = page_of(rows, size, lambda row: encode_key_cursor([str(row["project_id"])]))
    return QualitySnapshotPage(
        items=[QualitySnapshotOut(**snapshot_out(row)) for row in page.items],
        has_more=page.has_more,
        next_cursor=page.next_cursor,
    )


@router.post(
    "/{tenant_slug}/projects/{project_ref}/versions/{version_ref}/quality/snapshots",
    response_model=QualitySnapshotOut,
    status_code=201,
    responses={202: submit_responses(QualitySnapshotOut, QualityCaptureAccepted)[202]},
    summary="Score a version after an import and record the snapshot",
    description=(
        "Scores the version on the server, stores the score on the version and records a "
        "quality snapshot with `source` `import` or `repository`. The import wizard and the "
        "repository file import call this when an import finishes. Calling it again for an "
        "unchanged version records nothing new and returns the newest snapshot.\n\n"
        "A worker scores the version. The request waits briefly (`Prefer: wait=N`) and answers "
        "`201` with the snapshot, or `202` with the job's `job_id` and `status_path` when the "
        "scoring takes longer; the snapshot is then recorded when the job finishes.\n\n"
        "Requires `imports:create`."
    ),
)
async def capture_quality_snapshot(
    tenant_slug: str,
    project_ref: str,
    version_ref: str,
    body: QualitySnapshotCaptureIn = Body(default_factory=QualitySnapshotCaptureIn),
    prefer: Optional[str] = prefer_header(),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Any:
    """Have a worker score a version and record its snapshot.

    Args:
        tenant_slug: The tenant slug (used to rebuild the version's document).
        project_ref: Project slug or id.
        version_ref: Revision id or version label.
        body: The source: ``import`` or ``repository``.
        prefer: ``Prefer: wait=N``: how long to wait for the score.
        auth_data: The authenticated principal.

    Returns:
        ``201`` with the version's newest snapshot, or ``202`` while it is still being scored.

    Raises:
        HTTPException: 403 no permission, 404 unknown project or version, 422 when the version
            could not be scored, 409 when the job was cancelled, 500 when it failed.
    """
    actor_id = await asyncio.to_thread(
        enforce_permission, db, auth_data, Resource.IMPORTS, Action.CREATE
    )
    tenant_id = _tenant_id(auth_data)
    try:
        project = await asyncio.to_thread(resolve_project, tenant_id, project_ref)
        version = await asyncio.to_thread(resolve_version, tenant_id, str(project["id"]), version_ref)
    except CommentValidationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    source = SOURCE_REPOSITORY if body.source == SOURCE_REPOSITORY else SOURCE_IMPORT
    version_record_id = str(version["id"])
    job = await asyncio.to_thread(
        lambda: submit_quality_capture(
            tenant_slug=tenant_slug,
            tenant_id=tenant_id,
            version_record_id=version_record_id,
            source=source,
            actor_id=str(actor_id) if actor_id else None,
        )
    )

    async def recorded() -> Optional[QualitySnapshotOut]:
        newest = await asyncio.to_thread(
            db.get_latest_version_quality_snapshot, tenant_id, version_record_id
        )
        return QualitySnapshotOut(**snapshot_out(newest)) if newest else None

    return await finish_quality_capture(
        job, prefer=prefer, version_record_id=version_record_id, recorded=recorded
    )
