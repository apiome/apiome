"""
Versions API Routes

Provides CRUD endpoints for managing versions within projects.
All endpoints are tenant and project-scoped and require authentication via JWT token or API key.
"""

import json
import logging
import re
import time
from datetime import date as date_cls
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.concurrency import run_in_threadpool

from .api_lifecycle_store import timeline_entries as product_timeline_entries
from .auth import get_authenticated_user_id, validate_authentication
from .branch_push_policy import effective_require_merge_path
from .api_check_suite_gate import assess_check_suite_gate
from .approval_publish_gate import assess_approval_gate
from .contract_tests_publish_gate import AUDIT_ACTION as CONTRACT_TESTS_GATE_AUDIT_ACTION
from .contract_tests_publish_gate import assess_contract_tests_gate, reference_runs
from .pacts_publish_gate import AUDIT_ACTION as PACTS_GATE_AUDIT_ACTION
from .pacts_publish_gate import assess_pacts_publish_gate
from .maturity_publish_gate import AUDIT_ACTION as MATURITY_GATE_AUDIT_ACTION
from .maturity_publish_gate import assess_maturity_gate
from .breaking_publish_guardrail import assess_breaking_publish
from .canonical_model import ApiParadigm
from .compatibility_engine import CompatibilityCheckEngine, compat_audit_detail, openapi_for_revision
from .config import settings
from .database import BranchNotFoundError, StaleHeadPushError, db
from .keyset_pagination import (
    MAX_PAGE_LIMIT,
    MAX_REVISION_PAGE_LIMIT,
    cursor_query,
    limit_query,
    offset_query,
    page_of,
    parse_time_id_cursor,
    set_page_headers,
    time_id_key,
)
from .version_retention import raise_if_pruned
from .mock_bundle import BundleIdentity, build_bundle
from .mock_callbacks import (
    callback_digests,
    callbacks_from_storage,
    callbacks_to_storage,
    validate_mock_callbacks,
)
from .mock_capture import (
    MAX_AUTHORIZATION_HOURS,
    authorization_block,
    canonical_capture_policy,
    capture_authorization_state,
    capture_policy_digest,
    capture_policy_from_storage,
    capture_policy_to_storage,
    fixture_pack_from_captures,
    validate_capture_policy,
)
from .mock_correlation import (
    correlation_from_storage,
    correlation_to_storage,
    validate_mock_correlation,
)
from .mock_correlation_bindings import catalogue_payload
from .mock_preview import (
    FORWARDED_PREVIEW_STATUSES,
    NOT_CONFIGURED_DETAIL,
    MockPreviewError,
    MockPreviewRejected,
    MockPreviewUnavailable,
    effective_mock_settings,
    preview_is_configured,
    request_mock_preview,
    validate_draft_settings,
)
from .mock_fixture_packs import (
    PACK_NAME_PATTERN,
    canonical_pack_provenance,
    fixture_pack_digest,
    fixture_pack_digests,
    fixture_packs_from_storage,
    fixture_packs_to_storage,
    validate_fixture_packs,
)
from .mock_scenario_settings import (
    active_scenario_from_storage,
    chaos_from_storage,
    chaos_to_storage,
    graphql_settings_from_storage,
    graphql_settings_to_storage,
    scenarios_from_storage,
    scenarios_to_storage,
    channel_scenario_key,
    uses_channel_keys,
    uses_graphql_coordinates,
    validate_active_scenario,
    validate_mock_chaos,
    validate_mock_scenarios,
)
from .models import (
    BreakingPublishGuardrailOut,
    PactsPublishGateOut,
    ContractTestsPublishGateOut,
    MockCapturePolicySpec,
    MockCaptureSummary,
    MockChaosSpec,
    MockCallbackSpec,
    MockGraphQlSettingsSpec,
    MockFixturePackProvenanceSpec,
    MockFixturePackSpec,
    MockResponseCorrelationSpec,
    MockScenarioSpec,
    SunsetTimelineEntryOut,
    SunsetTimelineResponse,
    VersionCreateRequest,
    VersionForkRequest,
    VersionMockCallbacksRequest,
    VersionMockCallbacksResponse,
    VersionMockCapturePolicyRequest,
    VersionMockCapturePolicyResponse,
    VersionMockCapturePublishRequest,
    VersionMockCapturePublishResponse,
    VersionMockCaptureReviewRequest,
    VersionMockCaptureReviewResponse,
    VersionMockCapturesResponse,
    VersionMockCorrelationRequest,
    VersionMockCorrelationResponse,
    VersionMockFixturePacksRequest,
    VersionMockFixturePacksResponse,
    VersionMockOperationsResponse,
    VersionMockPreviewRequest,
    VersionMockPreviewResponse,
    VersionMockScenariosRequest,
    VersionMockScenariosResponse,
    VersionMockToggleRequest,
    VersionPublishRequest,
    VersionSchema,
    FreezeSchemaRequest,
    FreezeSchemaResponse,
    VersionUnpublishRequest,
    VersionUnpublishResponse,
    VersionUpdateRequest,
)
from .publication_change_report import (
    generate_change_report_on_publish,
    validate_manual_baseline_revision,
)
from .rate_limit import FixedWindowRateLimiter
from .publication_changelog import generate_version_changelog_on_publish
from .project_timeline import publish_audit_detail
from .publish_notifications import notify_version_published_on_publish
from .original_documents import legacy_source_columns_kept
from .rendered_documents import revision_openapi, store_frozen_schema, warm_rendered_documents
from .spec_snapshot import (
    CODE_ALREADY_FROZEN,
    CODE_NOT_FROZEN,
    CODE_NOT_PUBLISHED,
    build_live_spec,
    render_spec_bytes,
    row_summary,
    sha256_hex,
    snapshot_url,
    summarize,
    unfreeze_refusal,
)
from .version_unpublish import (
    build_unpublish_notification,
    count_active_subscriptions,
    notify_version_unpublished,
    plan_tag_moves,
    previous_published,
)
from .sdk_regen_subscriptions import enqueue_regen_on_publish
from .export_auto_worker import enqueue_auto_export_on_publish
from .permissions import enforce_permission, has_permission, Resource, Action
from .published_immutability import IMMUTABLE_DETAIL, revision_is_published_immutable
from .sunset_readiness_store import readiness_for_entries
from .revision_deprecation import (
    coerce_metadata,
    parse_calendar_date,
    sunset_timeline_fields,
    warnings_for_revision,
)
from .revision_lifecycle import (
    LIFECYCLE_ARCHIVED,
    LIFECYCLE_VALUES,
    effective_lifecycle,
)
from .schema_compatibility import CompatibilityRules
from .version_notes import (
    CommitPolicyViolation,
    commit_policy_http_exception,
    effective_commit_policy,
    enforce_max_commit_payload,
    validate_version_notes,
)
from .contract_automation import run_on_publish as run_contract_runs_on_publish
from .provider_contract_auto_publish import run_on_project_version as run_contract_auto_publish_on_version
from .version_publish_prechecks import enforce_publish_prechecks
from .version_pull_delta import SCHEMA_PULL_DELTA_GUARANTEE, build_schema_pull_delta
from .version_pull_payload import filter_version_pull_dump, resolve_pull_sections
from .version_quality_capture import capture_version_quality_score

from .mock_settings_util import is_private_mock_mode
from . import notification_store
from . import version_overlay_store

router = APIRouter(prefix="/v1/versions", tags=["versions"])

logger = logging.getLogger(__name__)

#: How many deprecated revisions the sunset timeline reads and sorts at most (#7196); its sort
#: date comes from revision metadata, so it cannot be ordered — or cut — in SQL.
SUNSET_TIMELINE_SCAN_CAP = 10_000


_DEFAULT_COMMIT_METADATA_MAX_CHARS = 10_000
_AUTHOR_OR_REF_MAX_CHARS = 500


def _mock_base_url(
    tenant_slug: str,
    project_slug: Optional[str],
    version_label: Optional[str],
    *,
    mock_enabled: bool,
    published: bool,
    mock_private: bool = False,
) -> Optional[str]:
    if not mock_enabled or not project_slug or not version_label:
        return None
    if not published and not mock_private:
        return None
    return f"{settings.mock_public_base_url.rstrip('/')}/{tenant_slug}/{project_slug}/{version_label}"


def _version_schema_response(version_row: Dict[str, Any], tenant_slug: str) -> VersionSchema:
    row = dict(version_row)
    published = bool(row.get("published"))
    mock_private = is_private_mock_mode(row.get("mock_settings"), published=published)
    row["mock_private"] = mock_private
    row["mock_base_url"] = _mock_base_url(
        tenant_slug,
        row.get("project_slug"),
        row.get("version_id"),
        mock_enabled=bool(row.get("mock_enabled")),
        published=published,
        mock_private=mock_private,
    )
    return VersionSchema(**row)


def _optional_commit_metadata_str(
    value: Optional[str],
    *,
    field_name: str = "value",
    max_length: int = _DEFAULT_COMMIT_METADATA_MAX_CHARS,
) -> Optional[str]:
    """Normalize optional commit metadata and reject overlong values (#2563)."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    if len(s) > max_length:
        raise HTTPException(
            status_code=400,
            detail=f"{field_name} must be at most {max_length} characters",
        )
    return s


_SUCCESSOR_RESOLUTION_DESC = (
    "none: return the requested revision only. "
    "resolve: follow metadata.successorRevisionId (same project, #748); JSON body is the final revision; "
    "see X-Apiome-* response headers. "
    "redirect: HTTP 307 to this path with the final revision id and successorResolution=none."
)


def _successor_resolution_headers(
    *,
    requested_id: str,
    final_id: str,
    hops: List[str],
    status: str,
    missing_id: Optional[str],
) -> Dict[str, str]:
    h: Dict[str, str] = {"X-Apiome-Successor-Resolution-Status": status}
    if requested_id != final_id:
        h["X-Apiome-Resolved-From"] = requested_id
    if hops:
        h["X-Apiome-Successor-Chain"] = ",".join(hops)
    if missing_id:
        h["X-Apiome-Missing-Successor-Id"] = missing_id
    return h


def _strong_etag_for_revision(revision_id: str) -> str:
    """Strong ETag for conditional GET (P0-06); value is the revision id (same as push head identity)."""
    return f'"{str(revision_id).strip()}"'


def _if_none_match_matches_revision(revision_id: str, if_none_match: Optional[str]) -> bool:
    """
    True when If-None-Match lists this revision's strong ETag, or when the
    header value is ``*``.  Per RFC 9110 §13.1.2, ``*`` on a GET/HEAD request
    matches any current representation of the resource, so a 304 is
    appropriate whenever the resource exists.
    """
    if not if_none_match or not str(if_none_match).strip():
        return False
    header = str(if_none_match).strip()
    if header == "*":
        return True
    rid = str(revision_id).strip().lower()
    for raw in header.split(","):
        token = raw.strip()
        if not token:
            continue
        if token == "*":
            return True
        if token.startswith("W/"):
            token = token[2:].strip()
        if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
            token = token[1:-1]
        if token.strip().lower() == rid:
            return True
    return False


def _not_modified_revision_response(
    *,
    revision_id: str,
    extra_headers: Optional[Dict[str, str]] = None,
) -> Response:
    headers: Dict[str, str] = {"ETag": _strong_etag_for_revision(revision_id)}
    if extra_headers:
        headers.update(extra_headers)
    return Response(status_code=304, headers=headers)


def _optional_since_revision_query(raw: Optional[str]) -> Optional[str]:
    if raw is None:
        return None
    s = str(raw).strip()
    return s or None


def _redirect_successor_resolution_none(request: Request, *, new_path: str) -> RedirectResponse:
    """307 with ``successorResolution=none``, preserving other query params (e.g. pull sections, #2591)."""
    p = urlparse(str(request.url))
    q = [
        (key, value)
        for key, value in parse_qsl(p.query, keep_blank_values=True)
        if key != "successorResolution"
    ]
    q.append(("successorResolution", "none"))
    loc = urlunparse((p.scheme, p.netloc, new_path, p.params, urlencode(q, doseq=True), p.fragment))
    return RedirectResponse(loc, status_code=307)


def _validated_since_row_for_schema_pull_delta(
    since_revision_id: str,
    *,
    head_revision_id: str,
    project_id: str,
    tenant_id: str,
) -> Dict[str, Any]:
    """Ensure since revision exists, matches project, and lies on the ancestor walk to head (#2592)."""
    row = db.get_version_by_id(since_revision_id, tenant_id)
    if not row:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "UNKNOWN_REVISION_ID",
                "message": f"No revision exists for sinceRevisionId {since_revision_id!r}.",
                "sinceRevisionId": since_revision_id,
            },
        )
    if str(row["project_id"]) != str(project_id):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "REVISION_PROJECT_MISMATCH",
                "message": "sinceRevisionId belongs to a different project than this pull.",
                "sinceRevisionId": since_revision_id,
            },
        )
    ancestors = db.collect_revision_ancestors(str(head_revision_id), tenant_id)
    anc_norm = {str(a) for a in ancestors}
    if str(since_revision_id) not in anc_norm:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "SINCE_NOT_ANCESTOR_OF_HEAD",
                "message": (
                    "sinceRevisionId must name the requested head revision or an ancestor in the "
                    "revision parent graph (parent_version_id / merge_parent_version_id)."
                ),
                "sinceRevisionId": since_revision_id,
                "headRevisionId": str(head_revision_id),
            },
        )
    return row


