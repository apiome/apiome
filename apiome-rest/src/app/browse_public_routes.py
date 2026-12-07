"""
Public browse directory endpoints (no authentication).

Mirrors the data surfaced by ``apiome-browse`` ``getPublicTenants`` and
``getDirectoryStats`` for CLI and API consumers.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from functools import cmp_to_key
from typing import Any, Dict, List, Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response

from . import browse_public_cache
from .auth import resolve_optional_tenant_member_auth
from .browse_change_summary import browse_version_changes_summary
from .browse_changelog_markdown import render_project_changelog_markdown
from .browse_facets import (
    normalize_format_filter,
    normalize_protocol_filter,
    sort_format_counts,
    sort_protocol_counts,
)
from .browse_list_paging import BROWSE_PROJECTS_ORDER
from .database import db
from .keyset_pagination import MAX_REVISION_PAGE_LIMIT, cursor_query, limit_query, offset_query
from .models import (
    BrowseDirectoryStats,
    BrowseFacetCount,
    BrowseFacets,
    BrowsePublicProjectRow,
    BrowsePublicProjectsResponse,
    BrowsePublicTenantRow,
    BrowsePublicTenantsResponse,
    BrowsePublicVersionRow,
    BrowsePublicVersionsResponse,
)
from .semver_version import parse_semver as _parse_semver

router = APIRouter(prefix="/v1/browse", tags=["browse"])


def _cmp_prerelease(a: tuple[str, ...], b: tuple[str, ...]) -> int:
    if not a and not b:
        return 0
    if not a:
        return 1
    if not b:
        return -1
    for ai, bi in zip(a, b):
        if ai == bi:
            continue
        ai_num = ai.isdigit()
        bi_num = bi.isdigit()
        if ai_num and bi_num:
            return 1 if int(ai) > int(bi) else -1
        if ai_num != bi_num:
            return -1 if ai_num else 1
        return 1 if ai > bi else -1
    if len(a) == len(b):
        return 0
    return 1 if len(a) > len(b) else -1


def _compare_version_slug_desc(a_slug: str, b_slug: str) -> int:
    a_parsed = _parse_semver(a_slug)
    b_parsed = _parse_semver(b_slug)
    if a_parsed and b_parsed:
        if a_parsed[:3] != b_parsed[:3]:
            return -1 if a_parsed[:3] > b_parsed[:3] else 1
        prerelease_cmp = _cmp_prerelease(a_parsed[3], b_parsed[3])
        if prerelease_cmp != 0:
            return -1 if prerelease_cmp > 0 else 1
        a_lower = a_slug.lower()
        b_lower = b_slug.lower()
        if a_lower == b_lower:
            return 0
        return -1 if a_lower > b_lower else 1
    if a_parsed and not b_parsed:
        return -1
    if b_parsed and not a_parsed:
        return 1
    a_lower = a_slug.lower()
    b_lower = b_slug.lower()
    if a_lower == b_lower:
        return 0
    return -1 if a_lower > b_lower else 1


def _sort_versions_semver_desc(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(
        rows,
        key=cmp_to_key(
            lambda a, b: _compare_version_slug_desc(
                str(a.get("version_id") or ""),
                str(b.get("version_id") or ""),
            )
        ),
    )


#: Shared documentation for the two facet query parameters, so every browse listing describes them
#: identically (MFI-6.1).
_PROTOCOL_QUERY_DESCRIPTION = (
    "Filter by canonical paradigm: rest, rpc, event, graph, data_schema, agent. "
    "Punctuation-insensitive (``data-schema`` works) and unknown values simply match nothing."
)
_FORMAT_QUERY_DESCRIPTION = (
    "Filter by specific source format key as captured at import (e.g. openapi-3.1, protobuf, "
    "graphql). Case-insensitive; unknown values simply match nothing."
)


def _facet_value(value: Any) -> str | None:
    """Normalize a single stored facet value for the response (lower-case, blanks become null).

    Args:
        value: A raw ``protocol`` / ``source_format`` column value, possibly None.

    Returns:
        The normalized value, or None when it is absent or blank — matching how the facet counts
        and filters treat an unrecorded value.
    """
    if value is None:
        return None
    text = str(value).strip().lower()
    return text or None


def _string_list(value: Any) -> List[str]:
    """Coerce a database array column into a list of non-empty strings.

    Args:
        value: The raw column value — a list from psycopg, or None for a row with no values.

    Returns:
        The values as strings, blanks dropped; an empty list for anything non-list.
    """
    if not isinstance(value, list):
        return []
    return [str(v) for v in value if v is not None and str(v).strip()]


def _build_facets(counts: Any) -> BrowseFacets:
    """Turn a database facet-count mapping into the ordered, labelled response model.

    Args:
        counts: ``{"protocols": {value: count}, "formats": {value: count}}`` as returned by the
            ``db.*_facets*`` accessors. A malformed or missing axis degrades to empty — a facet row
            is navigational sugar and must never break a listing.

    Returns:
        The facet chips: protocols in canonical paradigm order, formats by descending count.
    """
    protocols: dict = {}
    formats: dict = {}
    if isinstance(counts, dict):
        raw_protocols = counts.get("protocols")
        raw_formats = counts.get("formats")
        if isinstance(raw_protocols, dict):
            protocols = {str(k): int(v) for k, v in raw_protocols.items() if k}
        if isinstance(raw_formats, dict):
            formats = {str(k): int(v) for k, v in raw_formats.items() if k}
    return BrowseFacets(
        protocols=[
            BrowseFacetCount(value=value, label=label, count=count)
            for value, label, count in sort_protocol_counts(protocols)
        ],
        formats=[
            BrowseFacetCount(value=value, label=label, count=count)
            for value, label, count in sort_format_counts(formats)
        ],
    )


def _browse_project_domain_label(metadata: Any) -> str:
    """Human-facing domain/category cell (matches CLI ``domainDisplay`` semantics)."""
    if not metadata or not isinstance(metadata, dict):
        return "—"
    d_raw = metadata.get("domain")
    if isinstance(d_raw, str):
        d = d_raw.strip()
        if d:
            return d
    c_raw = metadata.get("domainCategory")
    if isinstance(c_raw, str):
        c = c_raw.strip()
        if c and c.lower() != "none":
            return c
    return "—"


@router.get("/tenants", response_model=BrowsePublicTenantsResponse)
def list_public_browse_tenants(
    response: Response,
    search: str | None = Query(
        None,
        description="Case-insensitive substring filter on tenant name and slug.",
    ),
    sort: Literal["latest", "name", "projects"] = Query(
        "name",
        description="Sort order: name (default), projects (desc), or latest activity (desc).",
    ),
    protocol: str | None = Query(None, description=_PROTOCOL_QUERY_DESCRIPTION),
    source_format: str | None = Query(None, alias="format", description=_FORMAT_QUERY_DESCRIPTION),
    limit: int = limit_query(MAX_REVISION_PAGE_LIMIT, maximum=MAX_REVISION_PAGE_LIMIT),
    offset: int = offset_query(),
) -> BrowsePublicTenantsResponse:
    """The public tenant directory, one window at a time.

    Two of the three sorts are aggregates (project count, latest activity), so the directory
    pages by ``limit`` + ``offset`` rather than by cursor; ``has_more`` says whether another
    window follows (#7196).

    The directory is the same for every caller, so its statistics, each window and each facet
    count are reused for ``BROWSE_PUBLIC_CACHE_TTL_SECONDS`` (default 120 s) per API instance, and
    the response says so: ``Cache-Control: public, max-age=<that interval>``. A publish therefore
    shows up within one interval. With the setting at ``0`` every request reads the database and
    the response is ``no-store`` (DBP-1.16, #7199).
    """
    protocol_filter = normalize_protocol_filter(protocol)
    format_filter = normalize_format_filter(source_format)
    search_key = search.strip() if search and search.strip() else ""

    stats = browse_public_cache.cached("directory-stats", db.get_public_browse_directory_stats)
    rows = browse_public_cache.cached(
        ("tenants", search_key, sort, protocol_filter, format_filter, limit, offset),
        lambda: db.list_public_browse_tenants(
            search=search,
            sort=sort,
            protocol=protocol_filter,
            source_format=format_filter,
            limit=limit + 1,
            offset=offset,
        ),
    )
    has_more = len(rows) > limit
    rows = rows[:limit]
    tenants = [
        BrowsePublicTenantRow.model_validate(
            {**r, "protocols": _string_list(r.get("protocols")), "formats": _string_list(r.get("formats"))}
        )
        for r in rows
    ]
    facets = _build_facets(
        browse_public_cache.cached(
            ("tenant-facets", search_key),
            lambda: db.get_public_browse_tenant_facets(search=search),
        )
    )
    response.headers["Cache-Control"] = browse_public_cache.cache_control_header()
    return BrowsePublicTenantsResponse(
        directory_stats=BrowseDirectoryStats.model_validate(stats),
        tenants=tenants,
        filtered_count=len(tenants),
        has_more=has_more,
        facets=facets,
    )


@router.get(
    "/tenants/{tenant_slug}/projects",
    response_model=BrowsePublicProjectsResponse,
    responses={
        401: {"description": "Credentials provided but could not be validated."},
        403: {"description": "Credentials provided but not authorized for this tenant."},
        404: {"description": "Tenant not found."},
    },
)
def list_public_browse_projects(
    tenant_slug: str,
    request: Request,
    search: str | None = Query(
        None,
        description="Case-insensitive substring filter on project slug and name.",
    ),
    domain: str | None = Query(
        None,
        description="Filter by project metadata domain or domainCategory (case-insensitive).",
    ),
    has_published: bool = Query(
        False,
        description="Only include projects with at least one published version (visibility rules apply).",
    ),
    protocol: str | None = Query(None, description=_PROTOCOL_QUERY_DESCRIPTION),
    source_format: str | None = Query(None, alias="format", description=_FORMAT_QUERY_DESCRIPTION),
    limit: int = limit_query(MAX_REVISION_PAGE_LIMIT, maximum=MAX_REVISION_PAGE_LIMIT),
    cursor: str | None = cursor_query(),
    authorization: str | None = Header(None),
    x_api_key: str | None = Header(None, alias="X-API-Key"),
) -> BrowsePublicProjectsResponse:
    """A tenant's Browse projects in slug order, one page at a time (#7196).

    Pass the previous page's ``next_cursor`` as ``cursor`` until ``has_more`` is false. A
    malformed cursor is a ``400``.
    """
    after = BROWSE_PROJECTS_ORDER.parse(cursor)
    tenant = db.get_tenant_row_by_slug(tenant_slug)
    if tenant is None:
        raise HTTPException(status_code=404, detail=f"Tenant not found: {tenant_slug}")

    is_member = resolve_optional_tenant_member_auth(
        tenant_slug,
        authorization=authorization,
        x_api_key=x_api_key,
        request=request,
    )
    tenant_id = tenant["id"]
    protocol_filter = normalize_protocol_filter(protocol)
    format_filter = normalize_format_filter(source_format)

    if is_member:
        raw_rows = db.list_member_browse_projects_for_tenant(
            tenant_id,
            search=search,
            domain=domain,
            require_published=has_published,
            protocol=protocol_filter,
            source_format=format_filter,
            limit=limit + 1,
            cursor=after,
        )
        facet_counts = db.get_member_browse_project_facets_for_tenant(
            tenant_id,
            search=search,
            domain=domain,
        )
    else:
        raw_rows = db.list_public_browse_projects_for_tenant(
            tenant_id,
            search=search,
            domain=domain,
            require_published=has_published,
            protocol=protocol_filter,
            source_format=format_filter,
            limit=limit + 1,
            cursor=after,
        )
        facet_counts = db.get_public_browse_project_facets_for_tenant(
            tenant_id,
            search=search,
            domain=domain,
        )

    page = BROWSE_PROJECTS_ORDER.page(raw_rows, limit)
    projects = [
        BrowsePublicProjectRow(
            slug=row["slug"],
            name=row["name"],
            domain=_browse_project_domain_label(row.get("metadata")),
            published_versions=int(row["published_versions"] or 0),
            latest_version=row.get("latest_version"),
            latest_published_at=row.get("latest_published_at"),
            protocols=_string_list(row.get("protocols")),
            formats=_string_list(row.get("formats")),
        )
        for row in page.items
    ]

    return BrowsePublicProjectsResponse(
        tenant_slug=str(tenant["slug"]),
        tenant_name=str(tenant["name"]),
        projects=projects,
        filtered_count=len(projects),
        has_more=page.has_more,
        next_cursor=page.next_cursor,
        facets=_build_facets(facet_counts),
    )


@router.get(
    "/tenants/{tenant_slug}/projects/{project_slug}/versions",
    response_model=BrowsePublicVersionsResponse,
    responses={
        401: {"description": "Credentials provided but could not be validated."},
        403: {"description": "Credentials provided but not authorized for this tenant."},
        404: {"description": "Tenant or project not found."},
    },
)
def list_public_browse_versions(
    tenant_slug: str,
    request: Request,
    project_slug: str,
    since: datetime | None = Query(
        None,
        description="Include only versions whose published_at is at or after this timestamp (ISO 8601).",
    ),
    limit: int = limit_query(MAX_REVISION_PAGE_LIMIT, maximum=MAX_REVISION_PAGE_LIMIT),
    offset: int = offset_query(),
    authorization: str | None = Header(None),
    x_api_key: str | None = Header(None, alias="X-API-Key"),
) -> BrowsePublicVersionsResponse:
    """A project's published versions, highest semantic version first (#7196).

    The order is computed after the read, so the list pages by ``limit`` + ``offset`` (not by
    cursor) over the project's 2,000 most recently published versions; ``has_more`` says whether
    another window follows.
    """
    tenant = db.get_tenant_row_by_slug(tenant_slug)
    if tenant is None:
        raise HTTPException(status_code=404, detail=f"Tenant not found: {tenant_slug}")

    is_member = resolve_optional_tenant_member_auth(
        tenant_slug,
        authorization=authorization,
        x_api_key=x_api_key,
        request=request,
    )
    tenant_id = tenant["id"]

    project = db.get_project_by_slug(project_slug, tenant_id)
    if project is None:
        raise HTTPException(status_code=404, detail=f"Project not found: {project_slug}")

    if not is_member:
        if not db.project_has_public_published_version(tenant_id, project_slug):
            raise HTTPException(status_code=404, detail=f"Project not found: {project_slug}")

    if is_member:
        raw_rows = db.list_member_browse_versions_for_project(tenant_id, project_slug, since=since)
    else:
        raw_rows = db.list_public_browse_versions_for_project(tenant_id, project_slug, since=since)

    rows_sorted = _sort_versions_semver_desc(raw_rows)

    versions_out: List[BrowsePublicVersionRow] = []
    for i, row in enumerate(rows_sorted[offset : offset + limit], start=offset):
        next_row = rows_sorted[i + 1] if i + 1 < len(rows_sorted) else None
        baseline_slug = str(next_row["version_id"]) if next_row else None

        tags_raw = row.get("tags") or []
        tags_list = [str(t) for t in tags_raw] if isinstance(tags_raw, list) else []

        desc = row.get("description")
        clog = row.get("change_log")
        summary = browse_version_changes_summary(
            change_path_count=row.get("change_path_count"),
            change_class_count=row.get("change_class_count"),
            change_log=str(clog) if clog is not None else None,
            description=str(desc) if desc is not None else None,
            baseline_version_slug=baseline_slug,
        )

        versions_out.append(
            BrowsePublicVersionRow(
                id=str(row["id"]),
                version_id=str(row["version_id"]),
                published_at=row.get("published_at"),
                tags=tags_list,
                changes_summary=summary,
                description=str(desc) if desc is not None else None,
                change_log=str(clog) if clog is not None else None,
                protocol=_facet_value(row.get("protocol")),
                source_format=_facet_value(row.get("source_format")),
            )
        )

    return BrowsePublicVersionsResponse(
        tenant_slug=str(tenant["slug"]),
        tenant_name=str(tenant["name"]),
        project_slug=str(project["slug"]),
        project_name=str(project["name"]),
        versions=versions_out,
        filtered_count=len(versions_out),
        has_more=offset + limit < len(rows_sorted),
    )


#: Versions read for the project changelog document (matches the Browse page's cap).
_CHANGELOG_MD_VERSION_LIMIT = 500


def _if_none_match_matches(header: str | None, etag: str) -> bool:
    """Whether an ``If-None-Match`` header carries ``etag`` (comma lists, ``W/`` prefixes, ``*``)."""
    if not header:
        return False
    for candidate in header.split(","):
        token = candidate.strip()
        if token.startswith("W/"):
            token = token[2:].strip()
        if token in (etag, "*"):
            return True
    return False


@router.get(
    "/tenants/{tenant_slug}/projects/{project_slug}/changelog.md",
    response_class=Response,
    responses={
        200: {
            "description": "The project changelog as Markdown, one block per published version, newest first.",
            "content": {"text/markdown": {"schema": {"type": "string"}}},
        },
        304: {"description": "Not modified (``If-None-Match`` matched the ETag)."},
        404: {"description": "Tenant or project not found, or the project has no public published version."},
    },
)
def get_public_browse_project_changelog_markdown(
    request: Request,
    tenant_slug: str,
    project_slug: str,
    severity: Literal["breaking", "non-breaking", "docs-only"] | None = Query(
        None,
        description="Only changes of this severity.",
    ),
    path_group: str | None = Query(
        None,
        alias="pathGroup",
        description="Only changes in this path group (for example `/paths/~1pets`).",
    ),
    since: str | None = Query(
        None,
        description="Only versions published after this version label (exclusive). Unknown labels keep every version.",
    ),
) -> Response:
    """
    The public changelog of one API as Markdown (PCX-2.1, #5896).

    Anonymous and cacheable. Every published **public** version from ``version_changelogs``,
    newest first. A classified version's block is exactly ``render_changelog_markdown`` of its
    stored payload (after the optional filters); initial, failed and pending versions render an
    explicit note. Blocks are separated by a horizontal rule. Same content as the Browse
    ``/tenant/{t}/{p}/changelog`` page; ``severity``, ``pathGroup`` and ``since`` match its filters.
    """
    tenant = db.get_tenant_row_by_slug(tenant_slug)
    if tenant is None:
        raise HTTPException(status_code=404, detail=f"Tenant not found: {tenant_slug}")
    tenant_id = tenant["id"]
    if not db.project_has_public_published_version(tenant_id, project_slug):
        raise HTTPException(status_code=404, detail=f"Project not found: {project_slug}")

    rows = db.list_public_version_changelogs_for_project(
        tenant_id, project_slug, limit=_CHANGELOG_MD_VERSION_LIMIT
    )
    body = render_project_changelog_markdown(
        rows,
        severity=severity,
        path_group=(path_group or "").strip() or None,
        since=(since or "").strip() or None,
    )
    etag = '"' + hashlib.sha256(body.encode("utf-8")).hexdigest() + '"'
    headers = {"ETag": etag, "Cache-Control": "public, max-age=300"}
    if _if_none_match_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    return Response(content=body, media_type="text/markdown; charset=utf-8", headers=headers)
