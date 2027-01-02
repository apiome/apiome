"""
Projects API Routes

Provides CRUD endpoints for managing projects.
All endpoints are tenant-scoped and require authentication via JWT token or API key.
"""

import uuid

from fastapi import APIRouter, HTTPException, Query, Depends, Response
from typing import Optional, List, Dict, Any

from .database import ProjectDeleteBlocked, ProjectUpdateConflict, db
from .authoring_list_orders import PROJECT_CONVERSIONS_ORDER
from .project_list_paging import PROJECT_CURSOR_SIZE, project_row_cursor
from .keyset_pagination import (
    MAX_PAGE_LIMIT,
    cursor_query,
    limit_query,
    page_of,
    parse_key_cursor,
    set_page_headers,
)
from .api_identity_service import build_related_artifact_refs
from .conversion_evidence import evidence_response, parse_evidence_scope, provenance_entry
from .models import (
    ConversionEvidenceResponse,
    ProjectConversionHistoryResponse,
    ProjectSchema,
    ProjectCreateRequest,
    ProjectUpdateRequest,
    PinnedProject,
    PinnedProjectsResponse,
    ProjectPinRecord,
    ProjectTimeSpent,
    ProjectTimeSpentResponse,
    ProjectViewRecord,
    RecentlyViewedProject,
    RecentlyViewedProjectsResponse,
    OpenApiTagObject,
    ProjectOpenApiTagsOut,
    ProjectOpenApiTagsUpdateRequest,
)
from .openapi_project_tags import (
    TAG_TAXONOMY_METADATA_KEY,
    normalize_tag,
    read_stored_tags,
    stored_taxonomy,
    validate_tags,
)
from .auth import validate_authentication, get_authenticated_user_id
from .workspace_activity import record as record_activity
from .permissions import enforce_permission, Resource, Action
from .plan_limits import PlanLimitReached
from .reserved_names import PROJECT_SLUG, taken_message

router = APIRouter(prefix="/v1/projects", tags=["projects"])

# Ids must stay aligned with apiome-cli `project_update.py` PROJECT_DOMAIN_CHOICES (#3205).
PROJECT_DOMAIN_CATEGORY_IDS: List[str] = [
    "iot",
    "social",
    "gaming",
    "travel",
    "media",
    "ecommerce",
    "healthcare",
    "finance",
    "saas",
    "education",
    "realestate",
    "logistics",
]


@router.get("/domains")
def list_project_domain_categories_global() -> Dict[str, List[str]]:
    """
    Allowlist of ``domainCategory`` ids for project metadata.

    Public read (CLI prefetch uses no credentials). Register before ``/{tenant_slug}`` so
    ``/v1/projects/domains`` is not captured as a tenant slug.
    """
    return {"domains": list(PROJECT_DOMAIN_CATEGORY_IDS)}


@router.get("/{tenant_slug}/domains")
def list_project_domain_categories_for_tenant(tenant_slug: str) -> Dict[str, List[str]]:
    """
    Same allowlist under the tenant-scoped URL shape expected by the CLI.

    Must be registered before ``/{tenant_slug}/{project_id}`` so the final segment
    ``domains`` is not interpreted as a project UUID.
    """
    _ = tenant_slug  # reserved for future tenant-specific overrides
    return {"domains": list(PROJECT_DOMAIN_CATEGORY_IDS)}