def _schema_pull_delta_for_head(
    since_revision_id: str,
    *,
    tenant_slug: str,
    tenant_id: str,
    project_id: str,
    head_row: Dict[str, Any],
    since_row: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build ``schemaPullDelta`` for OpenAPI components.schemas between since and head."""
    if since_row is None:
        since_row = _validated_since_row_for_schema_pull_delta(
            since_revision_id,
            head_revision_id=str(head_row["id"]),
            project_id=project_id,
            tenant_id=tenant_id,
        )
    head_revision_id = str(head_row["id"])
    if str(since_row["id"]) == head_revision_id:
        return {
            "sinceRevisionId": since_revision_id,
            "headRevisionId": head_revision_id,
            "removedSchemaNames": [],
            "schemas": {},
            "guarantee": SCHEMA_PULL_DELTA_GUARANTEE,
        }
    since_spec = openapi_for_revision(since_row, tenant_slug, tenant_id)
    head_spec = openapi_for_revision(head_row, tenant_slug, tenant_id)
    return build_schema_pull_delta(
        since_spec,
        head_spec,
        since_revision_id=since_revision_id,
        head_revision_id=head_revision_id,
    )


def _version_pull_http_response(
    version_row: Dict[str, Any],
    *,
    tenant_slug: str,
    include_sections: Optional[str],
    exclude_sections: Optional[str],
    response: Response,
    etag_revision_id: str,
    schema_pull_delta: Optional[Dict[str, Any]] = None,
):
    """
    JSON body for GET version (pull). Same strong ETag as the full representation (#2568); the ETag
    identifies the revision, not the selected field set (#2591).

    When *schema_pull_delta* is set (#2592), the body is always JSON and includes ``schemaPullDelta``
    alongside the version fields (same keys as VersionSchema wire format, subject to section filters).
    """
    try:
        inc, exc = resolve_pull_sections(include_sections, exclude_sections)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    vs = _version_schema_response(version_row, tenant_slug)
    etag = _strong_etag_for_revision(etag_revision_id)
    response.headers["ETag"] = etag
    if schema_pull_delta is None and inc is None and exc is None:
        return vs
    dump = vs.model_dump(by_alias=True, mode="json")
    filtered = filter_version_pull_dump(dump, include_sections=inc, exclude_sections=exc)
    if schema_pull_delta is not None:
        filtered["schemaPullDelta"] = schema_pull_delta
    return JSONResponse(content=filtered, headers=dict(response.headers))


def _workflow_audit_push(
    tenant_id: str,
    project_id: str,
    version_id: Optional[str],
    outcome: str,
    actor_id: Optional[str],
    detail: Optional[Dict[str, Any]] = None,
) -> None:
    db.insert_workflow_audit(
        tenant_id,
        project_id,
        version_id,
        "version.push",
        outcome,
        actor_id,
        detail,
    )


def _workflow_audit_pull(
    tenant_id: str,
    project_id: str,
    version_id: Optional[str],
    outcome: str,
    actor_id: Optional[str],
    detail: Optional[Dict[str, Any]] = None,
) -> None:
    db.insert_workflow_audit(
        tenant_id,
        project_id,
        version_id,
        "version.pull",
        outcome,
        actor_id,
        detail,
    )


def parse_semantic_version(version: str) -> Optional[Dict[str, int]]:
    """Parse a semantic version string into components."""
    match = re.match(r'^(\d+)\.(\d+)\.(\d+)$', version)
    if match:
        return {
            'major': int(match.group(1)),
            'minor': int(match.group(2)),
            'patch': int(match.group(3))
        }
    return None


def bump_patch_version(version: str) -> str:
    """Increment the patch version."""
    parsed = parse_semantic_version(version)
    if parsed:
        return f"{parsed['major']}.{parsed['minor']}.{parsed['patch'] + 1}"
    return '0.1.0'


def bump_minor_version(version: str) -> str:
    """Increment the minor version and reset patch to 0."""
    parsed = parse_semantic_version(version)
    if parsed:
        return f"{parsed['major']}.{parsed['minor'] + 1}.0"
    return '0.1.0'


def _push_guard_published_immutable(
    *,
    tenant_id: str,
    project_id: str,
    parent_version_id: Optional[str],
    creator_id: Optional[str],
    override: bool,
    override_reason: Optional[str],
) -> None:
    """Block push from an immutable published tip unless tenant admin override with audit (#2586)."""
    if not parent_version_id:
        return
    base_ver = db.get_version_by_id(parent_version_id, tenant_id)
    if not base_ver or not revision_is_published_immutable(base_ver):
        return
    is_admin = bool(creator_id and db.is_user_tenant_admin(tenant_id, creator_id))
    if override and not is_admin:
        raise HTTPException(
            status_code=403,
            detail="overridePublishedImmutability requires tenant administrator",
        )
    if not (override and is_admin):
        _workflow_audit_push(
            tenant_id,
            project_id,
            parent_version_id,
            "failure",
            creator_id,
            {"httpStatus": 409, "detail": IMMUTABLE_DETAIL},
        )
        raise HTTPException(status_code=409, detail=IMMUTABLE_DETAIL)
    reason = (override_reason or "").strip() or None
    db.insert_workflow_audit(
        tenant_id,
        project_id,
        parent_version_id,
        "version.immutability_override",
        "success",
        creator_id,
        {"operation": "push", "reason": reason},
    )


def _push_stale_head_detail(*, tenant_id: str, head_revision_id: str) -> Dict[str, Any]:
    """
    409 body for optimistic push conflicts (#2566).
    P0-05 UI: read ``code`` == ``STALE_HEAD``, ``currentHeadRevisionId``, ``currentHead`` (subset).
    """
    head_ver = db.get_version_core(head_revision_id, tenant_id)
    out: Dict[str, Any] = {
        "message": "Branch tip does not match baseRevisionId (stale head or wrong base).",
        "code": "STALE_HEAD",
        "currentHeadRevisionId": head_revision_id,
    }
    if head_ver:
        out["currentHead"] = {
            "revisionId": str(head_ver["id"]),
            "versionId": head_ver.get("version_id"),
            "shortMessage": head_ver.get("description"),
            "createdAt": head_ver.get("created_at"),
        }
    return out


def _resolve_expected_push_head(
    project_id: str,
    tenant_id: str,
    branch_name: Optional[str],
) -> tuple[Optional[str], Optional[Dict[str, Any]]]:
    """
    Expected head revision id before push, and optional branch row to advance.
    """
    branches = db.list_version_branches_for_project(project_id, tenant_id)
    bn = (branch_name or "").strip() or None

    if bn:
        b = db.get_version_branch_by_name(project_id, tenant_id, bn)
        if not b:
            raise HTTPException(status_code=404, detail=f"Branch not found: {bn}")
        return (str(b["tip_version_id"]), b)

    n = len(branches)
    if n == 0:
        tip = db.get_latest_revision_id_for_project(project_id, tenant_id)
        return (tip, None)
    if n == 1:
        b = branches[0]
        return (str(b["tip_version_id"]), b)

    raise HTTPException(
        status_code=400,
        detail={
            "message": "branchName is required when the project has multiple branches",
            "code": "BRANCH_NAME_REQUIRED",
        },
    )


@router.get("/{tenant_slug}/sunset-timeline", response_model=SunsetTimelineResponse)
def get_sunset_timeline(
    tenant_slug: str,
    project_id: Optional[str] = Query(None, alias="projectId"),
    limit: int = limit_query(MAX_REVISION_PAGE_LIMIT, maximum=MAX_REVISION_PAGE_LIMIT),
    offset: int = Query(
        default=0,
        ge=0,
        le=SUNSET_TIMELINE_SCAN_CAP,
        description=(
            "Entries to skip. The timeline is ordered by a date computed from each revision's "
            f"metadata, so it pages by offset; at most {SUNSET_TIMELINE_SCAN_CAP:,}."
        ),
    ),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> SunsetTimelineResponse:
    """
    Aggregate deprecation and sunset dates across projects (#508).
    Must be registered before ``/{tenant_slug}/{project_id}`` so ``sunset-timeline`` is not parsed as a project id.

    ``entries`` is one page of at most ``limit`` revisions (1,000 at most), soonest sunset
    first; ``hasMore`` says whether the timeline continues at ``offset + limit`` (#7196). The
    order is computed from revision metadata, so the timeline is sorted in memory over at most
    10,000 deprecated revisions and pages by ``offset`` rather than by cursor.

    Args:
        tenant_slug: The tenant in the URL.
        project_id: Narrow to one project.
        limit: Page size.
        offset: Entries to skip.
        auth_data: The authenticated principal.

    Returns:
        The page of timeline entries, whether more follow, and the product timeline.

    Raises:
        HTTPException: 404 when ``projectId`` names an unknown project.
    """
    tid = auth_data["tenant_id"]
    if project_id:
        proj = db.get_project_core(project_id, tid)
        if not proj:
            raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")

    rows = db.list_sunset_timeline_entries(tid, project_id, limit=SUNSET_TIMELINE_SCAN_CAP)
    decorated: List[tuple] = []
    for row in rows:
        meta = row.get("metadata")
        t_status, life, norm = sunset_timeline_fields(meta)
        m = coerce_metadata(meta)
        raw_msg = m.get("deprecationMessage") or m.get("message")
        msg: Optional[str] = None
        if isinstance(raw_msg, str) and raw_msg.strip():
            msg = raw_msg.strip()
        succ = m.get("successorRevisionId") or m.get("successor_revision_id")
        succ_str = succ.strip() if isinstance(succ, str) and succ.strip() else None
        warns = warnings_for_revision(
            revision_id=row["id"],
            version_label=row["version_id"],
            role="head",
            metadata=meta,
        )
        sort_date = parse_calendar_date(norm) if norm else None
        decorated.append(
            (
                sort_date or date_cls(9999, 12, 31),
                row,
                t_status,
                life,
                norm,
                msg,
                succ_str,
                warns,
            )
        )

    decorated.sort(
        key=lambda x: (x[0], (x[1].get("project_name") or ""), (x[1].get("version_id") or ""))
    )
    has_more = len(decorated) > offset + limit
    decorated = decorated[offset : offset + limit]

    entries: List[SunsetTimelineEntryOut] = []
    for _, row, t_status, life, norm, msg, succ_str, warns in decorated:
        entries.append(
            SunsetTimelineEntryOut(
                revision_id=row["id"],
                project_id=row["project_id"],
                project_name=row.get("project_name"),
                project_slug=row.get("project_slug"),
                version_line=row["version_id"],
                sunset_date=norm,
                sunset_at=norm,
                timeline_status=t_status,
                lifecycle_phase=life,
                deprecation_message=msg,
                successor_revision_id=succ_str,
                published=bool(row.get("published")),
                deprecation_warnings=warns,
            )
        )

    readiness = _sunset_readiness(tid, auth_data, [(entry.revision_id, entry.project_id) for entry in entries])
    entries = [entry.model_copy(update={"still_used": readiness.get(entry.revision_id)}) for entry in entries]
    return SunsetTimelineResponse(
        entries=entries,
        products=_product_timeline(tid, auth_data, project_id),
        has_more=has_more,
    )


def _product_timeline(tenant_id: str, auth_data: Dict[str, Any], project_id: Optional[str]) -> List[Any]:
    """Deprecated and retired API products and plans for the sunset timeline (APX-1.4, #6101).

    Products are read with ``projects:view``, so a reader without it gets none. A read fault is
    logged and yields none: the version schedule must load either way.

    Args:
        tenant_id: The caller's tenant.
        auth_data: The authenticated principal.
        project_id: Only products that include this project.

    Returns:
        :class:`SunsetTimelineProductEntryOut` entries, soonest retirement first.
    """
    try:
        if not has_permission(db, auth_data, Resource.PROJECTS, Action.VIEW):
            return []
        return product_timeline_entries(tenant_id, project_id)
    except Exception:  # noqa: BLE001 - the schedule must load even when products cannot be read
        logger.warning("sunset timeline: API products could not be read", exc_info=True)
        return []


def _sunset_readiness(
    tenant_id: str, auth_data: Dict[str, Any], revisions: List[tuple]
) -> Dict[str, Any]:
    """Who still calls each timeline row (RDG-5.3, #5788) — never fails the timeline.

    Consumer names are attached only for a reader holding ``consumer_contracts:view``; everyone
    sees the counts. A usage index that cannot be read leaves every row's ``stillUsed`` null.

    Args:
        tenant_id: The tenant.
        auth_data: The caller.
        revisions: ``(revision_id, project_id)`` per row.

    Returns:
        ``{revision_id: SunsetUsage | None}``; empty when the read failed.
    """
    if not revisions:
        return {}
    try:
        visible = bool(has_permission(db, auth_data, Resource.CONSUMER_CONTRACTS, Action.VIEW))
    except Exception:  # noqa: BLE001 - an unreadable grant hides the names; it never fails a read
        visible = False
    try:
        return readiness_for_entries(
            db, tenant_id, revisions, consumers_visible=visible, today=datetime.now(timezone.utc).date()
        )
    except Exception:  # noqa: BLE001 - the schedule must load even when the usage index does not
        logger.warning("sunset timeline: usage readiness could not be read", exc_info=True)
        return {}


@router.get("/{tenant_slug}/{project_id}")
def list_versions(
    tenant_slug: str,
    project_id: str,
    response: Response,
    lifecycle: Optional[str] = Query(
        None,
        description="Filter catalog/history by revision lifecycle tag (#739): stable, beta, deprecated, archived.",
    ),
    q: Optional[str] = Query(
        None,
        description="Search revision note, changelog, full commit message body, and commit author (case-insensitive, #2579).",
    ),
    creator_id: Optional[str] = Query(
        None,
        alias="creatorId",
        description="Filter by creator user id (#2579).",
    ),
    created_after: Optional[datetime] = Query(
        None,
        alias="createdAfter",
        description="Include revisions with created_at on or after this instant (ISO 8601, #2579).",
    ),
    created_before: Optional[datetime] = Query(
        None,
        alias="createdBefore",
        description="Include revisions with created_at on or before this instant (ISO 8601, #2579).",
    ),
    limit: int = limit_query(MAX_PAGE_LIMIT),
    cursor: Optional[str] = cursor_query(),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> List[VersionSchema]:
    """
    List a project's versions, newest first, one page at a time.

    The body is a JSON array. At most ``limit`` versions (200 at most) are returned; the
    ``X-Has-More`` response header says whether more exist and ``X-Next-Cursor`` carries the
    ``cursor`` of the next page (#7196).

    Supports authentication via:
    - JWT token in Authorization header (Bearer token)
    - API key in X-API-Key header

    Args:
        tenant_slug: The tenant slug
        project_id: The project ID
        lifecycle: Only revisions with this lifecycle tag.
        q: Search text over the revision note, changelog and commit message.
        creator_id: Only revisions created by this user.
        created_after: Only revisions created on or after this instant.
        created_before: Only revisions created on or before this instant.
        limit: Page size.
        cursor: Where the page starts (the previous page's ``X-Next-Cursor``).
        response: The outgoing response (paging headers are set on it).
        auth_data: Authentication data (injected by dependency)

    Returns:
        One page of the project's versions.

    Raises:
        HTTPException: 400 for a malformed cursor or lifecycle filter; 404 for an unknown project.
    """
    # Verify project belongs to tenant
    project = db.get_project_core(project_id, auth_data['tenant_id'])
    if not project:
        raise HTTPException(
            status_code=404,
            detail=f"Project not found: {project_id}"
        )

    lc_filter: Optional[str] = None
    if lifecycle is not None and str(lifecycle).strip() != "":
        lc_norm = str(lifecycle).strip().lower()
        if lc_norm not in LIFECYCLE_VALUES:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid lifecycle filter; expected one of: {', '.join(sorted(LIFECYCLE_VALUES))}",
            )
        lc_filter = lc_norm

    mq = (q or "").strip()
    cid = (creator_id or "").strip()

    versions = db.get_versions_for_project(
        project_id,
        auth_data["tenant_id"],
        lifecycle=lc_filter,
        message_q=mq or None,
        creator_id=cid or None,
        created_after=created_after,
        created_before=created_before,
        limit=limit + 1,
        cursor=parse_time_id_cursor(cursor),
    )
    page = page_of(versions, limit, time_id_key())
    set_page_headers(response, page)

    return [_version_schema_response(v, tenant_slug) for v in page.items]


@router.get(
    "/{tenant_slug}/{project_id}/{version_record_id}",
    response_model=None,
    responses={
        200: {
            "model": VersionSchema,
            "description": (
                "Full VersionSchema, or JSON with includeSections/excludeSections (#2591), or JSON with "
                "schemaPullDelta when sinceRevisionId is set (#2592)."
            ),
        }
    },
)
def get_version(
    request: Request,
    response: Response,
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    successor_resolution: Literal["none", "resolve", "redirect"] = Query(
        "none",
        alias="successorResolution",
        description=_SUCCESSOR_RESOLUTION_DESC,
    ),
    audit_successor_resolution: bool = Query(
        False,
        alias="auditSuccessorResolution",
        description="When true, emit version_protection_audit for successor resolution (#749).",
    ),
    include_sections: Optional[str] = Query(
        None,
        alias="includeSections",
        description=(
            "Comma-separated pull payload sections to include (#2591). Always includes id, "
            "project_id, and version_id. Mutually exclusive with excludeSections. "
            "Sections: core, commit, publish, lineage, governance, creator, project, timestamps."
        ),
    ),
    exclude_sections: Optional[str] = Query(
        None,
        alias="excludeSections",
        description=(
            "Comma-separated sections to omit from the pull body (#2591). Core identifiers "
            "cannot be removed. Mutually exclusive with includeSections."
        ),
    ),
    since_revision_id: Optional[str] = Query(
        None,
        alias="sinceRevisionId",
        description=(
            "When set, the JSON body includes schemaPullDelta with changed OpenAPI components.schemas "
            "entities since this revision (#2592). Must be the resolved head revision or an ancestor "
            "in the revision parent graph."
        ),
    ),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
):
    """
    Get a specific version by ID.

    Supports authentication via JWT token or API key.

    Successor resolution (#749): when ``successorResolution`` is ``resolve`` or ``redirect``, follows
    ``metadata.successorRevisionId`` (#748) within the project until a revision has no successor, hits a
    protected branch tip / protected tag target (#504), or errors. Loops return 409 ``SUCCESSOR_CYCLE``.

    Pull payload selection (#2591): ``includeSections`` / ``excludeSections`` reduce JSON size for CI;
    the strong ETag still identifies the revision only (same as full body, #2568).

    Delta pull (#2592): ``sinceRevisionId`` adds ``schemaPullDelta`` (changed schema entities only).

    Content stamp (#7078): the database keeps a per-revision change counter that moves by one for
    every transaction that edits the revision's classes, properties, paths, operations, servers,
    security schemes, component pins or its own content fields; reads never move it. The
    rendered-document cache (#7081) keys documents, and the schema ETag, on (revision, stamp).
    """
    tenant_id = auth_data["tenant_id"]
    pull_actor = get_authenticated_user_id(auth_data)
    version = db.get_version_by_id(version_record_id, tenant_id)

    if not version:
        _workflow_audit_pull(
            tenant_id,
            project_id,
            None,
            "failure",
            pull_actor,
            {
                "reason": "not_found",
                "httpStatus": 404,
                "requestedRevisionId": version_record_id,
            },
        )
        # MFI-31.5: a version that retention pruned answers 410 version-pruned, not 404.
        raise_if_pruned(db, tenant_id, version_record_id, project_id)
        raise HTTPException(
            status_code=404,
            detail=f"Version not found: {version_record_id}",
        )

    if version["project_id"] != project_id:
        _workflow_audit_pull(
            tenant_id,
            project_id,
            str(version["id"]),
            "failure",
            pull_actor,
            {
                "reason": "project_mismatch",
                "httpStatus": 404,
                "requestedProjectId": project_id,
            },
        )
        raise HTTPException(
            status_code=404,
            detail=f"Version not found in project: {project_id}",
        )

    # Validate section params early so we don't record a 200 audit that becomes a 400 (#2591).
    try:
        resolve_pull_sections(include_sections, exclude_sections)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    since_q = _optional_since_revision_query(since_revision_id)
    if_none_match = request.headers.get("if-none-match")

    if successor_resolution == "none":
        etag_id = str(version["id"])
        since_row_none = (
            _validated_since_row_for_schema_pull_delta(
                since_q,
                head_revision_id=etag_id,
                project_id=project_id,
                tenant_id=tenant_id,
            )
            if since_q
            else None
        )
        if _if_none_match_matches_revision(etag_id, if_none_match):
            _workflow_audit_pull(
                tenant_id,
                project_id,
                etag_id,
                "success",
                pull_actor,
                {"httpStatus": 304},
            )
            return _not_modified_revision_response(revision_id=etag_id)
        _workflow_audit_pull(
            tenant_id,
            project_id,
            etag_id,
            "success",
            pull_actor,
            {"httpStatus": 200},
        )
        delta_none = (
            _schema_pull_delta_for_head(
                since_q,
                tenant_slug=tenant_slug,
                tenant_id=tenant_id,
                project_id=project_id,
                head_row=version,
                since_row=since_row_none,
            )
            if since_q
            else None
        )
        return _version_pull_http_response(
            version,
            tenant_slug=tenant_slug,
            include_sections=include_sections,
            exclude_sections=exclude_sections,
            response=response,
            etag_revision_id=etag_id,
            schema_pull_delta=delta_none,
        )

    final_id, hops, status, missing_id = db.resolve_successor_revision_chain(
        version_record_id,
        auth_data["tenant_id"],
        project_id,
    )

    if status == "cycle":
        raise HTTPException(
            status_code=409,
            detail={
                "code": "SUCCESSOR_CYCLE",
                "message": "Successor chain contains a cycle",
                "chain": hops,
            },
        )

    if status == "max_hops_exceeded":
        raise HTTPException(
            status_code=409,
            detail={
                "code": "SUCCESSOR_MAX_HOPS_EXCEEDED",
                "message": "Successor chain exceeds maximum allowed hops",
                "chain": hops,
            },
        )

    if status == "project_mismatch":
        raise HTTPException(
            status_code=409,
            detail={
                "code": "SUCCESSOR_PROJECT_MISMATCH",
                "message": "Successor revision is not in this project",
            },
        )

    final_row = db.get_version_by_id(final_id, auth_data["tenant_id"])
    if not final_row:
        raise HTTPException(
            status_code=404,
            detail=f"Version not found: {final_id}",
        )

    _audit_resolution = bool(
        hops or status not in ("none", "resolved")
    )
    if audit_successor_resolution and successor_resolution != "none" and _audit_resolution:
        uid = get_authenticated_user_id(auth_data)
        db.insert_version_protection_audit(
            auth_data["tenant_id"],
            project_id,
            uid,
            "version.successor_resolution",
            "version",
            final_id,
            "allowed",
            {
                "fromRevisionId": version_record_id,
                "mode": successor_resolution,
                "chain": hops,
                "status": status,
            },
        )

    if successor_resolution == "redirect":
        if final_id == version_record_id:
            etag_id = str(version["id"])
            since_row_redir = (
                _validated_since_row_for_schema_pull_delta(
                    since_q,
                    head_revision_id=etag_id,
                    project_id=project_id,
                    tenant_id=tenant_id,
                )
                if since_q
                else None
            )
            if _if_none_match_matches_revision(etag_id, if_none_match):
                return _not_modified_revision_response(revision_id=etag_id)
            delta_redir_same = (
                _schema_pull_delta_for_head(
                    since_q,
                    tenant_slug=tenant_slug,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    head_row=version,
                    since_row=since_row_redir,
                )
                if since_q
                else None
            )
            return _version_pull_http_response(
                version,
                tenant_slug=tenant_slug,
                include_sections=include_sections,
                exclude_sections=exclude_sections,
                response=response,
                etag_revision_id=etag_id,
                schema_pull_delta=delta_redir_same,
            )
        base = request.url.path.rstrip("/").rsplit("/", 1)[0]
        return _redirect_successor_resolution_none(request, new_path=f"{base}/{final_id}")

    succ_headers = _successor_resolution_headers(
        requested_id=version_record_id,
        final_id=final_id,
        hops=hops,
        status=status,
        missing_id=missing_id,
    )
    since_row_resolve = (
        _validated_since_row_for_schema_pull_delta(
            since_q,
            head_revision_id=final_id,
            project_id=project_id,
            tenant_id=tenant_id,
        )
        if since_q
        else None
    )
    if _if_none_match_matches_revision(final_id, if_none_match):
        return _not_modified_revision_response(revision_id=final_id, extra_headers=succ_headers)
    for k, v in succ_headers.items():
        response.headers[k] = v
    delta_resolve = (
        _schema_pull_delta_for_head(
            since_q,
            tenant_slug=tenant_slug,
            tenant_id=tenant_id,
            project_id=project_id,
            head_row=final_row,
            since_row=since_row_resolve,
        )
        if since_q
        else None
    )
    return _version_pull_http_response(
        final_row,
        tenant_slug=tenant_slug,
        include_sections=include_sections,
        exclude_sections=exclude_sections,
        response=response,
        etag_revision_id=final_id,
        schema_pull_delta=delta_resolve,
    )


@router.get(
    "/{tenant_slug}/{project_id}/by-version/{version_id}",
    response_model=None,
    responses={
        200: {
            "model": VersionSchema,
            "description": (
                "Full VersionSchema, or JSON with includeSections/excludeSections (#2591), or JSON with "
                "schemaPullDelta when sinceRevisionId is set (#2592)."
            ),
        }
    },
)
def get_version_by_version_id(
    request: Request,
    response: Response,
    tenant_slug: str,
    project_id: str,
    version_id: str,
    successor_resolution: Literal["none", "resolve", "redirect"] = Query(
        "none",
        alias="successorResolution",
        description=_SUCCESSOR_RESOLUTION_DESC,
    ),
    audit_successor_resolution: bool = Query(
        False,
        alias="auditSuccessorResolution",
        description="When true, emit version_protection_audit for successor resolution (#749).",
    ),
    include_sections: Optional[str] = Query(
        None,
        alias="includeSections",
        description=(
            "Comma-separated pull payload sections to include (#2591). Always includes id, "
            "project_id, and version_id. Mutually exclusive with excludeSections. "
            "Sections: core, commit, publish, lineage, governance, creator, project, timestamps."
        ),
    ),
    exclude_sections: Optional[str] = Query(
        None,
        alias="excludeSections",
        description=(
            "Comma-separated sections to omit from the pull body (#2591). Core identifiers "
            "cannot be removed. Mutually exclusive with includeSections."
        ),
    ),
    since_revision_id: Optional[str] = Query(
        None,
        alias="sinceRevisionId",
        description=(
            "When set, the JSON body includes schemaPullDelta with changed OpenAPI components.schemas "
            "entities since this revision (#2592). Must be the resolved head revision or an ancestor "
            "in the revision parent graph."
        ),
    ),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
):
    """
    Get a specific version by version ID string (e.g., '1.0.0').

    Supports authentication via JWT token or API key.
    Successor resolution (#749) matches ``GET .../{version_record_id}``.
    Pull payload selection (#2591) matches ``GET .../{version_record_id}``.
    Delta pull (#2592) matches ``GET .../{version_record_id}``.
    """
    tenant_id = auth_data["tenant_id"]
    pull_actor = get_authenticated_user_id(auth_data)
    version = db.get_version_by_version_id(project_id, version_id, tenant_id)

    if not version:
        _workflow_audit_pull(
            tenant_id,
            project_id,
            None,
            "failure",
            pull_actor,
            {
                "reason": "not_found",
                "httpStatus": 404,
                "requestedVersionLine": version_id,
            },
        )
        raise HTTPException(
            status_code=404,
            detail=f"Version '{version_id}' not found in project",
        )

    version_record_id = str(version["id"])

    # Validate section params early so we don't record a 200 audit that becomes a 400 (#2591).
    try:
        resolve_pull_sections(include_sections, exclude_sections)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    since_q = _optional_since_revision_query(since_revision_id)
    if_none_match = request.headers.get("if-none-match")

    if successor_resolution == "none":
        etag_id = str(version["id"])
        since_row_bv_none = (
            _validated_since_row_for_schema_pull_delta(
                since_q,
                head_revision_id=etag_id,
                project_id=project_id,
                tenant_id=tenant_id,
            )
            if since_q
            else None
        )
        if _if_none_match_matches_revision(etag_id, if_none_match):
            _workflow_audit_pull(
                tenant_id,
                project_id,
                etag_id,
                "success",
                pull_actor,
                {"httpStatus": 304, "byVersionLine": True},
            )
            return _not_modified_revision_response(revision_id=etag_id)
        _workflow_audit_pull(
            tenant_id,
            project_id,
            etag_id,
            "success",
            pull_actor,
            {"httpStatus": 200, "byVersionLine": True},
        )
        delta_bv_none = (
            _schema_pull_delta_for_head(
                since_q,
                tenant_slug=tenant_slug,
                tenant_id=tenant_id,
                project_id=project_id,
                head_row=version,
                since_row=since_row_bv_none,
            )
            if since_q
            else None
        )
        return _version_pull_http_response(
            version,
            tenant_slug=tenant_slug,
            include_sections=include_sections,
            exclude_sections=exclude_sections,
            response=response,
            etag_revision_id=etag_id,
            schema_pull_delta=delta_bv_none,
        )

    final_id, hops, status, missing_id = db.resolve_successor_revision_chain(
        version_record_id,
        auth_data["tenant_id"],
        project_id,
    )

    if status == "cycle":
        raise HTTPException(
            status_code=409,
            detail={
                "code": "SUCCESSOR_CYCLE",
                "message": "Successor chain contains a cycle",
                "chain": hops,
            },
        )

    if status == "max_hops_exceeded":
        raise HTTPException(
            status_code=409,
            detail={
                "code": "SUCCESSOR_MAX_HOPS_EXCEEDED",
                "message": "Successor chain exceeds maximum allowed hops",
                "chain": hops,
            },
        )

    if status == "project_mismatch":
        raise HTTPException(
            status_code=409,
            detail={
                "code": "SUCCESSOR_PROJECT_MISMATCH",
                "message": "Successor revision is not in this project",
            },
        )

    final_row = db.get_version_by_id(final_id, auth_data["tenant_id"])
    if not final_row:
        raise HTTPException(
            status_code=404,
            detail=f"Version not found: {final_id}",
        )

    _audit_resolution = bool(
        hops or status not in ("none", "resolved")
    )
    if audit_successor_resolution and successor_resolution != "none" and _audit_resolution:
        uid = get_authenticated_user_id(auth_data)
        db.insert_version_protection_audit(
            auth_data["tenant_id"],
            project_id,
            uid,
            "version.successor_resolution",
            "version",
            final_id,
            "allowed",
            {
                "fromRevisionId": version_record_id,
                "mode": successor_resolution,
                "chain": hops,
                "status": status,
            },
        )

    if successor_resolution == "redirect":
        if final_id == version_record_id:
            etag_id = str(version["id"])
            since_row_bv_redir = (
                _validated_since_row_for_schema_pull_delta(
                    since_q,
                    head_revision_id=etag_id,
                    project_id=project_id,
                    tenant_id=tenant_id,
                )
                if since_q
                else None
            )
            if _if_none_match_matches_revision(etag_id, if_none_match):
                return _not_modified_revision_response(revision_id=etag_id)
            delta_bv_redir = (
                _schema_pull_delta_for_head(
                    since_q,
                    tenant_slug=tenant_slug,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    head_row=version,
                    since_row=since_row_bv_redir,
                )
                if since_q
                else None
            )
            return _version_pull_http_response(
                version,
                tenant_slug=tenant_slug,
                include_sections=include_sections,
                exclude_sections=exclude_sections,
                response=response,
                etag_revision_id=etag_id,
                schema_pull_delta=delta_bv_redir,
            )
        base = request.url.path.rstrip("/").rsplit("/", 1)[0]
        return _redirect_successor_resolution_none(
            request,
            new_path=f"{base}/{final_row['version_id']}",
        )

    succ_headers = _successor_resolution_headers(
        requested_id=version_record_id,
        final_id=final_id,
        hops=hops,
        status=status,
        missing_id=missing_id,
    )
    since_row_bv_resolve = (
        _validated_since_row_for_schema_pull_delta(
            since_q,
            head_revision_id=final_id,
            project_id=project_id,
            tenant_id=tenant_id,
        )
        if since_q
        else None
    )
    if _if_none_match_matches_revision(final_id, if_none_match):
        return _not_modified_revision_response(revision_id=final_id, extra_headers=succ_headers)
    for k, v in succ_headers.items():
        response.headers[k] = v
    delta_bv_resolve = (
        _schema_pull_delta_for_head(
            since_q,
            tenant_slug=tenant_slug,
            tenant_id=tenant_id,
            project_id=project_id,
            head_row=final_row,
            since_row=since_row_bv_resolve,
        )
        if since_q
        else None
    )
    return _version_pull_http_response(
        final_row,
        tenant_slug=tenant_slug,
        include_sections=include_sections,
        exclude_sections=exclude_sections,
        response=response,
        etag_revision_id=final_id,
        schema_pull_delta=delta_bv_resolve,
    )


@router.post("/{tenant_slug}/{project_id}")
def create_version(
    tenant_slug: str,
    project_id: str,
    request: VersionCreateRequest,
    background_tasks: BackgroundTasks,
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> VersionSchema:
    """
    Create a new version (push).

    Supports authentication via JWT token or API key.
    When using JWT, the creator_id field will be set to the authenticated user.

    **Optimistic locking (#2566):** ``baseRevisionId`` is required. It must match the server head
    (branch tip, or latest revision when there are no branches) before this push. If another client
    advanced the head, the API returns **409** with ``code: STALE_HEAD`` and ``currentHead`` metadata.

    If version_id is not provided, it will be auto-generated by bumping the latest version.
    Use bump_strategy='minor' for minor version bump, or 'patch' (default) for patch bump.

    If source_version_id is provided, classes will be copied from that version. With
    `copyPaths: true` its paths are copied too (#771); `copyPaths` without
    source_version_id is a 422.

    A push is a *version change*, so the new revision's quality/lint score is captured onto its
    record after the response is sent (#5259) — the versions list then renders the badge from
    the stored score instead of linting on read.

    Args:
        tenant_slug: The tenant slug
        project_id: The project ID
        request: Version creation data
        background_tasks: FastAPI background tasks (post-response lint capture)
        auth_data: Authentication data (injected by dependency)

    Returns:
        The created version
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.CREATE)
    tenant_id = auth_data["tenant_id"]
    push_actor = get_authenticated_user_id(auth_data)
    # Verify project belongs to tenant
    project = db.get_project_by_id(project_id, tenant_id)
    if not project:
        _workflow_audit_push(
            tenant_id,
            project_id,
            None,
            "failure",
            push_actor,
            {"reason": "project_not_found", "httpStatus": 404},
        )
        raise HTTPException(
            status_code=404,
            detail=f"Project not found: {project_id}"
        )

    # Determine version_id
    version_id = request.version_id
    if not version_id or not version_id.strip():
        # Auto-generate by bumping latest version
        latest_version = db.get_latest_version_for_project(project_id, tenant_id)
        if latest_version:
            if request.bump_strategy == 'minor':
                version_id = bump_minor_version(latest_version)
            else:
                version_id = bump_patch_version(latest_version)
        else:
            version_id = '0.1.0'
    else:
        version_id = version_id.strip()

    # Validate semantic versioning format
    if not parse_semantic_version(version_id):
        _workflow_audit_push(
            tenant_id,
            project_id,
            None,
            "failure",
            push_actor,
            {
                "reason": "invalid_semver",
                "httpStatus": 400,
                "versionLine": version_id,
            },
        )
        raise HTTPException(
            status_code=400,
            detail="Version ID must follow semantic versioning format (e.g., 1.0.0)"
        )

    try:
        creator_id = get_authenticated_user_id(auth_data)
        if creator_id is None:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Cannot resolve creator user for this tenant (versions.creator_id is required). "
                    "With API keys: apply DB migration 20260509-220000.sql, create a new key from the UI "
                    "(stores created_by_user_id), or ensure the tenant has at least one member."
                ),
            )

        limits = effective_commit_policy(tenant_id, project.get("metadata"))
        try:
            enforce_max_commit_payload(request, limits)
            sm, cl = validate_version_notes(
                request.short_message,
                request.changelog,
                limits,
                require_short_message=limits.require_short_message,
            )
        except CommitPolicyViolation as pe:
            he = commit_policy_http_exception(pe)
            _workflow_audit_push(
                tenant_id,
                project_id,
                None,
                "failure",
                creator_id,
                {"httpStatus": he.status_code, "detail": he.detail},
            )
            raise he from pe

        # Validate and normalize commit metadata before DB call so 400s surface correctly
        commit_author = _optional_commit_metadata_str(
            request.author, field_name="author", max_length=_AUTHOR_OR_REF_MAX_CHARS
        )
        commit_message = _optional_commit_metadata_str(request.message, field_name="message")
        commit_external_ref = _optional_commit_metadata_str(
            request.external_ref, field_name="externalRef", max_length=_AUTHOR_OR_REF_MAX_CHARS
        )

        base = (request.base_revision_id or "").strip()
        try:
            expected_tip, branch_row = _resolve_expected_push_head(
                project_id, tenant_id, request.branch_name
            )
        except HTTPException as he:
            _workflow_audit_push(
                tenant_id,
                project_id,
                None,
                "failure",
                creator_id,
                {"httpStatus": he.status_code, "detail": he.detail},
            )
            raise

        if expected_tip is None:
            if base:
                _workflow_audit_push(
                    tenant_id,
                    project_id,
                    None,
                    "failure",
                    creator_id,
                    {
                        "reason": "invalid_base",
                        "httpStatus": 400,
                        "detail": {
                            "message": "baseRevisionId must be empty when there is no current revision",
                            "code": "INVALID_BASE",
                        },
                    },
                )
                raise HTTPException(
                    status_code=400,
                    detail={
                        "message": "baseRevisionId must be empty when there is no current revision",
                        "code": "INVALID_BASE",
                    },
                )
            parent_version_id: Optional[str] = None
        else:
            if base != expected_tip:
                stale_detail = _push_stale_head_detail(
                    tenant_id=tenant_id, head_revision_id=expected_tip
                )
                _workflow_audit_push(
                    tenant_id,
                    project_id,
                    expected_tip,
                    "failure",
                    creator_id,
                    {"httpStatus": 409, "detail": stale_detail},
                )
                raise HTTPException(
                    status_code=409,
                    detail=stale_detail,
                )
            parent_version_id = expected_tip

        if branch_row is not None and effective_require_merge_path(
            project_metadata=project.get("metadata"),
            branch_row=branch_row,
        ):
            uid_push = creator_id
            if not uid_push or not db.is_user_tenant_admin(tenant_id, uid_push):
                bn = str(branch_row.get("name") or "")
                merge_detail: Dict[str, Any] = {
                    "message": (
                        "Direct push is not allowed for this branch; use the merge workflow "
                        "to advance the branch tip."
                    ),
                    "code": "MERGE_PATH_REQUIRED",
                    "reason": "merge_path_required",
                    "branchName": bn or None,
                }
                _workflow_audit_push(
                    tenant_id,
                    project_id,
                    str(branch_row.get("tip_version_id")) if branch_row.get("tip_version_id") else None,
                    "failure",
                    creator_id,
                    {"httpStatus": 403, "detail": merge_detail},
                )
                raise HTTPException(status_code=403, detail=merge_detail)

        _push_guard_published_immutable(
            tenant_id=tenant_id,
            project_id=project_id,
            parent_version_id=parent_version_id,
            creator_id=creator_id,
            override=bool(request.override_published_immutability),
            override_reason=request.override_reason,
        )

        copy_source_id: Optional[str] = None
        copy_warning: Optional[str] = None
        if request.copy_paths and not (request.source_version_id or "").strip():
            raise HTTPException(
                status_code=422,
                detail=(
                    "copyPaths requires source_version_id: paths are copied together with "
                    "the classes they reference."
                ),
            )
        if request.source_version_id and request.source_version_id.strip():
            copy_source_id = request.source_version_id.strip()
            source_version = db.get_version_core(copy_source_id, tenant_id)
            if not source_version:
                copy_warning = f"Source version not found: {copy_source_id}"
                copy_source_id = None

        try:
            version, copied_count = db.create_version_push_transaction(
                project_id=project_id,
                tenant_id=tenant_id,
                creator_id=creator_id,
                version_id=version_id,
                description=sm,
                change_log=cl,
                commit_author=commit_author,
                commit_message=commit_message,
                external_ref=commit_external_ref,
                parent_version_id=parent_version_id,
                source_version_id=copy_source_id,
                branch_row=branch_row,
                client_base_revision_id=base,
                source_commit_sha=_optional_commit_metadata_str(
                    request.source_commit_sha,
                    field_name="sourceCommitSha",
                    max_length=_AUTHOR_OR_REF_MAX_CHARS,
                ),
                source_committed_at=request.source_committed_at,
                copy_paths=bool(request.copy_paths),
            )
        except StaleHeadPushError as sh:
            stale_detail = _push_stale_head_detail(
                tenant_id=tenant_id, head_revision_id=sh.current_tip_revision_id
            )
            _workflow_audit_push(
                tenant_id,
                project_id,
                sh.current_tip_revision_id,
                "failure",
                creator_id,
                {"httpStatus": 409, "detail": stale_detail},
            )
            raise HTTPException(
                status_code=409,
                detail=stale_detail,
            ) from sh
        except BranchNotFoundError as bnf:
            _workflow_audit_push(
                tenant_id,
                project_id,
                None,
                "failure",
                creator_id,
                {
                    "httpStatus": 404,
                    "reason": "branch_not_found",
                    "branchId": bnf.branch_id,
                },
            )
            raise HTTPException(
                status_code=404,
                detail=f"Branch not found or inaccessible: {bnf.branch_id}",
            ) from bnf

        detail_ok: Dict[str, Any] = {
            "versionLine": version.get("version_id"),
            "branchName": (request.branch_name or "").strip() or None,
        }
        if copied_count > 0:
            detail_ok["copiedClasses"] = copied_count
        if version.get("copied_paths"):
            detail_ok["copiedPaths"] = version["copied_paths"]
        if copy_warning:
            detail_ok["copyWarning"] = copy_warning
        _workflow_audit_push(
            tenant_id,
            project_id,
            str(version["id"]),
            "success",
            creator_id,
            detail_ok,
        )

        if parent_version_id:
            try:
                pver = db.get_version_by_id(parent_version_id, tenant_id)
                if pver:
                    push_spec_base = openapi_for_revision(pver, tenant_slug, tenant_id)
                    push_spec_head = openapi_for_revision(version, tenant_slug, tenant_id)
                    push_cr = CompatibilityCheckEngine.run(
                        push_spec_base, push_spec_head, CompatibilityRules()
                    )
                    try:
                        db.insert_workflow_audit(
                            tenant_id,
                            project_id,
                            str(version["id"]),
                            "schema.compatibility",
                            "success",
                            creator_id,
                            compat_audit_detail(
                                pipeline="version.push",
                                base_revision_id=parent_version_id,
                                head_revision_id=str(version["id"]),
                                result=push_cr,
                            ),
                        )
                    except Exception:
                        pass
            except Exception:
                logger.warning(
                    "post-push compatibility audit failed for revision %s",
                    str(version.get("id")),
                    exc_info=True,
                )

        # #5259: lint on version change — capture the stored score for the new revision once
        # the response is sent (best-effort; never delays or fails the push).
        background_tasks.add_task(
            capture_version_quality_score, tenant_slug, tenant_id, str(version["id"])
        )

        response_data = {**version}
        if copy_warning:
            response_data["copy_warning"] = copy_warning
        elif copied_count > 0:
            response_data["copied_classes"] = copied_count

        return VersionSchema(**response_data)
    except HTTPException:
        raise
    except Exception as e:
        # Check for unique constraint violation
        if "unique constraint" in str(e).lower() or "23505" in str(e):
            _workflow_audit_push(
                tenant_id,
                project_id,
                None,
                "failure",
                push_actor,
                {
                    "httpStatus": 409,
                    "reason": "duplicate_version_line",
                    "versionLine": version_id,
                    "message": f"A version with ID '{version_id}' already exists in this project",
                },
            )
            raise HTTPException(
                status_code=409,
                detail=f"A version with ID '{version_id}' already exists in this project"
            )
        _workflow_audit_push(
            tenant_id,
            project_id,
            None,
            "failure",
            push_actor,
            {"httpStatus": 500, "reason": "unexpected_error", "message": str(e)},
        )
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{tenant_slug}/{project_id}/fork")
def fork_version_from_revision(
    tenant_slug: str,
    project_id: str,
    request: VersionForkRequest,
    background_tasks: BackgroundTasks,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> VersionSchema:
    """
    Fork a schema version line into this project from a source revision in another project (sandbox / provenance).

    Not the same as a named branch within one project (#500): fork is cross-project isolation with recorded lineage.
    The forked revision's quality/lint score is captured after the response is sent (#5259).

    Copies the source revision's classes and their properties (not its paths). A ``versionId``
    the target project already has is ``409`` with ``detail.code`` ``version_exists`` (#3211).
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.CREATE)
    target_project = db.get_project_by_id(project_id, auth_data["tenant_id"])
    if not target_project:
        raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")

    src_id = (request.source_revision_id or "").strip()
    if not src_id:
        raise HTTPException(status_code=400, detail="sourceRevisionId is required")

    version_id = (request.version_id or "").strip() if request.version_id else ""
    if not version_id:
        latest_version = db.get_latest_version_for_project(project_id, auth_data["tenant_id"])
        if latest_version:
            if request.bump_strategy == "minor":
                version_id = bump_minor_version(latest_version)
            else:
                version_id = bump_patch_version(latest_version)
        else:
            version_id = "0.1.0"
    else:
        version_id = version_id.strip()

    if not parse_semantic_version(version_id):
        raise HTTPException(
            status_code=400,
            detail="Version ID must follow semantic versioning format (e.g., 1.0.0)",
        )

    creator_id = get_authenticated_user_id(auth_data)
    if not creator_id:
        raise HTTPException(status_code=403, detail="Forking requires user authentication (JWT token)")

    limits = effective_commit_policy(auth_data["tenant_id"], target_project.get("metadata"))
    try:
        enforce_max_commit_payload(request, limits)
        sm, cl = validate_version_notes(
            request.short_message,
            request.changelog,
            limits,
            require_short_message=limits.require_short_message,
        )
    except CommitPolicyViolation as pe:
        raise commit_policy_http_exception(pe) from pe

    upstream_opt = (request.upstream_project_id or "").strip() or None

    result = db.create_forked_version(
        target_project_id=project_id,
        tenant_id=auth_data["tenant_id"],
        creator_id=creator_id,
        version_id=version_id,
        description=sm,
        change_log=cl,
        source_revision_id=src_id,
        upstream_project_id=upstream_opt,
        commit_author=_optional_commit_metadata_str(
            request.author, field_name="author", max_length=_AUTHOR_OR_REF_MAX_CHARS
        ),
        commit_message=_optional_commit_metadata_str(request.message, field_name="message"),
        external_ref=_optional_commit_metadata_str(
            request.external_ref, field_name="externalRef", max_length=_AUTHOR_OR_REF_MAX_CHARS
        ),
    )

    if not result.get("success"):
        err = result.get("error", "Fork failed")
        if "versions_project_id_version_id_key" in err or "duplicate key" in err:
            # The target project already has this version label (the unique key on
            # (project_id, version_id)) — a conflict, not a malformed request (#3211).
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "version_exists",
                    "message": f"Version {version_id} already exists in this project.",
                    "version_id": version_id,
                },
            )
        if "different target project" in err or "Branch from here" in err:
            raise HTTPException(status_code=400, detail=err)
        if "not found" in err.lower():
            raise HTTPException(status_code=404, detail=err)
        raise HTTPException(status_code=400, detail=err)

    version = result["version"]
    # #5259: a fork is a version change — capture the stored score once the response is sent.
    background_tasks.add_task(
        capture_version_quality_score, tenant_slug, auth_data["tenant_id"], str(version["id"])
    )
    return VersionSchema(**version)


@router.put("/{tenant_slug}/{project_id}/{version_record_id}")
def update_version(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    request: VersionUpdateRequest,
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> VersionSchema:
    """
    Update an existing version.

    Supports authentication via JWT token or API key.
    Published versions cannot be updated (they are frozen).

    Args:
        tenant_slug: The tenant slug
        project_id: The project ID
        version_record_id: The version record ID
        request: Version update data
        auth_data: Authentication data (injected by dependency)

    Returns:
        The updated version
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.EDIT)
    # Check if version exists
    existing = db.get_version_by_id(version_record_id, auth_data['tenant_id'])
    if not existing:
        raise HTTPException(
            status_code=404,
            detail=f"Version not found: {version_record_id}"
        )

    # Verify version belongs to the specified project
    if existing['project_id'] != project_id:
        raise HTTPException(
            status_code=404,
            detail=f"Version not found in project: {project_id}"
        )

    try:
        proj_row = db.get_project_by_id(project_id, auth_data["tenant_id"])
        limits = effective_commit_policy(auth_data["tenant_id"], proj_row.get("metadata") if proj_row else None)
        try:
            enforce_max_commit_payload(request, limits)
        except CommitPolicyViolation as pe:
            raise commit_policy_http_exception(pe) from pe

        existing_lc = effective_lifecycle(existing.get("metadata"))
        tenant_id = auth_data["tenant_id"]
        uid_session = get_authenticated_user_id(auth_data)
        tenant_admin = bool(uid_session and db.is_user_tenant_admin(tenant_id, uid_session))

        if existing_lc == LIFECYCLE_ARCHIVED:
            if not tenant_admin:
                raise HTTPException(
                    status_code=403,
                    detail="Archived revisions are read-only (#739). Tenant admins may update lifecycle or revision lock only.",
                )
            if request.enabled is not None and request.enabled != existing.get("enabled"):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot change enabled on an archived revision.",
                )
            note_keys_block = {"short_message", "changelog"}
            if request.model_fields_set & note_keys_block:
                raise HTTPException(
                    status_code=403,
                    detail="Cannot edit version notes on an archived revision.",
                )

        updates: Dict[str, Any] = {}
        if request.enabled is not None:
            updates["enabled"] = request.enabled

        if "revision_locked" in request.model_fields_set:
            uid_lock = get_authenticated_user_id(auth_data)
            if not uid_lock or not db.is_user_tenant_admin(auth_data["tenant_id"], uid_lock):
                raise HTTPException(
                    status_code=403,
                    detail="Only tenant administrators can lock or unlock revisions",
                )
            updates["revision_locked"] = bool(request.revision_locked)

        note_keys = {"short_message", "changelog"}
        if request.model_fields_set & note_keys:
            merged_sm = existing.get("description")
            merged_cl = existing.get("change_log")
            if "short_message" in request.model_fields_set:
                merged_sm = request.short_message
            if "changelog" in request.model_fields_set:
                merged_cl = request.changelog
            try:
                merged_sm, merged_cl = validate_version_notes(
                    merged_sm,
                    merged_cl,
                    limits,
                    require_short_message=limits.require_short_message,
                )
            except CommitPolicyViolation as pe:
                raise commit_policy_http_exception(pe) from pe
            if "short_message" in request.model_fields_set:
                updates["description"] = merged_sm
            if "changelog" in request.model_fields_set:
                updates["change_log"] = merged_cl

        if "metadata" in request.model_fields_set and request.metadata is not None:
            if existing.get("published"):
                uid_meta = get_authenticated_user_id(auth_data)
                if not uid_meta or not db.is_user_tenant_admin(
                    auth_data["tenant_id"], uid_meta
                ):
                    raise HTTPException(
                        status_code=403,
                        detail="Only tenant administrators can update revision metadata on published versions",
                    )
            updates["metadata"] = request.metadata

        # Update version
        version = db.update_version(
            version_record_id,
            auth_data["tenant_id"],
            updates,
            lifecycle_admin=tenant_admin,
        )

        if not version:
            raise HTTPException(
                status_code=404,
                detail=f"Version not found: {version_record_id}"
            )

        if "revision_locked" in request.model_fields_set:
            uid_audit = get_authenticated_user_id(auth_data)
            db.insert_version_protection_audit(
                auth_data["tenant_id"],
                existing.get("project_id"),
                uid_audit,
                "version.revision_lock",
                "version",
                version_record_id,
                "policy_change",
                {"revision_locked": bool(request.revision_locked)},
            )

        return VersionSchema(**version)
    except HTTPException:
        raise
    except CommitPolicyViolation as pe:
        raise commit_policy_http_exception(pe) from pe
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve)) from ve
    except Exception as e:
        if "published" in str(e).lower() and "frozen" in str(e).lower():
            raise HTTPException(
                status_code=403,
                detail="Cannot edit a published version. Published versions are frozen."
            )
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{tenant_slug}/{project_id}/{version_record_id}/publish")
def publish_version(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    background_tasks: BackgroundTasks,
    request: VersionPublishRequest = Body(default_factory=VersionPublishRequest),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> VersionSchema:
    """
    Publish a version.

    Only the version creator or a tenant administrator can publish a version.
    Published versions are frozen and cannot be modified.

    Args:
        tenant_slug: The tenant slug
        project_id: The project ID
        version_record_id: The version record ID
        request: Optional publish options (visibility)
        auth_data: Authentication data (injected by dependency)

    Returns:
        The published version
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.PUBLISH)
    # Check if version exists
    existing = db.get_version_by_id(version_record_id, auth_data['tenant_id'])
    if not existing:
        raise HTTPException(
            status_code=404,
            detail=f"Version not found: {version_record_id}"
        )

    # Verify version belongs to the specified project
    if existing['project_id'] != project_id:
        raise HTTPException(
            status_code=404,
            detail=f"Version not found in project: {project_id}"
        )

    if existing.get('published'):
        raise HTTPException(
            status_code=400,
            detail="Version is already published"
        )

    proj_pub = db.get_project_by_id(project_id, auth_data["tenant_id"])

    # Non-publishable enforcement (MFI-23.8, #4017): a catalog item is the `publishable = false`
    # slice of projects (MFI-23.1) — an OpenAPI-worthy *non*-OpenAPI import that may be incomplete
    # and is therefore never a publish candidate. The "no publish" rule is enforced here in REST,
    # not merely hidden in the UI, so a direct API call against a catalog item is refused with a
    # message pointing at the only supported path to a publishable artifact: the convert-to-OpenAPI
    # flow (MFI-EPIC-22), which mints a *new* publishable Project rather than promoting this one.
    # Only an explicit `publishable = false` blocks; a missing/None/True flag publishes as before.
    if proj_pub is not None and proj_pub.get("publishable") is False:
        raise HTTPException(
            status_code=409,
            detail=(
                "This is a catalog item (a non-OpenAPI import) and cannot be published — catalog "
                "items are not publish candidates because they may be incomplete. Use the "
                "convert-to-OpenAPI flow to mint a publishable OpenAPI project from this source, "
                "then publish that project."
            ),
        )

    # Get user_id from auth data
    user_id = get_authenticated_user_id(auth_data)
    if not user_id:
        raise HTTPException(
            status_code=403,
            detail="Publishing requires user authentication (JWT token)"
        )

    visibility = request.visibility if request.visibility is not None else "private"
    if visibility not in ("public", "private"):
        visibility = "private"

    limits = effective_commit_policy(auth_data["tenant_id"], proj_pub.get("metadata") if proj_pub else None)
    try:
        enforce_max_commit_payload(request, limits)
        merged_sm = existing.get("description")
        merged_cl = existing.get("change_log")
        note_keys = {"short_message", "changelog"}
        if request.model_fields_set & note_keys:
            if "short_message" in request.model_fields_set:
                merged_sm = request.short_message
            if "changelog" in request.model_fields_set:
                merged_cl = request.changelog
        merged_sm, merged_cl = validate_version_notes(
            merged_sm,
            merged_cl,
            limits,
            require_short_message=limits.require_short_message,
        )
    except CommitPolicyViolation as pe:
        raise commit_policy_http_exception(pe) from pe

    pub_immutable = (
        request.published_immutable
        if request.published_immutable is not None
        else True
    )

    if request.change_report_baseline_mode == "manual" and request.change_report_baseline_revision_id:
        validate_manual_baseline_revision(
            auth_data["tenant_id"],
            project_id,
            version_record_id,
            request.change_report_baseline_revision_id,
        )

    precheck = enforce_publish_prechecks(
        tenant_slug=tenant_slug,
        tenant_id=auth_data["tenant_id"],
        project_id=project_id,
        existing=existing,
        request=request,
        pacts_permitted=has_permission(db, auth_data, Resource.PACTS, Action.VIEW),
        contracts_permitted=has_permission(db, auth_data, Resource.CONTRACTS, Action.VIEW),
        consumers_permitted=has_permission(db, auth_data, Resource.CONSUMER_CONTRACTS, Action.VIEW),
    )
    contract_tests_gate = precheck.contract_tests_gate
    if bool(request.skip_publish_checks):
        # SCT-7.1 (#7412): a forced publish skips the prechecks, so what it goes past is judged here —
        # before the publish, while the version is still the draft its contract runs checked.
        forced_past = assess_contract_tests_gate(
            database=db,
            tenant_id=auth_data["tenant_id"],
            project_id=project_id,
            version=existing,
            permitted=has_permission(db, auth_data, Resource.CONTRACTS, Action.VIEW),
        )
        reference_runs(db, auth_data["tenant_id"], forced_past.run_ids)
        contract_tests_gate = forced_past.as_payload()

    version = db.publish_version(
        version_record_id,
        auth_data["tenant_id"],
        user_id,
        visibility,
        description=merged_sm,
        change_log=merged_cl,
        published_immutable=bool(pub_immutable),
        # COL-3.1 (#4521): tell the version's collaborators — its review participants and its
        # thread participants — in the publish's own transaction, so a published version always
        # has its inbox rows and a refused publish never leaves any.
        notify=notification_store.version_published_notifier(
            tenant_id=auth_data["tenant_id"],
            project=proj_pub or {"id": project_id},
            version=existing,
            actor_id=user_id,
        ),
    )

    if not version:
        raise HTTPException(
            status_code=403,
            detail="Only the version creator or a tenant administrator can publish this version"
        )

    # #2594: the publish itself is a timeline event, linked to the revision and — for a merge
    # revision — to the revision merged in. Best-effort: never fails the completed publish.
    db.insert_workflow_audit(
        auth_data["tenant_id"],
        project_id,
        version_record_id,
        "version.publish",
        "success",
        user_id,
        publish_audit_detail(existing, visibility),
    )

    if bool(request.skip_publish_checks):
        db.insert_workflow_audit(
            auth_data["tenant_id"],
            project_id,
            version_record_id,
            "version.publish_checks_override",
            "success",
            user_id,
            {
                "reason": request.force_publish_reason,
                "visibility": visibility,
            },
        )

    _audit_breaking_publish_guardrail(
        tenant_slug=tenant_slug,
        tenant_id=auth_data["tenant_id"],
        project_id=project_id,
        version_record_id=version_record_id,
        existing=existing,
        guardrail=precheck.breaking_publish_guardrail,
        forced=bool(request.skip_publish_checks),
        force_reason=request.force_publish_reason,
        actor_id=user_id,
        name_consumers=bool(has_permission(db, auth_data, Resource.CONSUMER_CONTRACTS, Action.VIEW)),
        name_contracts=bool(has_permission(db, auth_data, Resource.CONTRACTS, Action.VIEW)),
    )

    _audit_approval_gate(
        tenant_id=auth_data["tenant_id"],
        project_id=project_id,
        version_record_id=version_record_id,
        existing=existing,
        approval_gate=precheck.approval_gate,
        forced=bool(request.skip_publish_checks),
        force_reason=request.force_publish_reason,
        actor_id=user_id,
    )

    _audit_check_suite_gate(
        tenant_id=auth_data["tenant_id"],
        project_id=project_id,
        version_record_id=version_record_id,
        existing=existing,
        check_suite_gate=precheck.check_suite_gate,
        forced=bool(request.skip_publish_checks),
        force_reason=request.force_publish_reason,
        actor_id=user_id,
    )

    _audit_maturity_gate(
        tenant_id=auth_data["tenant_id"],
        project_id=project_id,
        version_record_id=version_record_id,
        existing=existing,
        maturity_gate=precheck.maturity_gate,
        forced=bool(request.skip_publish_checks),
        force_reason=request.force_publish_reason,
        actor_id=user_id,
    )

    _audit_contract_tests_gate(
        tenant_id=auth_data["tenant_id"],
        project_id=project_id,
        version_record_id=version_record_id,
        contract_tests_gate=contract_tests_gate,
        forced=bool(request.skip_publish_checks),
        force_reason=request.force_publish_reason,
        actor_id=user_id,
    )

    _audit_pacts_gate(
        tenant_id=auth_data["tenant_id"],
        project_id=project_id,
        version_record_id=version_record_id,
        existing=existing,
        pacts_gate=precheck.pacts_gate,
        forced=bool(request.skip_publish_checks),
        force_reason=request.force_publish_reason,
        actor_id=user_id,
        pacts_permitted=has_permission(db, auth_data, Resource.PACTS, Action.VIEW),
    )

    # COA-5.5 (#7081): render the published revision's documents into the document store now, so
    # its readers are served stored bytes. Best-effort; never fails the publish.
    background_tasks.add_task(
        warm_rendered_documents,
        auth_data["tenant_id"],
        version_record_id,
    )
    # GVM-4.3 (#5878): render the revision's stored overlay chain and record the resolved
    # document's fingerprint beside the source fingerprint. Best-effort; never fails the publish.
    background_tasks.add_task(
        version_overlay_store.render_chain_on_publish,
        tenant_id=auth_data["tenant_id"],
        project_id=project_id,
        version_record_id=version_record_id,
        actor_id=user_id,
    )
    background_tasks.add_task(
        generate_change_report_on_publish,
        tenant_slug=tenant_slug,
        tenant_id=auth_data["tenant_id"],
        project_id=project_id,
        published_revision_id=version_record_id,
        actor_id=user_id,
        change_report_baseline_mode=request.change_report_baseline_mode,
        change_report_baseline_revision_id=request.change_report_baseline_revision_id,
    )
    background_tasks.add_task(
        generate_version_changelog_on_publish,
        tenant_slug=tenant_slug,
        tenant_id=auth_data["tenant_id"],
        project_id=project_id,
        published_revision_id=version_record_id,
        actor_id=user_id,
    )
    # Must stay after the changelog task: background tasks run in order, so the
    # webhook payload (CTG-3.3, #4477) sees the persisted version_changelogs row.
    background_tasks.add_task(
        notify_version_published_on_publish,
        tenant_id=auth_data["tenant_id"],
        project_id=project_id,
        published_revision_id=version_record_id,
        actor_id=user_id,
    )
    # SDK-4.3 (#4497): queue one regen job per active SDK subscription; the worker regenerates and
    # delivers them. Independent of the tasks above, and never fails the publish.
    background_tasks.add_task(
        enqueue_regen_on_publish,
        tenant_id=auth_data["tenant_id"],
        project_id=project_id,
        published_revision_id=version_record_id,
        version_line=version.get("version_id") or existing.get("version_id"),
        actor_id=user_id,
    )
    # MFX-39.4 (#4336): queue one auto-export per active export-preset subscription; the export-auto
    # sweep exports, checks the loss and delivers (or halts). Never fails the publish.
    background_tasks.add_task(
        enqueue_auto_export_on_publish,
        db=db,
        tenant_id=auth_data["tenant_id"],
        project_id=project_id,
        version_record_id=version_record_id,
        actor_id=user_id,
    )
    # PFX-8.7 (#7304): providers that publish each version of this project as their provider
    # contract get it now. Re-reads the version (drafts never publish) and audits every attempt;
    # never fails the publish.
    background_tasks.add_task(
        run_contract_auto_publish_on_version,
        tenant_id=auth_data["tenant_id"],
        project_id=project_id,
        version_record_id=version_record_id,
        actor_id=user_id,
    )
    # SCT-3.4 (#7388): queue a run of every `latest-published` / `every-version` contract bound to the
    # project against the new version — one statement, after the publish has committed; the contract
    # automation sweep checks them. Never fails the publish.
    background_tasks.add_task(
        run_contract_runs_on_publish,
        tenant_id=auth_data["tenant_id"],
        project_id=project_id,
        version_record_id=version_record_id,
    )

    return VersionSchema(**version)


#: Workflow-audit action for every publish an armed COL-2.3 approval policy judged.
APPROVAL_GATE_AUDIT_ACTION = "version.approval_policy_gate"


def _audit_approval_gate(
    *,
    tenant_id: str,
    project_id: str,
    version_record_id: str,
    existing: Dict[str, Any],
    approval_gate: Optional[Dict[str, Any]],
    forced: bool,
    force_reason: Optional[str],
    actor_id: Optional[str],
) -> None:
    """Record what an armed approval policy made of a publish (COL-2.3, #4519).

    Every publish an armed policy judged is recorded, not only the refused ones: an approval
    gate whose *satisfied* verdicts leave no trace cannot answer "who signed off on this
    release?", which is the question the policy exists to answer. Three outcomes reach here —
    ``satisfied`` (the gate passed), ``forced`` (a force-publish went past an unmet gate), and
    ``unavailable`` (the gate could not be evaluated and let the publish through) — and only
    a tenant with no policy records nothing.

    The forced case has no precheck assessment, because ``skip_publish_checks`` skips the
    prechecks wholesale, so it is assessed here: precisely the case where the audit matters.

    Args:
        tenant_id: Tenant context.
        project_id: Project of the published revision.
        version_record_id: The published revision.
        existing: The revision row as it was read before publish.
        approval_gate: The precheck's verdict payload, when the prechecks ran.
        forced: Whether this publish set ``skipPublishChecks``.
        force_reason: The recorded force-publish reason, when forced.
        actor_id: The publishing user.

    Returns:
        None. Best-effort: an assessment or audit fault never fails a successful publish.
    """
    try:
        payload = approval_gate
        if forced:
            payload = assess_approval_gate(
                tenant_id=tenant_id, project_id=project_id, version=existing
            ).as_payload()
        if not payload or payload.get("status") == "disabled":
            return
        db.insert_workflow_audit(
            tenant_id,
            project_id,
            version_record_id,
            APPROVAL_GATE_AUDIT_ACTION,
            "success",
            actor_id,
            {
                "action": "forced" if forced else str(payload.get("status") or "unknown"),
                "reason": force_reason if forced else None,
                "approvalGate": payload,
            },
        )
    except Exception:  # noqa: BLE001 - auditing must never fail a completed publish
        logger.warning(
            "Approval-gate audit failed for revision %s; the publish itself stands",
            version_record_id,
            exc_info=True,
        )


#: Workflow-audit action for every publish an armed GNC-3.1 check-suite policy judged.
CHECK_SUITE_GATE_AUDIT_ACTION = "version.api_check_suite_gate"


def _audit_check_suite_gate(
    *,
    tenant_id: str,
    project_id: str,
    version_record_id: str,
    existing: Dict[str, Any],
    check_suite_gate: Optional[Dict[str, Any]],
    forced: bool,
    force_reason: Optional[str],
    actor_id: Optional[str],
) -> None:
    """Record what an armed check-suite policy made of a publish (GNC-3.1, #4740).

    The COL-2.3 rule: every publish an armed policy judged is recorded — ``satisfied`` (with the
    evaluation that satisfied it, so the trail answers "which check let this through?"),
    ``forced`` and ``unavailable`` — and only a policy that does not require the suite records
    nothing. The forced case is assessed here, because ``skip_publish_checks`` skips the prechecks
    wholesale.

    Args:
        tenant_id: Tenant context.
        project_id: Project of the published revision.
        version_record_id: The published revision.
        existing: The revision row as it was read before publish.
        check_suite_gate: The precheck's verdict payload, when the prechecks ran.
        forced: Whether this publish set ``skipPublishChecks``.
        force_reason: The recorded force-publish reason, when forced.
        actor_id: The publishing user.

    Returns:
        None. Best-effort: an assessment or audit fault never fails a successful publish.
    """
    try:
        payload = check_suite_gate
        if forced:
            payload = assess_check_suite_gate(
                tenant_id=tenant_id, project_id=project_id, version=existing
            ).as_payload()
        if not payload or payload.get("status") == "disabled":
            return
        db.insert_workflow_audit(
            tenant_id,
            project_id,
            version_record_id,
            CHECK_SUITE_GATE_AUDIT_ACTION,
            "success",
            actor_id,
            {
                "action": "forced" if forced else str(payload.get("status") or "unknown"),
                "reason": force_reason if forced else None,
                "apiCheckSuiteGate": payload,
            },
        )
    except Exception:  # noqa: BLE001 - auditing must never fail a completed publish
        logger.warning(
            "Check-suite gate audit failed for revision %s; the publish itself stands",
            version_record_id,
            exc_info=True,
        )


def _audit_maturity_gate(
    *,
    tenant_id: str,
    project_id: str,
    version_record_id: str,
    existing: Dict[str, Any],
    maturity_gate: Optional[Dict[str, Any]],
    forced: bool,
    force_reason: Optional[str],
    actor_id: Optional[str],
) -> None:
    """Record what an armed maturity level gate made of a publish (GVM-1.3, #5856).

    The COL-2.3 rule: every publish an armed gate judged appends ``version.maturity_gate`` —
    ``satisfied`` (with the level reached), ``forced`` (a force-publish went past it, whatever
    the level) and ``unavailable`` (the level could not be judged and the publish went ahead).
    A guide without a ladder or a required level records nothing. The forced case is assessed
    here, because ``skip_publish_checks`` skips the prechecks wholesale.

    Args:
        tenant_id: Tenant context.
        project_id: Project of the published revision.
        version_record_id: The published revision.
        existing: The revision row as it was read before publish.
        maturity_gate: The precheck's verdict payload, when the prechecks ran.
        forced: Whether this publish set ``skipPublishChecks``.
        force_reason: The recorded force-publish reason, when forced.
        actor_id: The publishing user.

    Returns:
        None. Best-effort: an assessment or audit fault never fails a successful publish.
    """
    try:
        payload = maturity_gate
        if forced:
            payload = assess_maturity_gate(
                tenant_id=tenant_id, project_id=project_id, version=existing
            ).as_payload()
        if not payload or payload.get("status") == "disabled":
            return
        db.insert_workflow_audit(
            tenant_id,
            project_id,
            version_record_id,
            MATURITY_GATE_AUDIT_ACTION,
            "success",
            actor_id,
            {
                "action": "forced" if forced else str(payload.get("status") or "unknown"),
                "reason": force_reason if forced else None,
                "maturityGate": payload,
            },
        )
    except Exception:  # noqa: BLE001 - auditing must never fail a completed publish
        logger.warning(
            "Maturity-gate audit failed for revision %s; the publish itself stands",
            version_record_id,
            exc_info=True,
        )


def _audit_pacts_gate(
    *,
    tenant_id: str,
    project_id: str,
    version_record_id: str,
    existing: Dict[str, Any],
    pacts_gate: Optional[Dict[str, Any]],
    forced: bool,
    force_reason: Optional[str],
    actor_id: Optional[str],
    pacts_permitted: bool,
) -> None:
    """Record a flagged pacts publish in the workflow audit trail (PFX-7.3, #6963).

    Two publishes have something to record: one the gate *warned* about and let through, and one
    *forced* past what would have warned or blocked. The forced case has no precheck assessment
    (``skip_publish_checks`` skips the prechecks wholesale), so it is assessed here — the case
    where an audit trail matters most. Clean, disabled, pending and unavailable publishes record
    nothing.

    Args:
        tenant_id: Tenant context.
        project_id: Project of the published revision.
        version_record_id: The published revision.
        existing: The revision row as it was read before publish.
        pacts_gate: The precheck's verdict payload, when the prechecks ran.
        forced: Whether this publish set ``skipPublishChecks``.
        force_reason: The recorded force-publish reason, when forced.
        actor_id: The publishing user.
        pacts_permitted: Whether the publisher holds ``pacts:view``.

    Returns:
        None. Best-effort: an assessment or audit fault never fails a successful publish.
    """
    try:
        payload = pacts_gate
        if forced:
            payload = assess_pacts_publish_gate(
                tenant_id=tenant_id,
                project_id=project_id,
                version=existing,
                permitted=pacts_permitted,
            ).as_payload()
        if not payload or not payload.get("triggered"):
            return
        db.insert_workflow_audit(
            tenant_id,
            project_id,
            version_record_id,
            PACTS_GATE_AUDIT_ACTION,
            "success",
            actor_id,
            {
                "action": "forced" if forced else "warned",
                "reason": force_reason if forced else None,
                "pactsPublishGate": payload,
            },
        )
    except Exception:  # noqa: BLE001 - auditing must never fail a completed publish
        logger.warning(
            "Pacts-gate audit failed for revision %s; the publish itself stands",
            version_record_id,
            exc_info=True,
        )


def _audit_contract_tests_gate(
    *,
    tenant_id: str,
    project_id: str,
    version_record_id: str,
    contract_tests_gate: Optional[Dict[str, Any]],
    forced: bool,
    force_reason: Optional[str],
    actor_id: Optional[str],
) -> None:
    """Record a publish that breaks saved contracts in the workflow audit trail (SCT-7.1, #7412).

    Two publishes have something to record: one the gate *warned* about and let through, and one
    *forced* past what would have warned or blocked. Every other status records nothing.

    Args:
        tenant_id: Tenant context.
        project_id: Project of the published revision.
        version_record_id: The published revision.
        contract_tests_gate: The gate's payload, judged before the publish (forced ones included).
        forced: Whether this publish set ``skipPublishChecks``.
        force_reason: The recorded force-publish reason, when forced.
        actor_id: The publishing user.

    Returns:
        None. Best-effort: an audit fault never fails a successful publish.
    """
    try:
        if not contract_tests_gate or not contract_tests_gate.get("triggered"):
            return
        db.insert_workflow_audit(
            tenant_id,
            project_id,
            version_record_id,
            CONTRACT_TESTS_GATE_AUDIT_ACTION,
            "success",
            actor_id,
            {
                "action": "forced" if forced else "warned",
                "reason": force_reason if forced else None,
                "contractTestsPublishGate": contract_tests_gate,
            },
        )
    except Exception:  # noqa: BLE001 - auditing must never fail a completed publish
        logger.warning(
            "Contract-tests gate audit failed for revision %s; the publish itself stands",
            version_record_id,
            exc_info=True,
        )


#: Workflow-audit action for every breaking publish the CTG-3.4 guardrail flagged.
BREAKING_PUBLISH_GUARDRAIL_AUDIT_ACTION = "version.breaking_publish_guardrail"


def _audit_breaking_publish_guardrail(
    *,
    tenant_slug: str,
    tenant_id: str,
    project_id: str,
    version_record_id: str,
    existing: Dict[str, Any],
    guardrail: Optional[Dict[str, Any]],
    forced: bool,
    force_reason: Optional[str],
    actor_id: Optional[str],
    name_consumers: bool = False,
    name_contracts: bool = False,
) -> None:
    """Record a flagged breaking publish in the workflow audit trail (CTG-3.4, #4478).

    Two publishes reach this point with something to record: one the guardrail *warned*
    about and let through, and one that was *forced* past a block. The forced case has no
    precheck assessment — ``skip_publish_checks`` skips the prechecks wholesale — so it is
    assessed here, which is precisely the case where an audit trail matters most.

    Args:
        tenant_slug: Tenant slug, for materializing the baseline OpenAPI.
        tenant_id: Tenant context.
        project_id: Project of the published revision.
        version_record_id: The published revision.
        existing: The revision row as it was read before publish.
        guardrail: The precheck's assessment payload, when the prechecks ran.
        forced: Whether this publish set ``skipPublishChecks``.
        force_reason: The recorded force-publish reason, when forced.
        actor_id: The publishing user.
        name_consumers: Whether the publisher may see the consumers a break touches (SCT-7.4).
        name_contracts: Whether the publisher may see their saved contracts.

    Returns:
        None. Best-effort: an assessment or audit fault never fails a successful publish.
    """
    try:
        payload = guardrail
        if forced:
            payload = assess_breaking_publish(
                tenant_slug=tenant_slug,
                tenant_id=tenant_id,
                project_id=project_id,
                head_version=existing,
                name_consumers=name_consumers,
                name_contracts=name_contracts,
            ).as_payload()
        if not payload or not payload.get("triggered"):
            return
        db.insert_workflow_audit(
            tenant_id,
            project_id,
            version_record_id,
            BREAKING_PUBLISH_GUARDRAIL_AUDIT_ACTION,
            "success",
            actor_id,
            {
                "action": "forced" if forced else "warned",
                "reason": force_reason if forced else None,
                "guardrail": payload,
            },
        )
    except Exception:  # noqa: BLE001 - auditing must not fail an already-successful publish
        logger.warning(
            "Failed to audit the breaking-publish guardrail for revision %s",
            version_record_id,
            exc_info=True,
        )


@router.get(
    "/{tenant_slug}/{project_id}/{version_record_id}/breaking-publish-guardrail",
    response_model=BreakingPublishGuardrailOut,
)
def get_breaking_publish_guardrail(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> BreakingPublishGuardrailOut:
    """
    Preflight the breaking-publish guardrail for a revision (CTG-3.4, #4478).

    What the publish dialog calls before showing Publish: it reports whether this revision
    would break consumers without a major-version bump, which changes are breaking, and
    whether the tenant's policy warns or blocks. Read-only — nothing is published or stored.
    It names the registered consumers those changes break to a caller with
    ``consumer_contracts:view``, and their saved contracts to one with ``contracts:view``.

    Args:
        tenant_slug: The tenant slug
        project_id: The project ID
        version_record_id: The version record ID
        auth_data: Authentication data (injected by dependency)

    Returns:
        The guardrail assessment; ``status`` is ``unavailable`` (never an error) when the
        comparison could not be made.

    Raises:
        HTTPException: 404 when the revision does not exist in this project.
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.VIEW)
    existing = db.get_version_by_id(version_record_id, auth_data["tenant_id"])
    if not existing or str(existing.get("project_id")) != str(project_id):
        raise HTTPException(
            status_code=404,
            detail=f"Version not found: {version_record_id}",
        )

    assessment = assess_breaking_publish(
        tenant_slug=tenant_slug,
        tenant_id=auth_data["tenant_id"],
        project_id=project_id,
        head_version=existing,
        name_consumers=bool(has_permission(db, auth_data, Resource.CONSUMER_CONTRACTS, Action.VIEW)),
        name_contracts=bool(has_permission(db, auth_data, Resource.CONTRACTS, Action.VIEW)),
    )
    return BreakingPublishGuardrailOut.model_validate(assessment.as_payload())


@router.get(
    "/{tenant_slug}/{project_id}/{version_record_id}/pacts-publish-gate",
    response_model=PactsPublishGateOut,
    summary="Preflight the pacts publish gate",
)
def get_pacts_publish_gate(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> PactsPublishGateOut:
    """
    Preflight the pacts publish gate for a revision (PFX-7.3, #6963).

    What the publish dialog calls before showing Publish: whether the Pact can-i-deploy verdict
    for this revision says it breaks a pact, which rows say so, and whether the policy
    (`pacts.publishPolicy` in the deploy-gate policy) warns or blocks. Read-only — nothing
    is published or stored. A caller without `pacts:view` gets `unavailable`, never a verdict.

    Args:
        tenant_slug: The tenant slug
        project_id: The project ID
        version_record_id: The version record ID
        auth_data: Authentication data (injected by dependency)

    Returns:
        The gate assessment; `status` is `unavailable` (never an error) when the verdict could
        not be read.

    Raises:
        HTTPException: 404 when the revision does not exist in this project.
    """
    _ = tenant_slug
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.VIEW)
    existing = db.get_version_by_id(version_record_id, auth_data["tenant_id"])
    if not existing or str(existing.get("project_id")) != str(project_id):
        raise HTTPException(
            status_code=404,
            detail=f"Version not found: {version_record_id}",
        )
    assessment = assess_pacts_publish_gate(
        tenant_id=auth_data["tenant_id"],
        project_id=project_id,
        version=existing,
        permitted=has_permission(db, auth_data, Resource.PACTS, Action.VIEW),
    )
    return PactsPublishGateOut.model_validate(assessment.as_payload())


@router.get(
    "/{tenant_slug}/{project_id}/{version_record_id}/contract-tests-publish-gate",
    response_model=ContractTestsPublishGateOut,
    summary="Preflight the Contracts publish gate",
)
def get_contract_tests_publish_gate(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> ContractTestsPublishGateOut:
    """
    Preflight the Contracts publish gate for a revision (SCT-7.1, #7412).

    What the publish dialog calls for its **Contracts** card: which saved contracts bound to the
    project fail on this revision, each with its owner, run and first finding, and whether the
    workspace's `gate_policy` (`…/contracts/settings`) warns or blocks. A bound contract without a
    run that answers for the draft as it is has one queued and reads `checking`; asking again queues
    nothing more. A caller without `contracts:view` gets `unavailable`, never a verdict.

    Args:
        tenant_slug: The tenant slug
        project_id: The project ID
        version_record_id: The version record ID
        auth_data: Authentication data (injected by dependency)

    Returns:
        The gate assessment; `status` is `unavailable` (never an error) when the runs could not be
        read.

    Raises:
        HTTPException: 404 when the revision does not exist in this project.
    """
    _ = tenant_slug
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.VIEW)
    existing = db.get_version_core(version_record_id, auth_data["tenant_id"])
    if not existing or str(existing.get("project_id")) != str(project_id):
        raise HTTPException(
            status_code=404,
            detail=f"Version not found: {version_record_id}",
        )
    assessment = assess_contract_tests_gate(
        database=db,
        tenant_id=auth_data["tenant_id"],
        project_id=project_id,
        version=existing,
        permitted=has_permission(db, auth_data, Resource.CONTRACTS, Action.VIEW),
    )
    return ContractTestsPublishGateOut.model_validate(assessment.as_payload())


@router.get(
    "/{tenant_slug}/{project_id}/{version_record_id}/contracts-publish-gate",
    response_model=PactsPublishGateOut,
    deprecated=True,
    summary="Preflight the pacts publish gate (deprecated path)",
)
def get_contracts_publish_gate_deprecated(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    response: Response,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> PactsPublishGateOut:
    """
    Deprecated alias of `GET …/pacts-publish-gate`, kept for one release (SCT-1.1, #7374).

    Answers exactly as `…/pacts-publish-gate` does, and says so on every response with a
    `Deprecation: true` header and a `Link` header naming the successor path. "Contracts" now
    names the spec payload contract-testing feature, so the Pact gate moved.

    Args:
        tenant_slug: The tenant slug
        project_id: The project ID
        version_record_id: The version record ID
        response: The outgoing response, to carry the deprecation headers.
        auth_data: Authentication data (injected by dependency)

    Returns:
        The same assessment as the successor route.

    Raises:
        HTTPException: 404 when the revision does not exist in this project.
    """
    response.headers["Deprecation"] = "true"
    response.headers["Link"] = (
        f"</v1/versions/{tenant_slug}/{project_id}/{version_record_id}/pacts-publish-gate>; "
        'rel="successor-version"'
    )
    return get_pacts_publish_gate(tenant_slug, project_id, version_record_id, auth_data)


@router.put("/{tenant_slug}/{project_id}/{version_record_id}/mock")
def set_version_mock(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    request: VersionMockToggleRequest,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> VersionSchema:
    """Enable or disable the hosted mock for a version (#4422 SIM-2.1, #4446 SIM-2.5)."""
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.EDIT)
    existing = db.get_version_core(version_record_id, auth_data["tenant_id"])
    if not existing:
        raise HTTPException(status_code=404, detail=f"Version not found: {version_record_id}")
    if existing["project_id"] != project_id:
        raise HTTPException(status_code=404, detail=f"Version not found in project: {project_id}")

    user_id = get_authenticated_user_id(auth_data)
    if not user_id:
        raise HTTPException(
            status_code=403,
            detail="Mock settings require user authentication (JWT token or API key with attribution)",
        )

    updated = db.set_version_mock_enabled(
        version_record_id,
        auth_data["tenant_id"],
        user_id,
        enabled=request.enabled,
        published=bool(existing.get("published")),
    )
    if not updated:
        raise HTTPException(
            status_code=403,
            detail="Only the version creator or a tenant administrator can change mock settings",
        )
    return _version_schema_response(updated, tenant_slug)


def _generated_spec_for_version(
    version: Dict[str, Any], tenant_slug: str, tenant_id: Optional[str] = None
) -> Dict[str, Any]:
    """Read the version's OpenAPI document (the one /v1/schema serves) for validation.

    The document comes from the rendered document cache (COA-5.14, #7090).

    Args:
        version: The tenant-scoped version row.
        tenant_slug: Tenant slug.
        tenant_id: The owning tenant; ``None`` renders without the cache.
    """
    return revision_openapi(version, tenant_slug, tenant_id, database=db)


def _get_version_for_mock_scenarios(
    project_id: str, version_record_id: str, tenant_id: str
) -> Dict[str, Any]:
    """Fetch the version row for the scenario routes, 404ing on any mismatch."""
    existing = db.get_version_by_id(version_record_id, tenant_id)
    if not existing:
        raise HTTPException(status_code=404, detail=f"Version not found: {version_record_id}")
    if existing["project_id"] != project_id:
        raise HTTPException(status_code=404, detail=f"Version not found in project: {project_id}")
    return existing


def _parse_stored_chaos(mock_settings: Any, version_record_id: str) -> Optional[MockChaosSpec]:
    """Parse the stored chaos block for a response; malformed blobs are omitted (#4455 SIM-4.3)."""
    stored_chaos, _ = chaos_from_storage(mock_settings)
    if stored_chaos is None:
        return None
    try:
        return MockChaosSpec.model_validate(stored_chaos)
    except ValueError:
        # A malformed stored entry never breaks the editor; it is simply omitted
        # (the runtime skips it the same way).
        logger.warning("Skipping malformed mock chaos block on version %s", version_record_id)
        return None


#: ``?dryRun=true`` on a mock-settings PUT: validate the proposed block and report what it would
#: become, writing nothing (#5530, MSC-1.4). It exists so ``apiome mock config push --dry-run`` can
#: check a committed configuration document in CI against the *authoritative* validators rather
#: than a second copy of them. It reports validation, not ownership: the creator/administrator gate
#: lives in the write itself and cannot be exercised without writing.
_MOCK_DRY_RUN_QUERY = Query(
    False,
    alias="dryRun",
    description="Validate and report what would be stored, without writing anything.",
)


def _parse_stored_graphql_settings(mock_settings: Any, version_record_id: str) -> Optional[MockGraphQlSettingsSpec]:
    """Parse the stored GraphQL mock settings for a response; a malformed block is omitted (#5729)."""
    stored = graphql_settings_from_storage(mock_settings)
    if stored is None:
        return None
    try:
        return MockGraphQlSettingsSpec.model_validate(stored)
    except ValueError:
        logger.warning("Skipping malformed mock graphql block on version %s", version_record_id)
        return None


def _graphql_operations_for_version(version: Dict[str, Any], tenant_id: str) -> frozenset[str]:
    """List a GraphQL version's root-field coordinates (``Query.user``) for key validation (#5729).

    Args:
        version: The version row.
        tenant_id: The owning tenant.

    Returns:
        The coordinates of every root operation in the version's canonical model; empty when the
        version has no canonical model or is not a GraphQL version.
    """
    api = db.load_canonical_api(tenant_id=tenant_id, version_id=str(version["id"]))
    if api is None or api.paradigm is not ApiParadigm.GRAPH:
        return frozenset()
    return frozenset(operation.key for operation in api.operations())


def _channel_operations_for_version(version: Dict[str, Any], tenant_id: str) -> frozenset[str]:
    """List an AsyncAPI version's channels as scenario keys (``PUBLISH /user/signedup``; #5736).

    Args:
        version: The version row.
        tenant_id: The owning tenant.

    Returns:
        One key per channel of the version's canonical model; empty when the version has no
        canonical model or is not event-driven.
    """
    api = db.load_canonical_api(tenant_id=tenant_id, version_id=str(version["id"]))
    if api is None or api.paradigm is not ApiParadigm.EVENT:
        return frozenset()
    return frozenset(channel_scenario_key(channel.key) for channel in api.channels)


def _scenarios_response(mock_settings: Any, version_record_id: str) -> VersionMockScenariosResponse:
    """Build the scenarios response from a raw ``mock_settings`` value (#4454 SIM-4.2).

    A malformed stored entry never breaks the editor: it is omitted and logged, exactly as the
    runtime skips it. Shared by the read route, the write route and the ``dryRun`` branch, so all
    three describe a configuration the same way.

    Args:
        mock_settings: The raw ``versions.mock_settings`` value (stored, or a proposal).
        version_record_id: The version record id, for log context only.

    Returns:
        The scenarios, the active scenario, and the version-level chaos the value describes.
    """
    stored, _ = scenarios_from_storage(mock_settings)
    scenarios: Dict[str, MockScenarioSpec] = {}
    for name, raw in stored.items():
        try:
            scenarios[name] = MockScenarioSpec.model_validate(raw)
        except ValueError:
            logger.warning("Skipping malformed mock scenario %r on version %s", name, version_record_id)
    return VersionMockScenariosResponse(
        scenarios=scenarios,
        chaos=_parse_stored_chaos(mock_settings, version_record_id),
        active_scenario=active_scenario_from_storage(mock_settings),
        graphql=_parse_stored_graphql_settings(mock_settings, version_record_id),
    )


@router.get("/{tenant_slug}/{project_id}/{version_record_id}/mock/scenarios")
def get_version_mock_scenarios(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> VersionMockScenariosResponse:
    """Return the version's mock scenario definitions (#4454 SIM-4.2)."""
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.VIEW)
    existing = _get_version_for_mock_scenarios(project_id, version_record_id, auth_data["tenant_id"])
    return _scenarios_response(existing.get("mock_settings"), version_record_id)


@router.put("/{tenant_slug}/{project_id}/{version_record_id}/mock/scenarios")
def set_version_mock_scenarios(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    request: VersionMockScenariosRequest,
    dry_run: bool = _MOCK_DRY_RUN_QUERY,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> VersionMockScenariosResponse:
    """Replace the version's mock scenario definitions (#4454 SIM-4.2).

    Canned responses are validated against the version's generated OpenAPI
    document (operation exists, status defined, media type declared, body
    matches the response schema); a response may opt out with ``offSpec``.
    Definitions persist in ``versions.mock_settings`` alongside other mock
    knobs and survive publish/republish and mock toggles.

    The request also carries the version-level latency/chaos knobs (#4455
    SIM-4.3): ``chaos`` replaces the stored block, and omitting it (or
    sending ``null``) clears the stored block.

    ``activeScenario`` (#5531, MSC-2.1) names the scenario the hosted mock serves when a request
    sends no ``X-Mock-Scenario`` header; it must name one of the scenarios in this same request.
    Unlike the other two keys it is *preserved* when the field is omitted and cleared only when it
    is sent as ``null`` — an editor written before the field existed keeps sending
    ``{scenarios, chaos}``, and a save from it must not silently switch a version's mock back to
    its default flow.

    With ``?dryRun=true`` nothing is written: the same validation runs and the response describes
    what *would* be stored (#5530, MSC-1.4).

    GraphQL versions (#5729, XPC-1.1): an operation key may be a root-field coordinate
    (``Query.user``), checked against the version's GraphQL schema. ``graphql`` holds the GraphQL
    mock's depth and complexity caps and list length; like ``activeScenario`` it is preserved when
    omitted and cleared only when sent as ``null``.
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.EDIT)
    existing = _get_version_for_mock_scenarios(project_id, version_record_id, auth_data["tenant_id"])

    user_id = get_authenticated_user_id(auth_data)
    if not user_id:
        raise HTTPException(
            status_code=403,
            detail="Mock settings require user authentication (JWT token or API key with attribution)",
        )

    active_scenario = (
        request.active_scenario
        if "active_scenario" in request.model_fields_set
        else active_scenario_from_storage(existing.get("mock_settings"))
    )

    if "graphql" in request.model_fields_set:
        graphql_storage = graphql_settings_to_storage(request.graphql) if request.graphql is not None else None
    else:
        graphql_storage = graphql_settings_from_storage(existing.get("mock_settings"))

    graphql_operations = (
        _graphql_operations_for_version(existing, auth_data["tenant_id"])
        if uses_graphql_coordinates(request.scenarios, request.chaos)
        else frozenset()
    )
    spec = _generated_spec_for_version(existing, tenant_slug, auth_data["tenant_id"])
    channel_operations = (
        _channel_operations_for_version(existing, auth_data["tenant_id"])
        if uses_channel_keys(request.scenarios)
        else frozenset()
    )
    errors = validate_mock_scenarios(
        request.scenarios,
        spec,
        graphql_operations=graphql_operations,
        channel_operations=channel_operations,
    )
    errors.extend(validate_mock_chaos(request.chaos, spec, graphql_operations=graphql_operations))
    errors.extend(validate_active_scenario(active_scenario, request.scenarios))
    if errors:
        raise HTTPException(
            status_code=422,
            detail={"message": "Scenario definitions failed validation.", "errors": errors},
        )

    # Validation has established that the value is either absent or a real scenario name, so the
    # canonical form is simply the trimmed one — stored exactly as the runtime reads it.
    active_scenario = active_scenario.strip() if active_scenario else None

    storage = scenarios_to_storage(request.scenarios)
    chaos_storage = chaos_to_storage(request.chaos) if request.chaos is not None else None
    if dry_run:
        # Read the proposal back through the very readers the write path reports with, so a
        # dry run cannot describe a different outcome than the write would produce.
        return _scenarios_response(
            {
                "scenarios": storage,
                "chaos": chaos_storage,
                "activeScenario": active_scenario,
                "graphql": graphql_storage,
            },
            version_record_id,
        )
    updated = db.set_version_mock_scenarios(
        version_record_id,
        auth_data["tenant_id"],
        user_id,
        scenarios=storage,
        chaos=chaos_storage,
        active_scenario=active_scenario,
        graphql=graphql_storage,
    )
    if not updated:
        raise HTTPException(
            status_code=403,
            detail="Only the version creator or a tenant administrator can change mock settings",
        )
    return _scenarios_response(updated.get("mock_settings"), version_record_id)


def _stored_correlation_response(mock_settings: Any, version_record_id: str) -> VersionMockCorrelationResponse:
    """Build the correlation response from a stored ``mock_settings`` value (#5527, MSC-1.1).

    A malformed stored block never breaks the editor: it is reported as "no correlation" and
    logged, exactly as the runtime skips it.
    """
    stored, valid = correlation_from_storage(mock_settings)
    if not valid or stored is None:
        return VersionMockCorrelationResponse(correlation=None)
    try:
        return VersionMockCorrelationResponse(correlation=MockResponseCorrelationSpec.model_validate(stored))
    except ValueError:
        logger.warning("Skipping malformed mock correlation block on version %s", version_record_id)
        return VersionMockCorrelationResponse(correlation=None)


@router.get("/{tenant_slug}/{project_id}/{version_record_id}/mock/correlation")
def get_version_mock_correlation(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> VersionMockCorrelationResponse:
    """Return the version's mock response-correlation settings (#5527, MSC-1.1)."""
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.VIEW)
    existing = _get_version_for_mock_scenarios(project_id, version_record_id, auth_data["tenant_id"])
    return _stored_correlation_response(existing.get("mock_settings"), version_record_id)


@router.put("/{tenant_slug}/{project_id}/{version_record_id}/mock/correlation")
def set_version_mock_correlation(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    request: VersionMockCorrelationRequest,
    dry_run: bool = _MOCK_DRY_RUN_QUERY,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> VersionMockCorrelationResponse:
    """Replace the version's mock response-correlation settings (#5527, MSC-1.1).

    Correlation is what makes the default response path answer ``GET /pets/42`` with an id of
    ``42`` — with no request header, so a generated SDK or a browser app gets it too. The block is
    validated against this version's generated OpenAPI document (every operation key must name a
    real operation) and against the bounded template language (every explicit expression must
    parse), then stored canonically in ``versions.mock_settings`` under ``responseCorrelation``,
    alongside the other mock knobs, and travels inside portable mock bundles.

    Omitting ``correlation`` (or sending ``null``, or a block with ``mode: "off"``) clears the
    stored block and reverts the version to today's static behaviour.

    With ``?dryRun=true`` nothing is written: the same validation runs and the response describes
    what *would* be stored (#5530, MSC-1.4).
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.EDIT)
    existing = _get_version_for_mock_scenarios(project_id, version_record_id, auth_data["tenant_id"])

    user_id = get_authenticated_user_id(auth_data)
    if not user_id:
        raise HTTPException(
            status_code=403,
            detail="Mock settings require user authentication (JWT token or API key with attribution)",
        )

    spec = _generated_spec_for_version(existing, tenant_slug, auth_data["tenant_id"])
    errors = validate_mock_correlation(request.correlation, spec)
    if errors:
        raise HTTPException(
            status_code=422,
            detail={"message": "Response correlation failed validation.", "errors": errors},
        )

    storage: Optional[Dict[str, Any]] = None
    if request.correlation is not None and request.correlation.mode != "off":
        storage = correlation_to_storage(request.correlation)
    if dry_run:
        return _stored_correlation_response({"responseCorrelation": storage}, version_record_id)
    updated = db.set_version_mock_correlation(
        version_record_id,
        auth_data["tenant_id"],
        user_id,
        correlation=storage,
    )
    if not updated:
        raise HTTPException(
            status_code=403,
            detail="Only the version creator or a tenant administrator can change mock settings",
        )
    return _stored_correlation_response(updated.get("mock_settings"), version_record_id)


@router.get("/{tenant_slug}/{project_id}/{version_record_id}/mock/operations")
def get_version_mock_operations(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> VersionMockOperationsResponse:
    """Return the mock-authoring catalogue for this version (#5529, MSC-1.3).

    The editor that configures response correlation needs three things the stored settings do not
    contain: the operations this version actually has (with their path, query and header
    parameters, so an author picks a token instead of memorizing the grammar), the JSON Pointers a
    binding can target, and — the part that makes inference trustworthy — **which properties the
    ``path-params`` and ``inferred`` passes would bind, and to what**, before anything is saved.

    Those bindings are projected over the response schema with the very name-matching rules the
    runtime applies to a response body (:mod:`app.mock_correlation_rules`, imported by
    :mod:`apiome_mock.correlation`), so the preview cannot promise a binding the mock declines to
    make. Two limits follow from working on a schema instead of a body and are reported rather than
    hidden: a pointer inside an array names member ``0`` and is flagged ``repeated`` (the runtime
    binds every member), and a ``oneOf``/``anyOf`` schema is projected through its first branch.

    Read-only and cheap: it generates the version's OpenAPI document and walks it. Nothing about
    mock serving is involved, so it answers for a version whose mock is switched off — which is
    exactly when correlation is being configured for the first time.

    Args:
        tenant_slug: The tenant slug.
        project_id: The project ID that must own the version.
        version_record_id: The version record ID (UUID) to describe.
        auth_data: Authentication context; requires ``versions:view``.

    Returns:
        The operations catalogue and the fixture names templates can read on this version.

    Raises:
        HTTPException: 404 when the version does not exist in the project.
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.VIEW)
    existing = _get_version_for_mock_scenarios(project_id, version_record_id, auth_data["tenant_id"])
    spec = _generated_spec_for_version(existing, tenant_slug, auth_data["tenant_id"])
    return VersionMockOperationsResponse.model_validate(
        catalogue_payload(spec, existing.get("mock_settings"))
    )


# Per-version fixed-window limiter for dry-run mock preview (#5528, MSC-1.2). Every accepted call
# generates the version's OpenAPI document, builds a bundle, and asks the mock runtime to render a
# response — real work on caller-supplied input — so it is throttled per version in addition to the
# global per-tenant middleware. In-process (per replica), matching that limiter's semantics.
_mock_preview_limiter = FixedWindowRateLimiter()

#: Window the preview rate limit is measured over.
_MOCK_PREVIEW_WINDOW_SECONDS = 60


def _enforce_preview_rate_limit(tenant_id: str, version_record_id: str) -> None:
    """Throttle preview renders per version.

    Args:
        tenant_id: The caller's tenant, so one tenant's bucket cannot be consumed by another.
        version_record_id: The version being previewed.

    Raises:
        HTTPException: ``429`` with the standard rate-limit headers when the window is exhausted.
    """
    limit = settings.mock_preview_rate_limit_per_minute
    allowed, remaining, reset_after, retry_after = _mock_preview_limiter.check(
        f"mockpreview:{tenant_id}:{version_record_id}",
        limit,
        _MOCK_PREVIEW_WINDOW_SECONDS,
        time.monotonic(),
    )
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Mock preview rate limit exceeded for this version; slow down and retry later.",
            headers={
                "Retry-After": str(retry_after),
                "X-RateLimit-Limit": str(limit),
                "X-RateLimit-Remaining": str(remaining),
                "X-RateLimit-Reset": str(reset_after),
            },
        )


def _enforce_preview_body_size(body: Any) -> None:
    """Reject a synthetic request body larger than a preview will render.

    Args:
        body: The declared request body.

    Raises:
        HTTPException: ``413`` when the body exceeds ``mock_preview_max_body_bytes``.
    """
    if body is None:
        return
    payload = body if isinstance(body, str) else json.dumps(body, default=str)
    size = len(payload.encode("utf-8"))
    if size > settings.mock_preview_max_body_bytes:
        raise HTTPException(
            status_code=413,
            detail=(
                f"Preview request body is {size} bytes; the maximum is "
                f"{settings.mock_preview_max_body_bytes}."
            ),
        )


@router.post("/{tenant_slug}/{project_id}/{version_record_id}/mock/preview")
async def preview_version_mock(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    request: VersionMockPreviewRequest,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> VersionMockPreviewResponse:
    """Render one synthetic request against this version's mock, without sending it (#5528, MSC-1.2).

    Answers the question an author actually has — *what comes back?* — with no mock enabled, no
    instance provisioned, and no live request. The response carries the status, headers, media type
    and body the mock would serve, plus a **decision trace** naming which layer produced the body: a
    scenario (and which rule), session-scoped CRUD, correlation (and which pointers), or a declared
    example versus schema synthesis.

    The render happens in apiome-mock, through the very function its data plane calls, so a preview
    cannot disagree with the served response. This route builds the version's portable mock bundle —
    the same document the bundle export produces — and asks the runtime to render it. Two
    consequences worth knowing: the preview reflects the *bundled* settings keys (scenarios, chaos,
    fixture packs, callbacks, correlation), and it works on a version whose mock is disabled,
    because nothing about serving access is involved.

    Nothing is written. Session state lives and dies inside the render, no callback is delivered, no
    usage or provisioning row is touched, and an unsaved ``settings`` override leaves the stored
    settings exactly as they were. Chaos is *reported* rather than applied: a preview that slept for
    a configured latency, or that randomly answered 500, would be answering a different question.

    Args:
        tenant_slug: The tenant slug.
        project_id: The project ID that must own the version.
        version_record_id: The version record ID (UUID) to preview.
        request: The synthetic request and, optionally, an unsaved settings override.
        auth_data: Authentication context; requires ``versions:view``, and ``versions:edit`` when a
            ``settings`` override is supplied.

    Returns:
        The rendered response and its decision trace.

    Raises:
        HTTPException: 404 when the version does not exist in the project; 413 when the synthetic
            body is too large; 422 when a draft override fails the same validation its save route
            applies, or the runtime rejects the request; 429 when the per-version preview rate limit
            is exhausted; 502 when the mock runtime cannot be reached; 503 when preview is not
            configured on this deployment.
    """
    await run_in_threadpool(enforce_permission, db, auth_data, Resource.VERSIONS, Action.VIEW)
    if request.settings is not None:
        # A draft override is the caller asserting a configuration the version does not have, so it
        # is gated like an edit even though nothing is written.
        await run_in_threadpool(enforce_permission, db, auth_data, Resource.VERSIONS, Action.EDIT)

    existing = await run_in_threadpool(
        _get_version_for_mock_scenarios, project_id, version_record_id, auth_data["tenant_id"]
    )
    if not preview_is_configured():
        # Checked before any work: generating the version's OpenAPI document and building a bundle
        # only to discover there is nowhere to send them wastes the most expensive part of the call.
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED_DETAIL)
    _enforce_preview_rate_limit(str(auth_data["tenant_id"]), version_record_id)
    _enforce_preview_body_size(request.request.body)

    spec = await run_in_threadpool(_generated_spec_for_version, existing, tenant_slug, auth_data["tenant_id"])
    errors = validate_draft_settings(request.settings, spec)
    if errors:
        raise HTTPException(
            status_code=422,
            detail={"message": "Draft mock settings failed validation.", "errors": errors},
        )

    project_slug = str(existing.get("project_slug") or existing["project_id"])
    bundle = build_bundle(
        identity=BundleIdentity(
            tenant=tenant_slug,
            project=project_slug,
            version=str(existing["version_id"]),
            revision_id=str(existing["id"]),
            published=bool(existing.get("published")),
            protocol="openapi",
        ),
        spec=spec,
        mock_settings=effective_mock_settings(existing.get("mock_settings"), request.settings),
        # Deliberately unsigned: this bundle crosses one authenticated internal hop and is built
        # moments before it is rendered, so a signature would attest to nothing the shared token has
        # not already established. Content digests still travel and are verified on arrival.
        secret=None,
    )

    try:
        result = await request_mock_preview(
            bundle=bundle,
            request=request.request.model_dump(by_alias=True),
        )
    except MockPreviewUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except MockPreviewRejected as exc:
        # A refusal about the *caller's* payload is forwarded verbatim, so they see the structured
        # reason (a failed bundle verification lists its problems). Anything else — a rejected
        # service token, an internal fault — is a deployment problem the caller can do nothing
        # about and must not be told the details of, so it becomes a plain 502.
        if exc.status_code in FORWARDED_PREVIEW_STATUSES:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        logger.error("Mock preview runtime refused the render with %s: %s", exc.status_code, exc.detail)
        raise HTTPException(
            status_code=502,
            detail="The mock runtime refused to render this preview.",
        ) from exc
    except MockPreviewError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return VersionMockPreviewResponse.model_validate({**result, "draft": request.settings is not None})


def _stored_fixture_packs_response(mock_settings: Any, version_record_id: str) -> VersionMockFixturePacksResponse:
    """Build the fixture-packs response from a stored ``mock_settings`` value (#4745, PMR-2.2).

    Malformed stored entries never break the editor; they are omitted (the runtime skips them
    the same way) and logged.
    """
    stored = fixture_packs_from_storage(mock_settings)
    packs: Dict[str, MockFixturePackSpec] = {}
    for name, raw in stored.items():
        try:
            packs[name] = MockFixturePackSpec.model_validate(raw)
        except ValueError:
            logger.warning("Skipping malformed mock fixture pack %r on version %s", name, version_record_id)
    return VersionMockFixturePacksResponse(
        packs=packs,
        digests=fixture_pack_digests({name: stored[name] for name in packs}),
    )


def _capture_provenance_errors(proposed: Dict[str, Any], mock_settings: Any) -> List[str]:
    """Reject hand-written claims of capture provenance on a fixture pack (#4747, PMR-2.4).

    A pack's ``provenance`` block is the answer to "where did this fixture come from", and the
    runtime reports it verbatim on every listing and reset. A ``source: capture`` block that an
    author simply typed would turn that answer into a claim, so it is only accepted when it
    matches — byte for byte, in canonical form — what publishing captures already stored under the
    same pack name. Editing a capture-derived pack through the normal editor therefore keeps its
    provenance, and minting a fresh capture claim is impossible.

    Args:
        proposed: The proposed ``{name: pack}`` mapping.
        mock_settings: The version's current raw ``mock_settings``.

    Returns:
        One error sentence per pack that claims unearned capture provenance (empty when clean).
    """
    stored = fixture_packs_from_storage(mock_settings)
    errors: List[str] = []
    for name, pack in proposed.items():
        provenance = canonical_pack_provenance(pack.get("provenance") if isinstance(pack, dict) else None)
        if provenance.get("source") != "capture":
            continue
        current = stored.get(name)
        existing_provenance = canonical_pack_provenance(
            current.get("provenance") if isinstance(current, dict) else None
        )
        if provenance != existing_provenance:
            errors.append(
                f"Pack '{name}': capture provenance cannot be set by hand. Publish reviewed "
                "captures with POST .../mock/captures/publish instead."
            )
    return errors


@router.get("/{tenant_slug}/{project_id}/{version_record_id}/mock/fixture-packs")
def get_version_mock_fixture_packs(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> VersionMockFixturePacksResponse:
    """Return the version's mock fixture packs and their content digests (#4745, PMR-2.2)."""
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.VIEW)
    existing = _get_version_for_mock_scenarios(project_id, version_record_id, auth_data["tenant_id"])
    return _stored_fixture_packs_response(existing.get("mock_settings"), version_record_id)


@router.put("/{tenant_slug}/{project_id}/{version_record_id}/mock/fixture-packs")
def set_version_mock_fixture_packs(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    request: VersionMockFixturePacksRequest,
    dry_run: bool = _MOCK_DRY_RUN_QUERY,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> VersionMockFixturePacksResponse:
    """Replace the version's mock fixture packs (#4745, PMR-2.2).

    Packs are validated against the versioned fixture pack schema (format id and version, name
    shapes, collection path/resource rules, size caps) and stored canonically in
    ``versions.mock_settings`` under ``fixturePacks``, alongside the other mock knobs. The
    response echoes each pack's content digest — the identity a test asserts when it resets a
    session to the pack. An empty ``packs`` map clears them.

    With ``?dryRun=true`` nothing is written: the same validation runs and the response describes
    what *would* be stored (#5530, MSC-1.4).
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.EDIT)
    existing = _get_version_for_mock_scenarios(project_id, version_record_id, auth_data["tenant_id"])

    user_id = get_authenticated_user_id(auth_data)
    if not user_id:
        raise HTTPException(
            status_code=403,
            detail="Mock settings require user authentication (JWT token or API key with attribution)",
        )

    proposed = {
        name: spec.model_dump(by_alias=True, exclude_none=True)
        for name, spec in request.packs.items()
    }
    errors = validate_fixture_packs(proposed)
    errors.extend(_capture_provenance_errors(proposed, existing.get("mock_settings")))
    if errors:
        raise HTTPException(
            status_code=422,
            detail={"message": "Fixture packs failed validation.", "errors": errors},
        )

    storage = fixture_packs_to_storage(proposed)
    if dry_run:
        return _stored_fixture_packs_response({"fixturePacks": storage}, version_record_id)
    updated = db.set_version_mock_fixture_packs(
        version_record_id,
        auth_data["tenant_id"],
        user_id,
        packs=storage,
    )
    if not updated:
        raise HTTPException(
            status_code=403,
            detail="Only the version creator or a tenant administrator can change mock settings",
        )
    return _stored_fixture_packs_response(updated.get("mock_settings"), version_record_id)


def _stored_callbacks_response(mock_settings: Any, version_record_id: str) -> VersionMockCallbacksResponse:
    """Build the callbacks response from a stored ``mock_settings`` value (#4746, PMR-2.3).

    Malformed stored entries never break the editor; they are omitted (the runtime skips them the
    same way) and logged.
    """
    stored = callbacks_from_storage(mock_settings)
    callbacks: Dict[str, MockCallbackSpec] = {}
    for name, raw in stored.items():
        try:
            callbacks[name] = MockCallbackSpec.model_validate(raw)
        except ValueError:
            logger.warning("Skipping malformed mock callback %r on version %s", name, version_record_id)
    return VersionMockCallbacksResponse(
        callbacks=callbacks,
        digests=callback_digests({name: stored[name] for name in callbacks}),
    )


@router.get("/{tenant_slug}/{project_id}/{version_record_id}/mock/callbacks")
def get_version_mock_callbacks(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> VersionMockCallbacksResponse:
    """Return the version's mock callback definitions and their content digests (#4746, PMR-2.3)."""
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.VIEW)
    existing = _get_version_for_mock_scenarios(project_id, version_record_id, auth_data["tenant_id"])
    return _stored_callbacks_response(existing.get("mock_settings"), version_record_id)


@router.put("/{tenant_slug}/{project_id}/{version_record_id}/mock/callbacks")
def set_version_mock_callbacks(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    request: VersionMockCallbacksRequest,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> VersionMockCallbacksResponse:
    """Replace the version's mock callback definitions (#4746, PMR-2.3).

    Definitions are validated against the versioned callback schema *and* against this version's
    generated OpenAPI document: a trigger must name a real operation, a ``payloadSchema`` ``$ref``
    must resolve, every destination must be a safe absolute http(s) URL, and the retry schedule
    must stay inside its cost ceiling. Valid definitions are stored canonically in
    ``versions.mock_settings`` under ``callbacks``, alongside the other mock knobs, and travel
    inside portable mock bundles. The response echoes each definition's content digest — the
    identity a test asserts when it exercises the callback. An empty ``callbacks`` map clears them.
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.EDIT)
    existing = _get_version_for_mock_scenarios(project_id, version_record_id, auth_data["tenant_id"])

    user_id = get_authenticated_user_id(auth_data)
    if not user_id:
        raise HTTPException(
            status_code=403,
            detail="Mock settings require user authentication (JWT token or API key with attribution)",
        )

    proposed = {
        name: spec.model_dump(by_alias=True, exclude_none=True)
        for name, spec in request.callbacks.items()
    }
    spec = _generated_spec_for_version(existing, tenant_slug, auth_data["tenant_id"])
    errors = validate_mock_callbacks(proposed, spec)
    if errors:
        raise HTTPException(
            status_code=422,
            detail={"message": "Callback definitions failed validation.", "errors": errors},
        )

    storage = callbacks_to_storage(proposed)
    updated = db.set_version_mock_callbacks(
        version_record_id,
        auth_data["tenant_id"],
        user_id,
        callbacks=storage,
    )
    if not updated:
        raise HTTPException(
            status_code=403,
            detail="Only the version creator or a tenant administrator can change mock settings",
        )
    return _stored_callbacks_response(updated.get("mock_settings"), version_record_id)


# ==================================================================================================
# Guarded proxy capture (#4747, PMR-2.4)
# ==================================================================================================


def _capture_policy_response(
    mock_settings: Any,
    *,
    version_record_id: str,
    tenant_id: str,
) -> VersionMockCapturePolicyResponse:
    """Build the capture-policy response from a stored ``mock_settings`` value (#4747, PMR-2.4).

    Reports the policy, its digest, *why* capture is or is not live right now, and how many
    recorded exchanges are waiting in each review state — the four things an owner needs to answer
    "is my mock recording, and what has it recorded".
    """
    stored = capture_policy_from_storage(mock_settings)
    if not stored:
        return VersionMockCapturePolicyResponse(
            policy=None,
            digest=None,
            state="unconfigured",
            captures=db.count_mock_capture_exchanges(version_record_id, tenant_id),
        )
    canonical = canonical_capture_policy(stored)
    try:
        policy = MockCapturePolicySpec.model_validate(canonical)
    except ValueError:
        # A malformed stored blob never breaks the editor; it is reported as unconfigured and
        # logged, exactly as the runtime skips it.
        logger.warning("Skipping malformed mock capture policy on version %s", version_record_id)
        return VersionMockCapturePolicyResponse(
            policy=None,
            digest=None,
            state="unconfigured",
            captures=db.count_mock_capture_exchanges(version_record_id, tenant_id),
        )
    return VersionMockCapturePolicyResponse(
        policy=policy,
        digest=capture_policy_digest(canonical),
        state=capture_authorization_state(canonical, now=datetime.now(timezone.utc)),
        captures=db.count_mock_capture_exchanges(version_record_id, tenant_id),
    )


def _require_mock_owner(
    project_id: str, version_record_id: str, auth_data: Dict[str, Any]
) -> str:
    """Resolve the acting user and confirm they own this version's mock configuration.

    Capture grants, review decisions, and publication all change what a mock will record or serve,
    so they carry the same ownership rule as every other mock-settings write: the version creator
    or a tenant administrator, acting as an identifiable user.

    Args:
        project_id: The project that must own the version.
        version_record_id: The version record id.
        auth_data: The authentication context.

    Returns:
        The acting user id.

    Raises:
        HTTPException: 403 when the caller is anonymous or does not own the mock; 404 when the
            version does not exist in the project.
    """
    _get_version_for_mock_scenarios(project_id, version_record_id, auth_data["tenant_id"])
    user_id = get_authenticated_user_id(auth_data)
    if not user_id:
        raise HTTPException(
            status_code=403,
            detail="Mock settings require user authentication (JWT token or API key with attribution)",
        )
    if not db.user_owns_version_mock_settings(version_record_id, auth_data["tenant_id"], user_id):
        raise HTTPException(
            status_code=403,
            detail="Only the version creator or a tenant administrator can change mock settings",
        )
    return user_id


def _capture_summary(row: Dict[str, Any], *, include_exchange: bool) -> MockCaptureSummary:
    """Project one stored capture row into its API representation."""
    redactions = row.get("redactions")
    validation_errors = row.get("validation_errors")
    return MockCaptureSummary(
        id=str(row["id"]),
        upstream=str(row.get("upstream") or ""),
        allowlist_entry=str(row.get("allowlist_entry") or ""),
        policy_digest=str(row.get("policy_digest") or ""),
        captured_at=_isoformat(row.get("captured_at")),
        operation_key=row.get("operation_key"),
        method=str(row.get("request_method") or ""),
        path=str(row.get("request_path") or ""),
        status=int(row.get("status_code") or 0),
        digest=str(row.get("exchange_digest") or ""),
        redaction_count=int(row.get("redaction_count") or 0),
        redactions=redactions if isinstance(redactions, list) else [],
        schema_valid=row.get("schema_valid"),
        validation_errors=validation_errors if isinstance(validation_errors, list) else [],
        review_state=str(row.get("review_state") or "pending"),
        review_note=row.get("review_note"),
        published_pack=row.get("published_pack"),
        expires_at=_isoformat(row.get("expires_at")),
        exchange=row.get("exchange") if include_exchange else None,
    )


def _isoformat(value: Any) -> str:
    """Render a timestamp column as an ISO 8601 string (``""`` when absent)."""
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value) if value is not None else ""


@router.get("/{tenant_slug}/{project_id}/{version_record_id}/mock/capture-policy")
def get_version_mock_capture_policy(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> VersionMockCapturePolicyResponse:
    """Return the version's guarded proxy capture policy and its current state (#4747, PMR-2.4)."""
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.VIEW)
    existing = _get_version_for_mock_scenarios(project_id, version_record_id, auth_data["tenant_id"])
    return _capture_policy_response(
        existing.get("mock_settings"),
        version_record_id=version_record_id,
        tenant_id=auth_data["tenant_id"],
    )


@router.put("/{tenant_slug}/{project_id}/{version_record_id}/mock/capture-policy")
def set_version_mock_capture_policy(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    request: VersionMockCapturePolicyRequest,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> VersionMockCapturePolicyResponse:
    """Authorize (or switch off) guarded proxy capture for a version (#4747, PMR-2.4).

    Capture lets the hosted mock forward a request to a **real** upstream and record the exchange
    as a reviewable fixture candidate. Three things gate it, and this endpoint is where two of them
    are set:

    * **Explicit owner authorization.** The caller must own the mock (version creator or tenant
      administrator) and must set ``acknowledged`` — an affirmative statement that they are
      permitted to record traffic from these upstreams. The ``authorization`` block recording who
      they were, when, and when the grant lapses is stamped by the server; it is never accepted
      from the client, and it is clamped to at most ``MAX_AUTHORIZATION_HOURS``. Capture stops on
      its own when the grant expires.
    * **An upstream allowlist.** ``upstreams`` is the complete set of base URLs capture may ever
      fetch. A request whose path does not fall under one of them is refused rather than proxied,
      which is what keeps capture from becoming an SSRF pivot.

    The third gate — address-level SSRF policy, public addresses only, re-checked on every redirect
    hop — is enforced by the runtime at fetch time and cannot be configured away here.

    ``redaction`` adds rules on top of the always-on credential rules; it can never subtract from
    them. Sending ``enabled: false`` keeps the allowlist but stops recording.
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.EDIT)
    user_id = _require_mock_owner(project_id, version_record_id, auth_data)

    if request.enabled and not request.acknowledged:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Capture requires explicit authorization.",
                "errors": [
                    "Set 'acknowledged' to true to confirm you are permitted to record traffic "
                    "from the listed upstreams."
                ],
            },
        )
    if request.ttl_hours is not None and request.ttl_hours > MAX_AUTHORIZATION_HOURS:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Capture policy failed validation.",
                "errors": [
                    f"ttlHours may not exceed {MAX_AUTHORIZATION_HOURS}; renew the grant instead."
                ],
            },
        )

    proposed: Dict[str, Any] = {
        "enabled": bool(request.enabled),
        "upstreams": list(request.upstreams),
        "validateResponses": bool(request.validate_responses),
        "authorization": authorization_block(
            authorized_by=user_id,
            now=datetime.now(timezone.utc),
            ttl_hours=request.ttl_hours,
        ),
    }
    if request.redaction is not None:
        proposed["redaction"] = request.redaction.model_dump(by_alias=True, exclude_none=True)

    errors = validate_capture_policy(proposed)
    if errors:
        raise HTTPException(
            status_code=422,
            detail={"message": "Capture policy failed validation.", "errors": errors},
        )

    updated = db.set_version_mock_capture_policy(
        version_record_id,
        auth_data["tenant_id"],
        user_id,
        policy=capture_policy_to_storage(proposed),
    )
    if not updated:
        raise HTTPException(
            status_code=403,
            detail="Only the version creator or a tenant administrator can change mock settings",
        )
    return _capture_policy_response(
        updated.get("mock_settings"),
        version_record_id=version_record_id,
        tenant_id=auth_data["tenant_id"],
    )


@router.delete("/{tenant_slug}/{project_id}/{version_record_id}/mock/capture-policy")
def delete_version_mock_capture_policy(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> VersionMockCapturePolicyResponse:
    """Revoke guarded proxy capture entirely (#4747, PMR-2.4).

    Removes the policy — allowlist, authorization, redaction rules — so nothing can be recorded
    until a new grant is made. Already-recorded exchanges are deliberately left alone: revoking
    permission to record must not destroy the evidence of what was recorded. Discard those
    explicitly with ``DELETE .../mock/captures``.
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.EDIT)
    user_id = _require_mock_owner(project_id, version_record_id, auth_data)
    updated = db.set_version_mock_capture_policy(
        version_record_id, auth_data["tenant_id"], user_id, policy=None
    )
    if not updated:
        raise HTTPException(
            status_code=403,
            detail="Only the version creator or a tenant administrator can change mock settings",
        )
    return _capture_policy_response(
        updated.get("mock_settings"),
        version_record_id=version_record_id,
        tenant_id=auth_data["tenant_id"],
    )


@router.get("/{tenant_slug}/{project_id}/{version_record_id}/mock/captures")
def list_version_mock_captures(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    state: Optional[Literal["pending", "approved", "rejected", "published"]] = Query(
        default=None, description="Filter by review state."
    ),
    limit: int = limit_query(),
    cursor: Optional[str] = cursor_query(),
    offset: int = offset_query(),
    include_exchange: bool = Query(
        default=False,
        alias="includeExchange",
        description="Include each capture's full redacted document, not only its summary.",
    ),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> VersionMockCapturesResponse:
    """List the exchanges guarded capture has recorded for this version (#4747, PMR-2.4).

    This is the review queue. Every entry is already redacted — the runtime never stores anything
    else — and carries the full list of redaction decisions plus the provenance of the fetch, so a
    reviewer can see what was removed and where the data came from before approving anything.

    Pages by `cursor`: pass the previous page's `nextCursor` until `hasMore` is false (#7196).

    Args:
        tenant_slug: The tenant in the URL.
        project_id: The project owning the version.
        version_record_id: The ``versions.id`` UUID whose mock recorded the captures.
        state: Only captures in this review state.
        limit: Page size.
        cursor: Where the page starts (``nextCursor`` of the previous page).
        offset: Captures to skip (deprecated).
        include_exchange: Include each capture's full redacted document.
        auth_data: The authenticated principal.

    Returns:
        The page of captures, whether another follows, and the live counts by review state.

    Raises:
        HTTPException: 400 for a malformed cursor, 403 without ``versions:view``, 404 for an
            unknown version.
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.VIEW)
    after = parse_time_id_cursor(cursor)
    _get_version_for_mock_scenarios(project_id, version_record_id, auth_data["tenant_id"])
    rows = db.list_mock_capture_exchanges(
        version_record_id,
        auth_data["tenant_id"],
        review_state=state,
        limit=limit + 1,
        offset=offset,
        cursor=after,
    )
    page = page_of(rows, limit, time_id_key("captured_at"))
    return VersionMockCapturesResponse(
        captures=[_capture_summary(row, include_exchange=include_exchange) for row in page.items],
        counts=db.count_mock_capture_exchanges(version_record_id, auth_data["tenant_id"]),
        has_more=page.has_more,
        next_cursor=page.next_cursor,
    )


@router.post("/{tenant_slug}/{project_id}/{version_record_id}/mock/captures/review")
def review_version_mock_captures(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    request: VersionMockCaptureReviewRequest,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> VersionMockCaptureReviewResponse:
    """Approve or reject recorded exchanges (#4747, PMR-2.4).

    Nothing a capture recorded reaches a fixture pack without passing through here first. A capture
    already published is never re-decided: the pack that carries its provenance would otherwise be
    left claiming a source that disowns it.
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.EDIT)
    user_id = _require_mock_owner(project_id, version_record_id, auth_data)
    if not request.capture_ids:
        raise HTTPException(status_code=422, detail="captureIds must name at least one capture.")

    reviewed = db.review_mock_capture_exchanges(
        version_record_id,
        auth_data["tenant_id"],
        user_id,
        capture_ids=request.capture_ids,
        review_state="approved" if request.decision == "approve" else "rejected",
        note=request.note,
    )
    return VersionMockCaptureReviewResponse(
        reviewed=reviewed,
        counts=db.count_mock_capture_exchanges(version_record_id, auth_data["tenant_id"]),
    )


@router.post("/{tenant_slug}/{project_id}/{version_record_id}/mock/captures/publish")
def publish_version_mock_captures(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    request: VersionMockCapturePublishRequest,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> VersionMockCapturePublishResponse:
    """Convert approved captures into a fixture pack (#4747, PMR-2.4).

    The publish half of "review before publish": only captures an owner has explicitly **approved**
    are converted, and the resulting pack is stamped with a ``provenance`` block naming the
    upstreams it drew from, how many captures went into it, and how many redactions were applied.
    That block is what the runtime reports back on every pack listing and session reset, so a
    fixture replayed months later still says where it came from.

    Successful JSON responses whose operation identifies a CRUD collection become session seed
    resources; everything else becomes named template fixture data. Anything that could not be
    converted is reported in ``notes`` rather than dropped silently. Publishing to an existing pack
    name replaces that pack.
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.EDIT)
    user_id = _require_mock_owner(project_id, version_record_id, auth_data)

    pack_name = request.pack_name.strip()
    if not PACK_NAME_PATTERN.match(pack_name):
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Fixture pack name is invalid.",
                "errors": [f"Pack names must match {PACK_NAME_PATTERN.pattern}."],
            },
        )

    page_size = 500
    approved = db.list_mock_capture_exchanges(
        version_record_id,
        auth_data["tenant_id"],
        review_state="approved",
        limit=page_size,
    )
    truncated = len(approved) == page_size
    if request.capture_ids:
        wanted = set(request.capture_ids)
        approved = [row for row in approved if str(row["id"]) in wanted]
    if not approved:
        raise HTTPException(
            status_code=409,
            detail="No approved captures to publish; approve captures before publishing them.",
        )

    approved_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    pack, notes = fixture_pack_from_captures(
        [row["exchange"] for row in approved if isinstance(row.get("exchange"), dict)],
        description=request.description,
        approved_by=user_id,
        approved_at=approved_at,
    )
    if truncated:
        # Never truncate silently: a partial publication that reads as complete is how a fixture
        # pack ends up quietly missing half the traffic it claims to represent.
        notes.append(
            f"Only the {page_size} most recent approved captures were considered; "
            "publish again to convert the rest."
        )

    existing = _get_version_for_mock_scenarios(project_id, version_record_id, auth_data["tenant_id"])
    packs = fixture_packs_from_storage(existing.get("mock_settings"))
    packs[pack_name] = pack
    errors = validate_fixture_packs(packs)
    if errors:
        raise HTTPException(
            status_code=422,
            detail={"message": "The converted fixture pack failed validation.", "errors": errors},
        )

    updated = db.set_version_mock_fixture_packs(
        version_record_id,
        auth_data["tenant_id"],
        user_id,
        packs=fixture_packs_to_storage(packs),
    )
    if not updated:
        raise HTTPException(
            status_code=403,
            detail="Only the version creator or a tenant administrator can change mock settings",
        )

    published = db.mark_mock_captures_published(
        version_record_id,
        auth_data["tenant_id"],
        capture_ids=[str(row["id"]) for row in approved],
        pack_name=pack_name,
    )
    return VersionMockCapturePublishResponse(
        pack_name=pack_name,
        digest=fixture_pack_digest(pack),
        published=published,
        notes=notes,
        provenance=MockFixturePackProvenanceSpec.model_validate(pack["provenance"]),
    )


@router.delete("/{tenant_slug}/{project_id}/{version_record_id}/mock/captures")
def delete_version_mock_captures(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    state: Optional[Literal["pending", "approved", "rejected", "published"]] = Query(
        default=None, description="Discard only captures in this review state."
    ),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Discard recorded exchanges (#4747, PMR-2.4).

    Recorded traffic is the one thing here that should never accumulate: this removes it outright
    rather than flagging it. Captures also expire on their own; this is the manual path for an
    owner who wants them gone now.
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.EDIT)
    _require_mock_owner(project_id, version_record_id, auth_data)
    removed = db.delete_mock_capture_exchanges(
        version_record_id, auth_data["tenant_id"], review_state=state
    )
    return {
        "deleted": removed,
        "counts": db.count_mock_capture_exchanges(version_record_id, auth_data["tenant_id"]),
    }


def _bundle_filename(project_slug: str, version_label: str) -> str:
    """Build the bundle download filename, stripped to header-safe characters (#4741, PMR-1.1).

    Version labels are free text, so every character outside ``[A-Za-z0-9._-]`` is replaced with an
    underscore; a quote or newline reaching a ``Content-Disposition`` header would otherwise let a
    label break out of the header.

    Args:
        project_slug: The project slug.
        version_label: The version label (e.g. ``"1.0.0"``).

    Returns:
        A safe ``<project>-<version>-mock-bundle.json`` filename.
    """
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", f"{project_slug}-{version_label}")
    return f"{safe}-mock-bundle.json"


@router.get("/{tenant_slug}/{project_id}/{version_record_id}/mock/bundle")
def get_version_mock_bundle(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    response: Response,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Export the version's portable mock bundle (#4741, PMR-1.1).

    The bundle pins the version snapshot (its generated OpenAPI document), the portable subset of
    ``versions.mock_settings`` (scenarios and chaos knobs), and fixture digests into one
    self-contained, signed JSON document that apiome-mock can serve offline — in CI, on a laptop,
    or inside an air-gapped network.

    The document is deterministic: exporting the same version with the same settings always yields
    the same ``manifestDigest``, which is the identifier release proofs attach (PMR-3.2). Tenant
    credentials never travel: only allowlisted settings keys are bundled, and credential-shaped
    fields inside them are dropped and listed in ``manifest.redactions``.

    Args:
        tenant_slug: The tenant slug.
        project_id: The project ID that must own the version.
        version_record_id: The version record ID (UUID) to export.
        response: Injected so the export can advertise a download filename.
        auth_data: Authentication context; requires ``versions:view``.

    Returns:
        The bundle document (``bundleFormat``, ``manifest``, ``manifestDigest``, ``signature``,
        ``spec``, ``settings``, ``fixtures``).

    Raises:
        HTTPException: 404 when the version does not exist in the project, 409 when mock serving
            is not enabled for the version.
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.VIEW)
    existing = _get_version_for_mock_scenarios(project_id, version_record_id, auth_data["tenant_id"])

    if not existing.get("mock_enabled"):
        raise HTTPException(
            status_code=409,
            detail="Mock serving is not enabled for this version; enable it before exporting a bundle.",
        )

    project_slug = str(existing.get("project_slug") or existing["project_id"])
    version_label = str(existing["version_id"])
    bundle = build_bundle(
        identity=BundleIdentity(
            tenant=tenant_slug,
            project=project_slug,
            version=version_label,
            revision_id=str(existing["id"]),
            published=bool(existing.get("published")),
            protocol="openapi",
        ),
        spec=_generated_spec_for_version(existing, tenant_slug, auth_data["tenant_id"]),
        mock_settings=existing.get("mock_settings"),
        secret=settings.mock_bundle_signing_secret,
    )
    response.headers["Content-Disposition"] = (
        f'attachment; filename="{_bundle_filename(project_slug, version_label)}"'
    )
    return bundle


@router.post("/{tenant_slug}/{project_id}/{version_record_id}/unpublish")
def unpublish_version(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    background_tasks: BackgroundTasks,
    body: Optional[VersionUnpublishRequest] = Body(default=None),
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> VersionUnpublishResponse:
    """
    Unpublish a version: return it to draft, record why, move its tags, notify subscribers.

    Only the version creator or a tenant administrator can unpublish a version (#3213):

    * ``reason`` is stored as ``unpublishReason`` (with ``unpublishedAt`` / ``unpublishedBy``)
      and sent in the ``version.unpublished`` webhook.
    * Unless ``keepTags``, every version tag on the revision moves to the project's
      next-most-recent published revision, in the same transaction. Immutable tags, protected
      tags (for a non-administrator) and tags with nowhere to go stay, listed in ``tagsKept``.
    * A ``version.unpublished`` push-webhook event goes to every active subscription unless
      ``silent`` — which only a tenant administrator may ask for (403 ``silent_requires_admin``).
    * ``dryRun`` returns the same plan without writing anything.

    An empty body behaves as before #3213, plus the tag move and the webhook.

    Args:
        tenant_slug: The tenant slug
        project_id: The project ID
        version_record_id: The version record ID
        background_tasks: Runs the webhook fan-out after the response
        body: Optional reason / silent / keepTags / dryRun
        auth_data: Authentication data (injected by dependency)

    Returns:
        The unpublished version, with ``tagsMoved``, ``tagsKept``, ``notify`` and
        ``webhookSubscribers``
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.PUBLISH)
    request = body or VersionUnpublishRequest()
    tenant_id = auth_data['tenant_id']
    # Check if version exists
    existing = db.get_version_by_id(version_record_id, tenant_id)
    if not existing:
        raise HTTPException(
            status_code=404,
            detail=f"Version not found: {version_record_id}"
        )

    # Verify version belongs to the specified project
    if existing['project_id'] != project_id:
        raise HTTPException(
            status_code=404,
            detail=f"Version not found in project: {project_id}"
        )

    if not existing.get('published'):
        raise HTTPException(
            status_code=400,
            detail="Version is not published"
        )

    # Get user_id from auth data
    user_id = get_authenticated_user_id(auth_data)
    if not user_id:
        raise HTTPException(
            status_code=403,
            detail="Unpublishing requires user authentication (JWT token)"
        )

    is_admin = db.is_user_tenant_admin(tenant_id, user_id)
    if request.silent and not is_admin:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "silent_requires_admin",
                "message": "Only a tenant administrator can unpublish without notifying webhook subscribers.",
            },
        )

    reason = (request.reason or "").strip() or None
    versions = db.get_versions_for_project(project_id, tenant_id)
    target = previous_published(versions, version_record_id)
    plan = plan_tag_moves(
        db.list_version_tags_for_project(project_id, tenant_id),
        version_record_id,
        target,
        keep_tags=request.keep_tags,
        is_admin=is_admin,
    )
    notify = not request.silent
    summary: Dict[str, Any] = {
        "dry_run": request.dry_run,
        "tags_kept": plan.kept,
        "previous_published_version_id": str(target["id"]) if target else None,
        "previous_published_version_label": target.get("version_id") if target else None,
        "published_versions_remaining": sum(
            1 for v in versions if v.get("published") and str(v.get("id")) != version_record_id
        ),
        "notify": notify,
        "webhook_subscribers": count_active_subscriptions(db, tenant_id) if notify else 0,
    }

    if request.dry_run:
        if existing.get("creator_id") != user_id and not is_admin:
            raise HTTPException(
                status_code=403,
                detail="Only the version creator or a tenant administrator can unpublish this version"
            )
        return VersionUnpublishResponse(**{**existing, **summary, "tags_moved": plan.moves})

    result = db.unpublish_version(
        version_record_id, tenant_id, user_id, reason=reason, tag_moves=plan.moves
    )

    if not result:
        raise HTTPException(
            status_code=403,
            detail="Only the version creator or a tenant administrator can unpublish this version"
        )

    moved_ids = set(result["moved_tag_ids"])
    tags_moved = [m for m in plan.moves if m["id"] in moved_ids]
    version = result["version"]
    if notify:
        background_tasks.add_task(
            notify_version_unpublished,
            db,
            tenant_id=tenant_id,
            payload=build_unpublish_notification(
                project_id=project_id,
                version_record_id=version_record_id,
                version_label=version.get("version_id"),
                actor_id=user_id,
                reason=reason,
                unpublished_at=version.get("unpublished_at"),
                tags_moved=tags_moved,
            ),
        )
    return VersionUnpublishResponse(**{**version, **summary, "tags_moved": tags_moved})


def _freeze_target(
    tenant_slug: str, project_id: str, version_record_id: str, auth_data: Dict[str, Any]
) -> Tuple[Dict[str, Any], str, bool]:
    """The version a freeze route acts on, the caller's user id, and whether they are an admin.

    Raises 404 for a version outside the project and 403 without a user session.
    """
    existing = db.get_version_by_id(version_record_id, auth_data["tenant_id"])
    if not existing:
        raise HTTPException(status_code=404, detail=f"Version not found: {version_record_id}")
    if existing["project_id"] != project_id:
        raise HTTPException(status_code=404, detail=f"Version not found in project: {project_id}")
    user_id = get_authenticated_user_id(auth_data)
    if not user_id:
        raise HTTPException(
            status_code=403,
            detail="Freeze schema requires user authentication (JWT token)"
        )
    return existing, user_id, bool(db.is_user_tenant_admin(auth_data["tenant_id"], user_id))


def _freeze_response(existing: Dict[str, Any], body: Dict[str, Any]) -> FreezeSchemaResponse:
    return FreezeSchemaResponse(
        version_id=str(existing["id"]), version_label=existing.get("version_id"), **body
    )


@router.post("/{tenant_slug}/{project_id}/{version_record_id}/freeze-schema")
def freeze_version_schema(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    body: Optional[FreezeSchemaRequest] = Body(default=None),
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> FreezeSchemaResponse:
    """
    Freeze a published version's OpenAPI document (#3214).

    Stores the exact bytes ``GET /v1/schema/{tenant}/{project}/{version}`` serves now; while frozen,
    that route returns them verbatim, so later edits to the version's classes, properties and paths
    do not change the downloaded document. The bytes are written to the document store as the
    version's ``frozen_schema`` object (COA-5.5, #7081). Also captures the class schemas into
    ``apiome.class_schema`` when the version has none yet (the pre-#3214 behaviour).

    * Only **published** versions can be frozen (409 ``version_not_published``).
    * A version already frozen is 409 ``already_frozen`` (with its SHA-256).
    * ``dryRun`` returns the snapshot that would be stored without writing anything.
    * Only the version creator or a tenant administrator can freeze.

    Returns:
        ``frozen``, ``sha256``, ``sizeBytes``, ``snapshotUrl`` and the class / property / path counts.
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.EDIT)
    request = body or FreezeSchemaRequest()
    existing, user_id, is_admin = _freeze_target(tenant_slug, project_id, version_record_id, auth_data)
    if existing.get("creator_id") != user_id and not is_admin:
        raise HTTPException(
            status_code=403,
            detail="Only the version creator or a tenant administrator can freeze schema for this version"
        )
    if not existing.get("published"):
        raise HTTPException(
            status_code=409,
            detail={
                "code": CODE_NOT_PUBLISHED,
                "message": "Only a published version can be frozen. Publish it first.",
            },
        )
    label = str(existing.get("version_id"))
    url = snapshot_url(tenant_slug, existing.get("project_slug") or "", label)
    stored = db.get_spec_snapshot(version_record_id)
    if stored:
        raise HTTPException(
            status_code=409,
            detail={
                "code": CODE_ALREADY_FROZEN,
                "message": f"{label} is already frozen.",
                "sha256": str(stored["sha256"]).strip(),
            },
        )
    version_row = db.get_version_by_slugs(tenant_slug, existing.get("project_slug") or "", label)
    if not version_row:
        raise HTTPException(status_code=404, detail=f"Version not found: {version_record_id}")
    spec, counts = build_live_spec(db, version_row, tenant_slug, existing.get("project_slug") or "", label)
    content = render_spec_bytes(spec)
    if request.dry_run:
        plan = summarize(content=content, counts=counts, url=url, frozen=False, dry_run=True)
        return _freeze_response(existing, plan)

    if not db.version_has_class_schema(version_record_id):
        db.freeze_version_schema(version_record_id, auth_data["tenant_id"], user_id)
    row = db.insert_spec_snapshot(
        version_record_id,
        content=content,
        sha256=sha256_hex(content),
        class_count=counts.classes,
        property_count=counts.properties,
        path_count=counts.paths,
        frozen_by=user_id,
    )
    if not row:
        raise HTTPException(
            status_code=409,
            detail={"code": CODE_ALREADY_FROZEN, "message": f"{label} is already frozen."},
        )
    # COA-5.5 (#7081): the bytes become the version's frozen_schema object in the document store.
    # The row is written first, so a lost freeze race never links an object. With an s3 or
    # filesystem store the row then keeps the metadata only; with the db backend, or when the
    # store did not take the bytes, the row keeps them.
    if store_frozen_schema(auth_data["tenant_id"], version_record_id, content) and not legacy_source_columns_kept():
        db.clear_spec_snapshot_content(version_record_id)
    frozen = summarize(content=content, counts=counts, url=url, frozen=True, snapshot_row=row)
    return _freeze_response(existing, frozen)


@router.get("/{tenant_slug}/{project_id}/{version_record_id}/freeze-schema")
def get_version_freeze_status(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> FreezeSchemaResponse:
    """
    Whether a version is frozen, with the snapshot's SHA-256, size, counts and download count (#3214).
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.VIEW)
    existing = db.get_version_by_id(version_record_id, auth_data["tenant_id"])
    if not existing or existing["project_id"] != project_id:
        raise HTTPException(status_code=404, detail=f"Version not found: {version_record_id}")
    label = str(existing.get("version_id"))
    url = snapshot_url(tenant_slug, existing.get("project_slug") or "", label)
    stored = db.get_spec_snapshot(version_record_id)
    if not stored:
        return _freeze_response(existing, {"frozen": False, "snapshot_url": url})
    return _freeze_response(existing, row_summary(stored, url, frozen=True))


@router.delete("/{tenant_slug}/{project_id}/{version_record_id}/freeze-schema")
def unfreeze_version_schema(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    force: bool = Query(
        False, description="Unfreeze although the snapshot has been downloaded (tenant administrators only)."
    ),
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> FreezeSchemaResponse:
    """
    Unfreeze a version: delete its snapshot so ``/v1/schema`` is generated live again (#3214).

    * 404 ``not_frozen`` when the version has no snapshot.
    * 409 ``snapshot_downloaded`` once the snapshot has been fetched — a consumer may depend on it —
      unless ``force=true``, which only a tenant administrator may pass (403
      ``force_unfreeze_requires_admin``).
    * Only the version creator or a tenant administrator can unfreeze.

    Returns:
        The removed snapshot's details, with ``frozen: false``.
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.EDIT)
    existing, user_id, is_admin = _freeze_target(tenant_slug, project_id, version_record_id, auth_data)
    label = str(existing.get("version_id"))
    stored = db.get_spec_snapshot(version_record_id)
    if not stored:
        raise HTTPException(
            status_code=404, detail={"code": CODE_NOT_FROZEN, "message": f"{label} is not frozen."}
        )
    refusal = unfreeze_refusal(
        int(stored.get("download_count") or 0),
        force=force,
        is_admin=is_admin,
        is_owner=existing.get("creator_id") == user_id,
    )
    if refusal:
        raise HTTPException(status_code=refusal[0], detail=refusal[1])
    removed = db.delete_spec_snapshot(version_record_id)
    if not removed:
        raise HTTPException(
            status_code=404, detail={"code": CODE_NOT_FROZEN, "message": f"{label} is not frozen."}
        )
    url = snapshot_url(tenant_slug, existing.get("project_slug") or "", label)
    return _freeze_response(existing, row_summary(removed, url, frozen=False))


@router.delete("/{tenant_slug}/{project_id}/{version_record_id}")
def delete_version(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> Dict[str, str]:
    """
    Delete a version (soft delete).

    Supports authentication via JWT token or API key.

    Args:
        tenant_slug: The tenant slug
        project_id: The project ID
        version_record_id: The version record ID
        auth_data: Authentication data (injected by dependency)

    Returns:
        Success message
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.DELETE)
    # Check if version exists
    existing = db.get_version_core(version_record_id, auth_data['tenant_id'])
    if not existing:
        raise HTTPException(
            status_code=404,
            detail=f"Version not found: {version_record_id}"
        )

    # Verify version belongs to the specified project
    if existing['project_id'] != project_id:
        raise HTTPException(
            status_code=404,
            detail=f"Version not found in project: {project_id}"
        )

    uid = get_authenticated_user_id(auth_data)
    success, err = db.delete_version(version_record_id, auth_data["tenant_id"], uid)

    if not success:
        if err == "not_found":
            raise HTTPException(status_code=404, detail=f"Version not found: {version_record_id}")
        if err == "forbidden":
            raise HTTPException(
                status_code=403,
                detail="Only the version creator or a tenant admin can delete this version",
            )
        if err == "revision_locked":
            raise HTTPException(
                status_code=403,
                detail="This revision is locked by policy and cannot be deleted",
            )
        raise HTTPException(status_code=500, detail="Failed to delete version")

    # COA-5.10: delete the stored documents no live revision uses any more (best-effort; the
    # lifecycle job collects anything left after its grace period).
    from .document_lifecycle import release_versions_safely

    release_versions_safely(db, [version_record_id])
    return {"message": f"Version '{existing['version_id']}' deleted successfully"}