@router.get("/{tenant_slug}")
def list_projects(
    tenant_slug: str,
    response: Response,
    include_deleted: bool = Query(
        False,
        description="When true, include soft-deleted projects (active projects listed first).",
    ),
    team: Optional[str] = Query(
        None,
        max_length=128,
        description="Only projects whose owner (confirmed, else suggested) is this team slug (CDG-2.4).",
    ),
    limit: int = limit_query(MAX_PAGE_LIMIT),
    cursor: Optional[str] = cursor_query(),
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> List[ProjectSchema]:
    """
    List a tenant's projects, newest first, one page at a time.

    The body is a JSON array. At most ``limit`` projects (200 at most) are returned; the
    ``X-Has-More`` response header says whether more exist and ``X-Next-Cursor`` carries the
    ``cursor`` of the next page (#7196).

    Supports authentication via:
    - JWT token in Authorization header (Bearer token)
    - API key in X-API-Key header

    Args:
        tenant_slug: The tenant slug
        response: The outgoing response (paging headers are set on it).
        include_deleted: Include rows with deleted_at set (for trash / restore flows).
        team: Only projects owned by this team.
        limit: Page size.
        cursor: Where the page starts (the previous page's ``X-Next-Cursor``).
        auth_data: Authentication data (injected by dependency)

    Returns:
        One page of the tenant's projects.

    Raises:
        HTTPException: 400 for a malformed cursor.
    """
    record_activity(auth_data, "library")
    projects = db.get_projects_for_tenant(
        auth_data['tenant_id'],
        include_deleted=include_deleted,
        team=team,
        limit=limit + 1,
        cursor=parse_key_cursor(cursor, PROJECT_CURSOR_SIZE),
    )
    page = page_of(projects, limit, project_row_cursor)
    set_page_headers(response, page)
    return [ProjectSchema(**p) for p in page.items]


# --- Recently viewed projects (#510) ----------------------------------------------------
#
# Per-user and per-tenant: the tenant comes from the token and the user from
# ``get_authenticated_user_id``, so a caller only ever reads or writes their own history. The
# two ``/recently-viewed`` routes are registered before ``/{tenant_slug}/{project_id}`` so the
# final segment is not taken for a project id.

RECENTLY_VIEWED_DEFAULT_LIMIT = 10
RECENTLY_VIEWED_MAX_LIMIT = 50


def _require_view_user_id(auth_data: Dict[str, Any]) -> str:
    """Resolve the caller for their views, pins or time (#510, #513, #544), or fail with 403.

    Args:
        auth_data: Authentication data from :func:`validate_authentication`.

    Returns:
        The caller's user id.

    Raises:
        HTTPException: 403 when the credentials cannot be attributed to a user.
    """
    user_id = get_authenticated_user_id(auth_data)
    if not user_id:
        raise HTTPException(
            status_code=403,
            detail="Personal project history requires an attributable user",
        )
    return user_id


def _is_uuid(value: str) -> bool:
    """Return whether ``value`` parses as a UUID (so the ``::uuid`` cast cannot fail)."""
    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


@router.get("/{tenant_slug}/recently-viewed")
def list_recently_viewed_projects(
    tenant_slug: str,
    limit: int = Query(
        RECENTLY_VIEWED_DEFAULT_LIMIT,
        ge=1,
        le=RECENTLY_VIEWED_MAX_LIMIT,
        description="Maximum projects to return, most recently viewed first.",
    ),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> RecentlyViewedProjectsResponse:
    """
    List the projects the caller most recently opened in this tenant.

    Deleted projects are left out. Each row carries when the caller first and last opened the
    project and how many times.

    Args:
        tenant_slug: The tenant slug
        limit: Maximum rows (1–50, default 10)
        auth_data: Authentication data (injected by dependency)

    Returns:
        The caller's recently viewed projects, newest first
    """
    _ = tenant_slug
    user_id = _require_view_user_id(auth_data)
    enforce_permission(db, auth_data, Resource.PROJECTS, Action.VIEW)
    rows = db.list_recently_viewed_projects(auth_data["tenant_id"], user_id, limit)
    return RecentlyViewedProjectsResponse(
        projects=[RecentlyViewedProject(**{**row, "id": str(row["id"])}) for row in rows]
    )


@router.delete("/{tenant_slug}/recently-viewed", status_code=204)
def clear_recently_viewed_projects(
    tenant_slug: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> None:
    """
    Forget every project the caller has opened in this tenant.

    Only the caller's own history is removed; other members' lists are untouched.

    Args:
        tenant_slug: The tenant slug
        auth_data: Authentication data (injected by dependency)
    """
    _ = tenant_slug
    user_id = _require_view_user_id(auth_data)
    db.clear_recently_viewed_projects(auth_data["tenant_id"], user_id)


@router.post("/{tenant_slug}/{project_id}/views")
def record_project_view(
    tenant_slug: str,
    project_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> ProjectViewRecord:
    """
    Record that the caller opened a project.

    Repeated calls update the same record: the last-viewed time moves forward and the view
    count goes up by one.

    Args:
        tenant_slug: The tenant slug
        project_id: The project ID
        auth_data: Authentication data (injected by dependency)

    Returns:
        The caller's view record for the project

    Raises:
        HTTPException: 404 when the project does not exist, is deleted, or is in another tenant.
    """
    _ = tenant_slug
    user_id = _require_view_user_id(auth_data)
    enforce_permission(db, auth_data, Resource.PROJECTS, Action.VIEW)
    row = (
        db.record_project_view(auth_data["tenant_id"], user_id, project_id)
        if _is_uuid(project_id)
        else None
    )
    if not row:
        raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")
    return ProjectViewRecord(**{**row, "project_id": str(row["project_id"])})


# --- Pinned projects (#513) -------------------------------------------------------------
#
# Personal, like the view history above: tenant from the token, user from the credentials.
# ``/pinned`` is registered before ``/{tenant_slug}/{project_id}`` for the same reason.

PROJECT_PIN_LIMIT = 8


@router.get("/{tenant_slug}/pinned")
def list_pinned_projects(
    tenant_slug: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> PinnedProjectsResponse:
    """
    List the projects the caller pinned in this tenant, newest pin first.

    Deleted projects are left out. At most ``pinLimit`` (8) projects can be pinned.

    Args:
        tenant_slug: The tenant slug
        auth_data: Authentication data (injected by dependency)

    Returns:
        The caller's pinned projects and the pin limit
    """
    _ = tenant_slug
    user_id = _require_view_user_id(auth_data)
    enforce_permission(db, auth_data, Resource.PROJECTS, Action.VIEW)
    rows = db.list_pinned_projects(auth_data["tenant_id"], user_id, PROJECT_PIN_LIMIT)
    return PinnedProjectsResponse(
        projects=[PinnedProject(**{**row, "id": str(row["id"])}) for row in rows],
        pin_limit=PROJECT_PIN_LIMIT,
    )


@router.put("/{tenant_slug}/{project_id}/pin")
def pin_project(
    tenant_slug: str,
    project_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> ProjectPinRecord:
    """
    Pin a project to the caller's Home.

    Idempotent: pinning a project that is already pinned returns its existing pin.

    Args:
        tenant_slug: The tenant slug
        project_id: The project ID
        auth_data: Authentication data (injected by dependency)

    Returns:
        The caller's pin, with how many projects they have pinned and the limit

    Raises:
        HTTPException: 404 when the project does not exist, is deleted, or is in another tenant;
            409 ``pin_limit_reached`` when the caller already has 8 pinned projects.
    """
    _ = tenant_slug
    user_id = _require_view_user_id(auth_data)
    enforce_permission(db, auth_data, Resource.PROJECTS, Action.VIEW)
    if not _is_uuid(project_id):
        raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")

    result = db.pin_project(
        auth_data["tenant_id"], user_id, project_id, limit=PROJECT_PIN_LIMIT
    )
    if result["status"] == "not_found":
        raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")
    if result["status"] == "limit_reached":
        raise HTTPException(
            status_code=409,
            detail={
                "code": "pin_limit_reached",
                "message": f"You can pin up to {PROJECT_PIN_LIMIT} projects. Unpin one first.",
                "limit": PROJECT_PIN_LIMIT,
            },
        )

    pin = result["pin"]
    return ProjectPinRecord(
        project_id=str(pin["project_id"]),
        pinned_at=pin["pinned_at"],
        pinned_count=result["count"],
        pin_limit=PROJECT_PIN_LIMIT,
    )


@router.delete("/{tenant_slug}/{project_id}/pin", status_code=204)
def unpin_project(
    tenant_slug: str,
    project_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> None:
    """
    Unpin a project from the caller's Home.

    Idempotent: unpinning a project that is not pinned also returns 204.

    Args:
        tenant_slug: The tenant slug
        project_id: The project ID
        auth_data: Authentication data (injected by dependency)
    """
    _ = tenant_slug
    user_id = _require_view_user_id(auth_data)
    if _is_uuid(project_id):
        db.unpin_project(auth_data["tenant_id"], user_id, project_id)


# --- Time spent per project (#544) ------------------------------------------------------
#
# Active time is recorded by the app's project pages (a heartbeat a minute while visible and in
# use) into ``apiome.project_time``; this route only reads it, and only the caller's own.

TIME_SPENT_MAX_DAYS = 90
TIME_SPENT_MAX_PROJECTS = 50


@router.get("/{tenant_slug}/time-spent")
def get_time_spent(
    tenant_slug: str,
    days: int = Query(
        7,
        ge=1,
        le=TIME_SPENT_MAX_DAYS,
        description="The window in UTC days, counting today (1–90, default 7).",
    ),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> ProjectTimeSpentResponse:
    """
    The caller's active time per project in this tenant over the last ``days`` days.

    Time is counted while a project's page is open, visible and in use in the app. Only the
    caller's own time is returned; projects are listed most time first (up to 50), deleted ones
    left out. ``totalSeconds`` covers every project in the window.

    Args:
        tenant_slug: The tenant slug
        days: The window in UTC days, counting today
        auth_data: Authentication data (injected by dependency)

    Returns:
        The window, the total and the per-project breakdown
    """
    _ = tenant_slug
    user_id = _require_view_user_id(auth_data)
    enforce_permission(db, auth_data, Resource.PROJECTS, Action.VIEW)
    rows = db.list_project_time(
        auth_data["tenant_id"], user_id, days, TIME_SPENT_MAX_PROJECTS
    )
    return ProjectTimeSpentResponse(
        days=days,
        total_seconds=int(rows[0]["total_seconds"]) if rows else 0,
        projects=[
            ProjectTimeSpent(
                id=str(row["id"]), name=row["name"], slug=row["slug"], seconds=int(row["seconds"])
            )
            for row in rows
        ],
    )


@router.get("/{tenant_slug}/{project_id}")
def get_project(
    tenant_slug: str,
    project_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> ProjectSchema:
    """
    Get a specific project by ID.

    Supports authentication via JWT token or API key.

    Args:
        tenant_slug: The tenant slug
        project_id: The project ID
        auth_data: Authentication data (injected by dependency)

    Returns:
        The project details
    """
    project = db.get_project_by_id(project_id, auth_data['tenant_id'])

    if not project:
        raise HTTPException(
            status_code=404,
            detail=f"Project not found: {project_id}"
        )

    tenant_id = auth_data["tenant_id"]
    group_id = db.get_identity_group_id_for_project(tenant_id, project_id)
    related = build_related_artifact_refs(
        db.get_related_artifact_rows(tenant_id, project_id)
    )

    return ProjectSchema(
        **project,
        identity_group_id=group_id,
        related_artifacts=related,
    )


@router.get(
    "/{tenant_slug}/{project_id}/conversions",
    response_model=ProjectConversionHistoryResponse,
    summary="List the conversions that produced a Project",
)
def get_project_conversion_history(
    tenant_slug: str,
    project_id: str,
    limit: int = limit_query(MAX_PAGE_LIMIT),
    cursor: Optional[str] = cursor_query(),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> ProjectConversionHistoryResponse:
    """Return the conversion-provenance rows that produced this Project, newest first (CPDO-3.3).

    The converted-project side of the conversion history: each entry links a target revision of this
    Project back to the library item + source revision it was converted from, with the fidelity
    outcome, the content-addressed evidence snapshot id, and whether that snapshot is replayable.
    Empty for projects that were never a conversion target. Requires authentication + tenant
    scoping only, like every other project read.

    One page of at most ``limit`` rows (200 at most); pass the page's ``nextCursor`` as ``cursor``
    while ``hasMore`` is true (#7196).

    Args:
        tenant_slug: The tenant slug.
        project_id: The (target) project ID.
        limit: Page size.
        cursor: Where the page starts (``nextCursor`` of the previous page).
        auth_data: Authentication data (injected by dependency).

    Returns:
        The :class:`~app.models.ProjectConversionHistoryResponse`, newest first.

    Raises:
        HTTPException: 400 for a malformed cursor; 404 when the project is unknown.
    """
    _ = tenant_slug
    tenant_id = auth_data["tenant_id"]
    after = PROJECT_CONVERSIONS_ORDER.parse(cursor)

    project = db.get_project_core(project_id, tenant_id)
    if not project:
        raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")

    rows = db.get_conversions_for_project(tenant_id, project_id, limit=limit + 1, cursor=after)
    page = PROJECT_CONVERSIONS_ORDER.page(rows, limit)
    return ProjectConversionHistoryResponse(
        project_id=project_id,
        conversions=[provenance_entry(row) for row in page.items],
        has_more=page.has_more,
        next_cursor=page.next_cursor,
    )


@router.get(
    "/{tenant_slug}/{project_id}/conversions/{provenance_id}/evidence",
    response_model=ConversionEvidenceResponse,
    summary="Page through the stored evidence snapshot of one conversion of this Project",
)
def get_project_conversion_evidence(
    tenant_slug: str,
    project_id: str,
    provenance_id: str,
    scope: Optional[str] = Query(
        None,
        description="Restrict the page to one edge scope: checklist / construct / loss / analysis.",
    ),
    cursor: Optional[str] = Query(
        None, description="Opaque cursor from a previous page; omit to start at the beginning."
    ),
    limit: int = Query(
        50, ge=1, le=500, description="Maximum edges per page; clamped server-side."
    ),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> ConversionEvidenceResponse:
    """Return one page of the exact evidence graph a conversion of this Project was approved with.

    The project-side twin of the API Library evidence read, and deliberately reachable even when the
    source library item has been deleted (``source_project_id`` is ``SET NULL`` on the ledger): the
    converted artifact must keep its approved evidence readable regardless of what happened to the
    source. Served from the content-addressed snapshot store (CPDO-3.3, V215), never rebuilt; an
    unservable snapshot degrades to an explicit HTTP 200 state, never an error.

    Carries source-native coordinates, so it is gated on the same ``imports:view`` permission as the
    catalog-side reads, checked **after** the project lookup so a cross-tenant id 404s rather than
    confirming its existence with a 403. A provenance row that did not target this Project 404s.

    Args:
        tenant_slug: The tenant slug.
        project_id: The (target) project ID.
        provenance_id: The ``conversion_provenance`` row whose snapshot to page.
        scope: Restrict the page to one edge scope; omit to page every scope.
        cursor: Opaque page cursor.
        limit: Maximum edges per page.
        auth_data: Authentication data (injected by dependency).

    Returns:
        The :class:`~app.models.ConversionEvidenceResponse` — snapshot state, summary, and one page.

    Raises:
        HTTPException: 400 for an unknown scope, 404 for an unknown project/provenance row, 422 for
            a malformed cursor.
    """
    _ = tenant_slug
    tenant_id = auth_data["tenant_id"]

    parsed_scope = parse_evidence_scope(scope)

    project = db.get_project_core(project_id, tenant_id)
    if not project:
        raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")

    enforce_permission(
        db,
        auth_data,
        Resource.IMPORTS,
        Action.VIEW,
        target=f"project:{project_id}:conversion-evidence",
    )

    row = db.get_conversion_provenance_by_id(tenant_id, provenance_id)
    if not row or str(row.get("target_project_id")) != str(project_id):
        raise HTTPException(status_code=404, detail=f"Conversion not found: {provenance_id}")

    snapshot_row = None
    if row.get("projection_manifest_hash"):
        snapshot_row = db.get_conversion_evidence_snapshot(
            tenant_id, row["projection_manifest_hash"]
        )

    try:
        return evidence_response(
            row=row,
            snapshot_row=snapshot_row,
            cursor=cursor,
            limit=limit,
            scope=parsed_scope,
            project_id=project_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/{tenant_slug}/by-slug/{project_slug}")
def get_project_by_slug(
    tenant_slug: str,
    project_slug: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> ProjectSchema:
    """
    Get a specific project by slug.

    Supports authentication via JWT token or API key.

    Args:
        tenant_slug: The tenant slug
        project_slug: The project slug
        auth_data: Authentication data (injected by dependency)

    Returns:
        The project details
    """
    project = db.get_project_by_slug(project_slug, auth_data['tenant_id'])

    if not project:
        raise HTTPException(
            status_code=404,
            detail=f"Project not found with slug: {project_slug}"
        )

    return ProjectSchema(**project)


@router.post(
    "/{tenant_slug}",
    responses={
        403: {"description": "Not allowed, or the plan has no room for another project (`PLAN_LIMIT_REACHED`)."}
    },
)
def create_project(
    tenant_slug: str,
    request: ProjectCreateRequest,
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> ProjectSchema:
    """
    Create a new project.

    Supports authentication via JWT token or API key.
    When using JWT, the creator_id field will be set to the authenticated user.

    Args:
        tenant_slug: The tenant slug
        request: Project creation data
        auth_data: Authentication data (injected by dependency)

    Returns:
        The created project
    """
    enforce_permission(db, auth_data, Resource.PROJECTS, Action.CREATE)
    # Validate required fields
    if not request.name or not request.name.strip():
        raise HTTPException(
            status_code=400,
            detail="Project name is required"
        )

    if not request.slug or not request.slug.strip():
        raise HTTPException(
            status_code=400,
            detail="Project slug is required"
        )

    # Validate slug format (alphanumeric, hyphens, underscores only)
    slug = request.slug.strip().lower()
    if not all(c.isalnum() or c in '-_' for c in slug):
        raise HTTPException(
            status_code=400,
            detail="Project slug can only contain letters, numbers, hyphens, and underscores"
        )

    if len(slug) < 2:
        raise HTTPException(
            status_code=400,
            detail="Project slug must be at least 2 characters long"
        )

    if len(slug) > 50:
        raise HTTPException(
            status_code=400,
            detail="Project slug must be 50 characters or less"
        )

    try:
        # JWT: token user_id. API key: api_keys.created_by_user_id or tenant admin/member fallback.
        creator_id = get_authenticated_user_id(auth_data)
        if creator_id is None:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Cannot resolve creator user for this tenant (projects.creator_id is required). "
                    "With API keys: apply DB migration 20260509-220000.sql, create a new key from the UI "
                    "(stores created_by_user_id), or ensure the tenant has at least one member."
                ),
            )

        # Create project
        project = db.create_project(
            tenant_id=auth_data['tenant_id'],
            creator_id=creator_id,
            name=request.name.strip(),
            slug=slug,
            description=request.description.strip() if request.description else None,
            metadata=request.metadata
        )

        return ProjectSchema(**project)
    except PlanLimitReached:
        raise  # 403, answered by the handler in app.main (#8118)
    except Exception as e:
        # Check for unique constraint violation
        if "unique constraint" in str(e).lower() or "23505" in str(e):
            raise HTTPException(
                status_code=409,
                detail=taken_message(
                    db.execute_query,
                    PROJECT_SLUG,
                    auth_data["tenant_id"],
                    slug,
                    f"A project with slug '{slug}' already exists in this tenant",
                ),
            )
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/{tenant_slug}/{project_id}")
def update_project(
    tenant_slug: str,
    project_id: str,
    request: ProjectUpdateRequest,
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> ProjectSchema:
    """
    Update an existing project.

    Supports authentication via JWT token or API key.

    Args:
        tenant_slug: The tenant slug
        project_id: The project ID
        request: Project update data
        auth_data: Authentication data (injected by dependency)

    Returns:
        The updated project

    Raises:
        HTTPException: 409 ``update_conflict`` when ``expectedUpdatedAt`` is given and the
            project changed since (#3205); 409 for a slug already taken; 404 / 400 as before.
    """
    enforce_permission(db, auth_data, Resource.PROJECTS, Action.EDIT)
    # Check if project exists
    existing = db.get_project_core(project_id, auth_data['tenant_id'])
    if not existing:
        raise HTTPException(
            status_code=404,
            detail=f"Project not found: {project_id}"
        )

    # Validate slug if provided
    if request.slug is not None:
        slug = request.slug.strip().lower()
        if not all(c.isalnum() or c in '-_' for c in slug):
            raise HTTPException(
                status_code=400,
                detail="Project slug can only contain letters, numbers, hyphens, and underscores"
            )
        if len(slug) < 2:
            raise HTTPException(
                status_code=400,
                detail="Project slug must be at least 2 characters long"
            )
        if len(slug) > 50:
            raise HTTPException(
                status_code=400,
                detail="Project slug must be 50 characters or less"
            )

    # Validate name if provided
    if request.name is not None and not request.name.strip():
        raise HTTPException(
            status_code=400,
            detail="Project name cannot be empty"
        )

    try:
        # Build updates dict from request
        updates = {}
        if request.name is not None:
            updates['name'] = request.name.strip()
        if request.description is not None:
            updates['description'] = request.description.strip() if request.description else None
        if request.slug is not None:
            updates['slug'] = request.slug.strip().lower()
        if request.enabled is not None:
            updates['enabled'] = request.enabled
        if request.metadata is not None:
            updates['metadata'] = request.metadata
        if request.public_payload_check is not None:
            updates['public_payload_check'] = request.public_payload_check
        fs = getattr(request, "model_fields_set", set())
        if "change_report_template_version_id" in fs:
            updates["change_report_template_version_id"] = request.change_report_template_version_id

        # Update project — guarded by the caller's last-read updated_at when given (#3205).
        try:
            project = db.update_project(
                project_id,
                auth_data['tenant_id'],
                updates,
                expected_updated_at=request.expected_updated_at,
            )
        except ProjectUpdateConflict as conflict:
            current = conflict.current_updated_at
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "update_conflict",
                    "message": "The project changed since it was read; re-fetch it and retry.",
                    "current_updated_at": current.isoformat() if hasattr(current, "isoformat") else current,
                },
            )

        if not project:
            raise HTTPException(
                status_code=404,
                detail=f"Project not found: {project_id}"
            )

        return ProjectSchema(**project)
    except HTTPException:
        raise
    except Exception as e:
        # Check for unique constraint violation
        if "unique constraint" in str(e).lower() or "23505" in str(e):
            raise HTTPException(
                status_code=409,
                detail=taken_message(
                    db.execute_query,
                    PROJECT_SLUG,
                    auth_data["tenant_id"],
                    request.slug.strip().lower() if request.slug else None,
                    "A project with that slug already exists in this tenant",
                ),
            )
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{tenant_slug}/{project_id}/deletion-impact")
def get_project_deletion_impact(
    tenant_slug: str,
    project_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """
    What permanently deleting a project would destroy (CLI 3.5, #3206).

    Counts every revision (soft-deleted ones included — a permanent delete removes them too), the
    live **published** revisions among them, and the classes, properties and paths under the
    project. Works for a soft-deleted project as well, so an archived project can be reviewed
    before it is purged. Requires ``projects:view``.

    Args:
        tenant_slug: The tenant slug
        project_id: The project ID (live or soft-deleted)
        auth_data: Authentication data (injected by dependency)

    Returns:
        ``{project_id, slug, name, deleted, versions, published_versions, unpublished_versions,
        classes, properties, paths}``.
    """
    enforce_permission(db, auth_data, Resource.PROJECTS, Action.VIEW)
    tenant_id = auth_data["tenant_id"]
    project = db.get_project_core(project_id, tenant_id, include_deleted=True)
    if not project:
        raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")
    impact = db.get_project_deletion_impact(project_id, tenant_id) or {}
    return {
        "project_id": str(project["id"]),
        "slug": project.get("slug"),
        "name": project.get("name"),
        "deleted": project.get("deleted_at") is not None,
        "versions": impact.get("versions", 0),
        "published_versions": impact.get("published_versions", 0),
        "unpublished_versions": impact.get("unpublished_versions", 0),
        "classes": impact.get("classes", 0),
        "properties": impact.get("properties", 0),
        "paths": impact.get("paths", 0),
    }


@router.delete("/{tenant_slug}/{project_id}")
def delete_project(
    tenant_slug: str,
    project_id: str,
    permanent: bool = Query(
        False,
        description="Delete the project and everything under it irreversibly (CLI 3.5, #3206). "
        "Without it the delete is a soft delete, undone with POST …/restore.",
    ),
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> Dict[str, Any]:
    """
    Delete a project — a soft delete by default, or permanently with ``?permanent=true``.

    A soft delete hides the project and keeps everything, so ``POST …/restore`` brings it back.
    A permanent delete removes the project, its revisions, classes, properties and paths in one
    transaction; it also accepts a project that is already soft-deleted. Audit history is never
    deleted: if a revision is referenced by audit records the delete is refused with ``409``
    (``delete_blocked``) and nothing is removed. Requires ``projects:delete``.

    Supports authentication via JWT token or API key.

    Args:
        tenant_slug: The tenant slug
        project_id: The project ID
        permanent: Delete irreversibly instead of soft-deleting.
        auth_data: Authentication data (injected by dependency)

    Returns:
        A success message, and ``permanent`` saying which kind of delete was made.
    """
    enforce_permission(db, auth_data, Resource.PROJECTS, Action.DELETE)
    # Check if project exists (a permanent delete may also purge an already soft-deleted one)
    existing = db.get_project_core(project_id, auth_data['tenant_id'], include_deleted=permanent)
    if not existing:
        raise HTTPException(
            status_code=404,
            detail=f"Project not found: {project_id}"
        )

    if permanent:
        try:
            deleted = db.permanently_delete_project(project_id, auth_data["tenant_id"])
        except ProjectDeleteBlocked as blocked:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "delete_blocked",
                    "message": "The project has history that cannot be deleted "
                    f"(referenced from {blocked.table or 'another table'}); "
                    "archive it (soft delete) instead.",
                    "table": blocked.table,
                },
            )
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")
        return {
            "message": f"Project '{existing['name']}' permanently deleted",
            "permanent": True,
        }

    # Delete the project
    success = db.delete_project(project_id, auth_data['tenant_id'])

    if not success:
        raise HTTPException(
            status_code=500,
            detail="Failed to delete project"
        )

    return {"message": f"Project '{existing['name']}' deleted successfully", "permanent": False}


@router.post(
    "/{tenant_slug}/{project_id}/restore",
    responses={
        403: {"description": "Not allowed, or the plan has no room for it (`PLAN_LIMIT_REACHED`); it stays deleted."}
    },
)
def restore_project(
    tenant_slug: str,
    project_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> ProjectSchema:
    """Restore a soft-deleted project (clears deleted_at, sets enabled).

    A restored project counts toward the plan again, so it is refused while the plan has no room.
    """
    enforce_permission(db, auth_data, Resource.PROJECTS, Action.EDIT)
    row = db.get_project_core(
        project_id, auth_data['tenant_id'], include_deleted=True
    )
    if not row:
        raise HTTPException(
            status_code=404,
            detail=f"Project not found: {project_id}",
        )
    if row.get("deleted_at") is None:
        raise HTTPException(
            status_code=400,
            detail="Project is not deleted",
        )

    restored = db.restore_project(
        project_id, auth_data['tenant_id'], get_authenticated_user_id(auth_data)
    )
    if not restored:
        raise HTTPException(
            status_code=409,
            detail="Project could not be restored (it may have already been restored or permanently deleted)",
        )

    project = db.get_project_by_id(project_id, auth_data['tenant_id'])
    if not project:
        raise HTTPException(
            status_code=500,
            detail="Project was restored but could not be reloaded",
        )
    return ProjectSchema(**project)


def _project_metadata_dict(project: Dict[str, Any]) -> Dict[str, Any]:
    """A project row's ``metadata`` as a dict (it may arrive as JSON text)."""
    raw = project.get("metadata")
    if isinstance(raw, str):
        import json

        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    return dict(raw) if isinstance(raw, dict) else {}


def _tags_out(project_id: str, tags: List[Dict[str, Any]]) -> ProjectOpenApiTagsOut:
    """The tag-list response for stored (normalized) tags."""
    return ProjectOpenApiTagsOut(
        project_id=str(project_id),
        tags=[OpenApiTagObject.model_validate(tag) for tag in tags],
    )


@router.get("/{tenant_slug}/{project_id}/openapi-tags", response_model=ProjectOpenApiTagsOut)
def get_project_openapi_tags(
    tenant_slug: str,
    project_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> ProjectOpenApiTagsOut:
    """List the project's OpenAPI tags, with the OpenAPI 3.2 ``summary`` / ``parent`` / ``kind``.

    The list an OpenAPI import kept (project metadata ``x-apiome-tag-taxonomy``), in document
    order; the generated document's top-level ``tags`` are written from it (#7048).

    Raises:
        HTTPException: 404 when the project is not in the tenant.
    """
    enforce_permission(db, auth_data, Resource.PROJECTS, Action.VIEW)
    project = db.get_project_by_id(project_id, auth_data["tenant_id"])
    if not project:
        raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")
    return _tags_out(project_id, read_stored_tags(_project_metadata_dict(project)))


@router.put("/{tenant_slug}/{project_id}/openapi-tags", response_model=ProjectOpenApiTagsOut)
def replace_project_openapi_tags(
    tenant_slug: str,
    project_id: str,
    request: ProjectOpenApiTagsUpdateRequest,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> ProjectOpenApiTagsOut:
    """Replace the project's OpenAPI tag list (the tag hierarchy editor's save, #7048).

    The list replaces the stored one; an empty list clears it. Every other metadata key is kept.

    Raises:
        HTTPException: 404 when the project is not in the tenant; 422 ``invalid_tags`` listing each
            problem (a repeated name, a ``parent`` that is the tag itself, names no listed tag or
            closes a cycle); 409 ``update_conflict`` when the project changed while saving.
    """
    enforce_permission(db, auth_data, Resource.PROJECTS, Action.EDIT)
    project = db.get_project_by_id(project_id, auth_data["tenant_id"])
    if not project:
        raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")

    tags = [normalize_tag(tag.model_dump(by_alias=True, exclude_none=True)) for tag in request.tags]
    errors = validate_tags(tags)
    if errors:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_tags", "message": "The tag list is not valid.", "errors": errors},
        )

    metadata = _project_metadata_dict(project)
    if tags:
        metadata[TAG_TAXONOMY_METADATA_KEY] = stored_taxonomy(tags)
    else:
        metadata.pop(TAG_TAXONOMY_METADATA_KEY, None)

    try:
        updated = db.update_project(
            project_id,
            auth_data["tenant_id"],
            {"metadata": metadata},
            expected_updated_at=project.get("updated_at"),
        )
    except ProjectUpdateConflict:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "update_conflict",
                "message": "The project changed while the tags were saved; re-read them and retry.",
            },
        )
    if not updated:
        raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")
    return _tags_out(project_id, read_stored_tags(_project_metadata_dict(updated)))
