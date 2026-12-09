---
title: "Versions"
description: "REST endpoints tagged versions: 71 operations."
sidebar_position: 125
tags: [rest, reference]
generated: apiome-rest/scripts/generate_rest_reference_docs.py
---

<!-- GENERATED FILE — do not edit by hand.
     Regenerate with: cd apiome-rest && uv run python scripts/generate_rest_reference_docs.py -->

Generated from `apiome-rest/openapi.yaml` (API version **1.775.14**) — do not edit by hand. How to authenticate is on the [REST API reference](./index.mdx#authentication).

Tag: `versions` · 71 operations

## `GET /v1/versions/{tenant_slug}/sunset-timeline` {#get-sunset-timeline-v1-versions-tenant-slug-sunset-timeline-get}

**Get Sunset Timeline**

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

Operation id: `get_sunset_timeline_v1_versions__tenant_slug__sunset_timeline_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `projectId` | query | string or null | no | Query parameter: project id. |
| `limit` | query | integer | no | Page size. At most 1000. |
| `offset` | query | integer | no | Entries to skip. The timeline is ordered by a date computed from each revision's metadata, so it pages by offset; at most 10,000. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get sunset timeline. | `application/json` [`SunsetTimelineResponse`](#schema-sunsettimelineresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}` {#list-versions-v1-versions-tenant-slug-project-id-get}

**List Versions**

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

Operation id: `list_versions_v1_versions__tenant_slug___project_id__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `lifecycle` | query | string or null | no | Filter catalog/history by revision lifecycle tag (#739): stable, beta, deprecated, archived. |
| `q` | query | string or null | no | Search revision note, changelog, full commit message body, and commit author (case-insensitive, #2579). |
| `creatorId` | query | string or null | no | Filter by creator user id (#2579). |
| `createdAfter` | query | string (date-time) or null | no | Include revisions with created_at on or after this instant (ISO 8601, #2579). |
| `createdBefore` | query | string (date-time) or null | no | Include revisions with created_at on or before this instant (ISO 8601, #2579). |
| `limit` | query | integer | no | Page size. At most 200. |
| `cursor` | query | string or null | no | Opaque cursor from the previous page (`next_cursor`, or the `X-Next-Cursor` header). Omit for the first page. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list versions. | `application/json` array of [`VersionSchema`](#schema-versionschema) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}` {#create-version-v1-versions-tenant-slug-project-id-post}

**Create Version**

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

Operation id: `create_version_v1_versions__tenant_slug___project_id__post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for create version.

- `application/json` — [`VersionCreateRequest`](#schema-versioncreaterequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for create version. | `application/json` [`VersionSchema`](#schema-versionschema) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/by-version/{version_id}` {#get-version-by-version-id-v1-versions-tenant-slug-project-id-by-version-version-id-get}

**Get Version By Version Id**

Get a specific version by version ID string (e.g., '1.0.0').

Supports authentication via JWT token or API key.
Successor resolution (#749) matches ``GET .../{version_record_id}``.
Pull payload selection (#2591) matches ``GET .../{version_record_id}``.
Delta pull (#2592) matches ``GET .../{version_record_id}``.

Operation id: `get_version_by_version_id_v1_versions__tenant_slug___project_id__by_version__version_id__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_id` | path | string | yes | Version identifier or semantic version label, depending on the route. |
| `successorResolution` | query | enum `"none"`, `"resolve"`, `"redirect"` | no | none: return the requested revision only. resolve: follow metadata.successorRevisionId (same project, #748); JSON body is the final revision; see X-Apiome-* response headers. redirect: HTTP 307 to this path with the final revision id and successorResolution=none. |
| `auditSuccessorResolution` | query | boolean | no | When true, emit version_protection_audit for successor resolution (#749). |
| `includeSections` | query | string or null | no | Comma-separated pull payload sections to include (#2591). Always includes id, project_id, and version_id. Mutually exclusive with excludeSections. Sections: core, commit, publish, lineage, governance, creator, project, timestamps. |
| `excludeSections` | query | string or null | no | Comma-separated sections to omit from the pull body (#2591). Core identifiers cannot be removed. Mutually exclusive with includeSections. |
| `sinceRevisionId` | query | string or null | no | When set, the JSON body includes schemaPullDelta with changed OpenAPI components.schemas entities since this revision (#2592). Must be the resolved head revision or an ancestor in the revision parent graph. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Full VersionSchema, or JSON with includeSections/excludeSections (#2591), or JSON with schemaPullDelta when sinceRevisionId is set (#2592). | `application/json` [`VersionSchema`](#schema-versionschema) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/fork` {#fork-version-from-revision-v1-versions-tenant-slug-project-id-fork-post}

**Fork Version From Revision**

Fork a schema version line into this project from a source revision in another project (sandbox / provenance).

Not the same as a named branch within one project (#500): fork is cross-project isolation with recorded lineage.
The forked revision's quality/lint score is captured after the response is sent (#5259).

Copies the source revision's classes and their properties (not its paths). A ``versionId``
the target project already has is ``409`` with ``detail.code`` ``version_exists`` (#3211).

Operation id: `fork_version_from_revision_v1_versions__tenant_slug___project_id__fork_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for fork version from revision.

- `application/json` — [`VersionForkRequest`](#schema-versionforkrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for fork version from revision. | `application/json` [`VersionSchema`](#schema-versionschema) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/merge-sessions/{merge_session_id}` {#get-merge-session-v1-versions-tenant-slug-project-id-merge-sessions-merge-session-id-get}

**Get Merge Session**

Load persisted merge session and status transition history (#2573).

Operation id: `get_merge_session_v1_versions__tenant_slug___project_id__merge_sessions__merge_session_id__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `merge_session_id` | path | string | yes | Path parameter identifying the merge session id segment. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get merge session. | `application/json` object |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PATCH /v1/versions/{tenant_slug}/{project_id}/merge-sessions/{merge_session_id}` {#patch-merge-session-status-v1-versions-tenant-slug-project-id-merge-sessions-merge-session-id-patch}

**Patch Merge Session Status**

Transition merge session status with audited events (#2573).

Operation id: `patch_merge_session_status_v1_versions__tenant_slug___project_id__merge_sessions__merge_session_id__patch`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `merge_session_id` | path | string | yes | Path parameter identifying the merge session id segment. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for patch merge session status.

- `application/json` — [`MergeSessionStatusPatchRequest`](#schema-mergesessionstatuspatchrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for patch merge session status. | `application/json` object |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/merge-sessions/{merge_session_id}/conflicts` {#list-merge-session-conflicts-route-v1-versions-tenant-slug-project-id-merge-sessions-merge-session-id-conflicts-get}

**List Merge Session Conflicts Route**

List conflict rows for a merge session (#2573).

Operation id: `list_merge_session_conflicts_route_v1_versions__tenant_slug___project_id__merge_sessions__merge_session_id__conflicts_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `merge_session_id` | path | string | yes | Path parameter identifying the merge session id segment. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list merge session conflicts route. | `application/json` object |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/revision-graph/history` {#get-revision-history-window-v1-versions-tenant-slug-project-id-revision-graph-history-get}

**Get Revision History Window**

The history window behind the revision graph: everything within ``depth`` of the tips (#2593).

One request returns the whole window — revisions with both parent ids and their distance —
so the graph needs no request per revision.

Operation id: `get_revision_history_window_v1_versions__tenant_slug___project_id__revision_graph_history_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `tip` | query | array of string or null | no | Revision ids to start from (repeatable); every branch tip when omitted. |
| `depth` | query | integer | no | Parent steps to walk. |
| `limit` | query | integer | no | Most revisions to return. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get revision history window. | `application/json` [`RevisionHistoryWindowResponse`](#schema-revisionhistorywindowresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/revision-graph/merge-base` {#get-revision-merge-base-v1-versions-tenant-slug-project-id-revision-graph-merge-base-get}

**Get Revision Merge Base**

``mergeBase(revA, revB)``: the best common ancestor of two revisions, or null (#2593).

Of the common ancestors that are an ancestor of no other common ancestor, the most recently
created is the merge base; all of them are listed as ``candidates`` (more than one only in a
criss-cross history). Disjoint histories return ``mergeBase: null`` and ``disjoint: true``.

Operation id: `get_revision_merge_base_v1_versions__tenant_slug___project_id__revision_graph_merge_base_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `a` | query | string | yes | One revision id. |
| `b` | query | string | yes | The other revision id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get revision merge base. | `application/json` [`RevisionMergeBaseResponse`](#schema-revisionmergebaseresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/timeline` {#get-project-timeline-v1-versions-tenant-slug-project-id-timeline-get}

**Get Project Timeline**

The project's activity timeline, newest first (#2594).

Each event that concerns a revision carries ``revisionId`` and ``links`` to that revision, its
ancestors in the revision DAG and this timeline filtered to it.

Operation id: `get_project_timeline_v1_versions__tenant_slug___project_id__timeline_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `revisionId` | query | string or null | no | Only events that concern this revision. |
| `kind` | query | array of string or null | no | publish, merge, tag, protection or other (repeatable or comma-separated). |
| `actorId` | query | string or null | no | Only events by this user. |
| `since` | query | string or null | no | Inclusive lower bound on occurredAt (ISO 8601). |
| `until` | query | string or null | no | Inclusive upper bound on occurredAt (ISO 8601). |
| `limit` | query | integer | no | Page size. |
| `cursor` | query | string or null | no | nextCursor from the previous page. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get project timeline. | `application/json` [`ProjectTimelineResponse`](#schema-projecttimelineresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/version-branches` {#list-version-branches-v1-versions-tenant-slug-project-id-version-branches-get}

**List Version Branches**

List named version branches for a project, by name (Studio BFF / git menu).

The body is a JSON array of at most ``limit`` branches (1,000 at most). The ``X-Has-More``
response header says whether more exist and ``X-Next-Cursor`` carries the ``cursor`` of the
next page (#7196).

Args:
    tenant_slug: The tenant in the URL.
    project_id: The project whose branches are listed.
    response: The outgoing response (paging headers are set on it).
    limit: Page size.
    cursor: Where the page starts (the previous page's ``X-Next-Cursor``).
    auth_data: The authenticated principal.

Returns:
    One page of branches.

Raises:
    HTTPException: 400 for a malformed cursor; 404 when the project is unknown.

Operation id: `list_version_branches_v1_versions__tenant_slug___project_id__version_branches_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `limit` | query | integer | no | Page size. At most 1000. |
| `cursor` | query | string or null | no | Opaque cursor from the previous page (`next_cursor`, or the `X-Next-Cursor` header). Omit for the first page. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list version branches. | `application/json` array of object |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/version-branches` {#create-version-branch-v1-versions-tenant-slug-project-id-version-branches-post}

**Create Version Branch**

Create a branch whose tip is an existing revision.

Operation id: `create_version_branch_v1_versions__tenant_slug___project_id__version_branches_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for create version branch.

- `application/json` — [`VersionBranchCreateRequest`](#schema-versionbranchcreaterequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for create version branch. | `application/json` object |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/version-branches/from-revision` {#version-branch-from-revision-v1-versions-tenant-slug-project-id-version-branches-from-revision-post}

**Version Branch From Revision**

Create a **named branch** whose tip is an existing revision (in-project lineage; #2570).

**Idempotency:** Repeating the same ``branchName`` + ``sourceRevisionId`` returns **200** with
``idempotentReplay: true`` when the branch already exists with that tip (and compatible lineage).
Conflicting reuse of ``branchName`` returns **409** with a clear message.

Operation id: `version_branch_from_revision_v1_versions__tenant_slug___project_id__version_branches_from_revision_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for version branch from revision.

- `application/json` — [`VersionBranchFromRevisionRequest`](#schema-versionbranchfromrevisionrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for version branch from revision. | `application/json` [`VersionBranchFromRevisionResponse`](#schema-versionbranchfromrevisionresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/version-branches/merge` {#version-branch-merge-v1-versions-tenant-slug-project-id-version-branches-merge-post}

**Version Branch Merge**

Execute merge into target branch: new revision with two parents, three-way materialization.

Operation id: `version_branch_merge_v1_versions__tenant_slug___project_id__version_branches_merge_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for version branch merge.

- `application/json` — [`VersionBranchMergeRequest`](#schema-versionbranchmergerequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for version branch merge. | `application/json` object |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/version-branches/merge-preview` {#version-branch-merge-preview-v1-versions-tenant-slug-project-id-version-branches-merge-preview-post}

**Version Branch Merge Preview**

Dry-run merge (no DB writes): merge-base id, two-way summary counts, per-kind conflict metadata,
classification, and optional capped merged OpenAPI when auto-merge is possible (#2572).

Operation id: `version_branch_merge_preview_v1_versions__tenant_slug___project_id__version_branches_merge_preview_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for version branch merge preview.

- `application/json` — [`VersionBranchMergePreviewRequest`](#schema-versionbranchmergepreviewrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for version branch merge preview. | `application/json` object |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/version-branches/rollback` {#version-branch-rollback-v1-versions-tenant-slug-project-id-version-branches-rollback-post}

**Version Branch Rollback**

Apply revert-style rollback: new revision with target snapshot, parent = prior tip (#745).

Operation id: `version_branch_rollback_v1_versions__tenant_slug___project_id__version_branches_rollback_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for version branch rollback.

- `application/json` — [`VersionBranchRollbackRequest`](#schema-versionbranchrollbackrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for version branch rollback. | `application/json` object |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/version-branches/rollback-preview` {#version-branch-rollback-preview-v1-versions-tenant-slug-project-id-version-branches-rollback-preview-post}

**Version Branch Rollback Preview**

Dry-run rollback: schema compatibility tip→target, deprecation warnings (#506), fingerprint.

Operation id: `version_branch_rollback_preview_v1_versions__tenant_slug___project_id__version_branches_rollback_preview_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for version branch rollback preview.

- `application/json` — [`VersionBranchRollbackPreviewRequest`](#schema-versionbranchrollbackpreviewrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for version branch rollback preview. | `application/json` object |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PATCH /v1/versions/{tenant_slug}/{project_id}/version-branches/{branch_id}` {#patch-version-branch-policy-v1-versions-tenant-slug-project-id-version-branches-branch-id-patch}

**Patch Version Branch Policy**

Tenant administrators: set ``protected`` and/or ``requireMergePath`` and/or promote default branch.

Operation id: `patch_version_branch_policy_v1_versions__tenant_slug___project_id__version_branches__branch_id__patch`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `branch_id` | path | string | yes | Path parameter identifying the branch id segment. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for patch version branch policy.

- `application/json` — [`VersionBranchPolicyPatchRequest`](#schema-versionbranchpolicypatchrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for patch version branch policy. | `application/json` object |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/version-branches/{branch_id}/divergence` {#get-version-branch-divergence-v1-versions-tenant-slug-project-id-version-branches-branch-id-divergence-get}

**Get Version Branch Divergence**

Branch-vs-branch divergence: merge base, ahead/behind counts, and sampled commits (#2721).

Operation id: `get_version_branch_divergence_v1_versions__tenant_slug___project_id__version_branches__branch_id__divergence_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `branch_id` | path | string | yes | Path parameter identifying the branch id segment. |
| `against` | query | string or null | no | Query parameter: against. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get version branch divergence. | `application/json` [`VersionBranchDivergenceResponse`](#schema-versionbranchdivergenceresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{revision_id}/ancestors` {#get-revision-ancestors-v1-versions-tenant-slug-project-id-revision-id-ancestors-get}

**Get Revision Ancestors**

``ancestors(revX, depth)``: the revision and its ancestors within ``depth`` parent steps (#2593).

Follows both parents of a merge. Each revision carries its distance — the fewest parent steps
from ``revision_id`` (itself 0).

Operation id: `get_revision_ancestors_v1_versions__tenant_slug___project_id___revision_id__ancestors_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `revision_id` | path | string | yes | Revision UUID (``versions.id``). |
| `depth` | query | integer | no | Parent steps to walk. |
| `limit` | query | integer | no | Most revisions to return. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get revision ancestors. | `application/json` [`RevisionHistoryWindowResponse`](#schema-revisionhistorywindowresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}` {#get-version-v1-versions-tenant-slug-project-id-version-record-id-get}

**Get Version**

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

Operation id: `get_version_v1_versions__tenant_slug___project_id___version_record_id__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `successorResolution` | query | enum `"none"`, `"resolve"`, `"redirect"` | no | none: return the requested revision only. resolve: follow metadata.successorRevisionId (same project, #748); JSON body is the final revision; see X-Apiome-* response headers. redirect: HTTP 307 to this path with the final revision id and successorResolution=none. |
| `auditSuccessorResolution` | query | boolean | no | When true, emit version_protection_audit for successor resolution (#749). |
| `includeSections` | query | string or null | no | Comma-separated pull payload sections to include (#2591). Always includes id, project_id, and version_id. Mutually exclusive with excludeSections. Sections: core, commit, publish, lineage, governance, creator, project, timestamps. |
| `excludeSections` | query | string or null | no | Comma-separated sections to omit from the pull body (#2591). Core identifiers cannot be removed. Mutually exclusive with includeSections. |
| `sinceRevisionId` | query | string or null | no | When set, the JSON body includes schemaPullDelta with changed OpenAPI components.schemas entities since this revision (#2592). Must be the resolved head revision or an ancestor in the revision parent graph. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Full VersionSchema, or JSON with includeSections/excludeSections (#2591), or JSON with schemaPullDelta when sinceRevisionId is set (#2592). | `application/json` [`VersionSchema`](#schema-versionschema) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PUT /v1/versions/{tenant_slug}/{project_id}/{version_record_id}` {#update-version-v1-versions-tenant-slug-project-id-version-record-id-put}

**Update Version**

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

Operation id: `update_version_v1_versions__tenant_slug___project_id___version_record_id__put`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for update version.

- `application/json` — [`VersionUpdateRequest`](#schema-versionupdaterequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for update version. | `application/json` [`VersionSchema`](#schema-versionschema) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `DELETE /v1/versions/{tenant_slug}/{project_id}/{version_record_id}` {#delete-version-v1-versions-tenant-slug-project-id-version-record-id-delete}

**Delete Version**

Delete a version (soft delete).

Supports authentication via JWT token or API key.

Args:
    tenant_slug: The tenant slug
    project_id: The project ID
    version_record_id: The version record ID
    auth_data: Authentication data (injected by dependency)

Returns:
    Success message

Operation id: `delete_version_v1_versions__tenant_slug___project_id___version_record_id__delete`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for delete version. | `application/json` map of string |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/breaking-publish-guardrail` {#get-breaking-publish-guardrail-v1-versions-tenant-slug-project-id-version-record-id-breaking-publish-guardrail-get}

**Get Breaking Publish Guardrail**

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

Operation id: `get_breaking_publish_guardrail_v1_versions__tenant_slug___project_id___version_record_id__breaking_publish_guardrail_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get breaking publish guardrail. | `application/json` [`BreakingPublishGuardrailOut`](#schema-breakingpublishguardrailout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/contract-tests-publish-gate` {#get-contract-tests-publish-gate-v1-versions-tenant-slug-project-id-version-record-id-contract-tests-publish-gate-get}

**Preflight the Contracts publish gate**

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

Operation id: `get_contract_tests_publish_gate_v1_versions__tenant_slug___project_id___version_record_id__contract_tests_publish_gate_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for preflight the contracts publish gate. | `application/json` [`ContractTestsPublishGateOut`](#schema-contracttestspublishgateout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/contracts-publish-gate` {#get-contracts-publish-gate-deprecated-v1-versions-tenant-slug-project-id-version-record-id-contracts-publish-gate-get}

**Preflight the pacts publish gate (deprecated path)**

**Deprecated.**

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

Operation id: `get_contracts_publish_gate_deprecated_v1_versions__tenant_slug___project_id___version_record_id__contracts_publish_gate_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for preflight the pacts publish gate (deprecated path). | `application/json` [`PactsPublishGateOut`](#schema-pactspublishgateout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/document` {#get-version-document-v1-versions-tenant-slug-project-id-version-record-id-document-get}

**Get Version Document**

Read a revision's OpenAPI document, draft or published (COA-5.13).

The document a workspace member sees in the UI: OpenAPI 3.2, private operations kept. It is
served from the document store once rendered; ``If-None-Match`` answers ``304``.

Args:
    tenant_slug: The workspace slug (the workspace is taken from the credentials).
    project_id: The project (or catalog item) UUID the revision belongs to.
    version_record_id: The revision UUID (``versions.id``).
    if_none_match: ETag(s) the caller already holds.
    auth_data: The authenticated caller.

Returns:
    The document streamed as JSON, or ``304`` with no body.

Raises:
    HTTPException: ``404`` for an unknown revision, ``502`` when the stored bytes are gone.

Operation id: `get_version_document_v1_versions__tenant_slug___project_id___version_record_id__document_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `If-None-Match` | header | string or null | no | An ETag from an earlier response; the answer is 304 while the document is unchanged. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | The revision's OpenAPI 3.2 document, as compact JSON. | `application/json` object |
| 304 | `If-None-Match` names the current ETag; no body. | — |
| 404 | Unknown revision, or one of another workspace or project. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |
| 502 | `document-unreadable`: the document store did not return the stored bytes. | — |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/draft-lock` {#get-draft-lock-status-v1-versions-tenant-slug-project-id-version-record-id-draft-lock-get}

**Get Draft Lock Status**

Return whether an active edit lock exists on this draft revision (polling / Studio header #2585).

Operation id: `get_draft_lock_status_v1_versions__tenant_slug___project_id___version_record_id__draft_lock_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get draft lock status. | `application/json` [`VersionDraftLockStatusResponse`](#schema-versiondraftlockstatusresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/draft-lock/acquire` {#acquire-draft-lock-v1-versions-tenant-slug-project-id-version-record-id-draft-lock-acquire-post}

**Acquire Draft Lock**

Acquire or refresh an edit lock on an **unpublished** (draft) revision.

Returns **409** with ``code: DRAFT_LOCK_CONFLICT`` and ``ownerUserId`` / ``expiresAt`` when
another user holds an active lock.

Operation id: `acquire_draft_lock_v1_versions__tenant_slug___project_id___version_record_id__draft_lock_acquire_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (optional)

Request body for acquire draft lock.

- `application/json` — [`VersionDraftLockAcquireRequest`](#schema-versiondraftlockacquirerequest) or null

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for acquire draft lock. | `application/json` [`VersionDraftLockResponse`](#schema-versiondraftlockresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/draft-lock/force-release` {#force-release-draft-lock-v1-versions-tenant-slug-project-id-version-record-id-draft-lock-force-release-post}

**Force Release Draft Lock**

Remove any lock on the revision (**tenant administrators** only).

Operation id: `force_release_draft_lock_v1_versions__tenant_slug___project_id___version_record_id__draft_lock_force_release_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 204 | Successful response for force release draft lock. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/draft-lock/release` {#release-draft-lock-v1-versions-tenant-slug-project-id-version-record-id-draft-lock-release-post}

**Release Draft Lock**

Release the current user's lock. Idempotent when no lock exists (**204**).

Operation id: `release_draft_lock_v1_versions__tenant_slug___project_id___version_record_id__draft_lock_release_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 204 | Successful response for release draft lock. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/draft-lock/renew` {#renew-draft-lock-v1-versions-tenant-slug-project-id-version-record-id-draft-lock-renew-post}

**Renew Draft Lock**

Extend the lease on an active lock held by the current user.

Operation id: `renew_draft_lock_v1_versions__tenant_slug___project_id___version_record_id__draft_lock_renew_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (optional)

Request body for renew draft lock.

- `application/json` — [`VersionDraftLockRenewRequest`](#schema-versiondraftlockrenewrequest) or null

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for renew draft lock. | `application/json` [`VersionDraftLockResponse`](#schema-versiondraftlockresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/freeze-schema` {#get-version-freeze-status-v1-versions-tenant-slug-project-id-version-record-id-freeze-schema-get}

**Get Version Freeze Status**

Whether a version is frozen, with the snapshot's SHA-256, size, counts and download count (#3214).

Operation id: `get_version_freeze_status_v1_versions__tenant_slug___project_id___version_record_id__freeze_schema_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get version freeze status. | `application/json` [`FreezeSchemaResponse`](#schema-freezeschemaresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/freeze-schema` {#freeze-version-schema-v1-versions-tenant-slug-project-id-version-record-id-freeze-schema-post}

**Freeze Version Schema**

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

Operation id: `freeze_version_schema_v1_versions__tenant_slug___project_id___version_record_id__freeze_schema_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (optional)

Request body for freeze version schema.

- `application/json` — [`FreezeSchemaRequest`](#schema-freezeschemarequest) or null

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for freeze version schema. | `application/json` [`FreezeSchemaResponse`](#schema-freezeschemaresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `DELETE /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/freeze-schema` {#unfreeze-version-schema-v1-versions-tenant-slug-project-id-version-record-id-freeze-schema-delete}

**Unfreeze Version Schema**

Unfreeze a version: delete its snapshot so ``/v1/schema`` is generated live again (#3214).

* 404 ``not_frozen`` when the version has no snapshot.
* 409 ``snapshot_downloaded`` once the snapshot has been fetched — a consumer may depend on it —
  unless ``force=true``, which only a tenant administrator may pass (403
  ``force_unfreeze_requires_admin``).
* Only the version creator or a tenant administrator can unfreeze.

Returns:
    The removed snapshot's details, with ``frozen: false``.

Operation id: `unfreeze_version_schema_v1_versions__tenant_slug___project_id___version_record_id__freeze_schema_delete`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `force` | query | boolean | no | Unfreeze although the snapshot has been downloaded (tenant administrators only). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for unfreeze version schema. | `application/json` [`FreezeSchemaResponse`](#schema-freezeschemaresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PUT /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/mock` {#set-version-mock-v1-versions-tenant-slug-project-id-version-record-id-mock-put}

**Set Version Mock**

Enable or disable the hosted mock for a version (#4422 SIM-2.1, #4446 SIM-2.5).

Operation id: `set_version_mock_v1_versions__tenant_slug___project_id___version_record_id__mock_put`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for set version mock.

- `application/json` — [`VersionMockToggleRequest`](#schema-versionmocktogglerequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for set version mock. | `application/json` [`VersionSchema`](#schema-versionschema) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/mock/bundle` {#get-version-mock-bundle-v1-versions-tenant-slug-project-id-version-record-id-mock-bundle-get}

**Get Version Mock Bundle**

Export the version's portable mock bundle (#4741, PMR-1.1).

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

Operation id: `get_version_mock_bundle_v1_versions__tenant_slug___project_id___version_record_id__mock_bundle_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get version mock bundle. | `application/json` object |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/mock/callbacks` {#get-version-mock-callbacks-v1-versions-tenant-slug-project-id-version-record-id-mock-callbacks-get}

**Get Version Mock Callbacks**

Return the version's mock callback definitions and their content digests (#4746, PMR-2.3).

Operation id: `get_version_mock_callbacks_v1_versions__tenant_slug___project_id___version_record_id__mock_callbacks_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get version mock callbacks. | `application/json` [`VersionMockCallbacksResponse`](#schema-versionmockcallbacksresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PUT /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/mock/callbacks` {#set-version-mock-callbacks-v1-versions-tenant-slug-project-id-version-record-id-mock-callbacks-put}

**Set Version Mock Callbacks**

Replace the version's mock callback definitions (#4746, PMR-2.3).

Definitions are validated against the versioned callback schema *and* against this version's
generated OpenAPI document: a trigger must name a real operation, a ``payloadSchema`` ``$ref``
must resolve, every destination must be a safe absolute http(s) URL, and the retry schedule
must stay inside its cost ceiling. Valid definitions are stored canonically in
``versions.mock_settings`` under ``callbacks``, alongside the other mock knobs, and travel
inside portable mock bundles. The response echoes each definition's content digest — the
identity a test asserts when it exercises the callback. An empty ``callbacks`` map clears them.

Operation id: `set_version_mock_callbacks_v1_versions__tenant_slug___project_id___version_record_id__mock_callbacks_put`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for set version mock callbacks.

- `application/json` — [`VersionMockCallbacksRequest`](#schema-versionmockcallbacksrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for set version mock callbacks. | `application/json` [`VersionMockCallbacksResponse`](#schema-versionmockcallbacksresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/mock/capture-policy` {#get-version-mock-capture-policy-v1-versions-tenant-slug-project-id-version-record-id-mock-capture-policy-get}

**Get Version Mock Capture Policy**

Return the version's guarded proxy capture policy and its current state (#4747, PMR-2.4).

Operation id: `get_version_mock_capture_policy_v1_versions__tenant_slug___project_id___version_record_id__mock_capture_policy_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get version mock capture policy. | `application/json` [`VersionMockCapturePolicyResponse`](#schema-versionmockcapturepolicyresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PUT /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/mock/capture-policy` {#set-version-mock-capture-policy-v1-versions-tenant-slug-project-id-version-record-id-mock-capture-policy-put}

**Set Version Mock Capture Policy**

Authorize (or switch off) guarded proxy capture for a version (#4747, PMR-2.4).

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

Operation id: `set_version_mock_capture_policy_v1_versions__tenant_slug___project_id___version_record_id__mock_capture_policy_put`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for set version mock capture policy.

- `application/json` — [`VersionMockCapturePolicyRequest`](#schema-versionmockcapturepolicyrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for set version mock capture policy. | `application/json` [`VersionMockCapturePolicyResponse`](#schema-versionmockcapturepolicyresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `DELETE /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/mock/capture-policy` {#delete-version-mock-capture-policy-v1-versions-tenant-slug-project-id-version-record-id-mock-capture-policy-delete}

**Delete Version Mock Capture Policy**

Revoke guarded proxy capture entirely (#4747, PMR-2.4).

Removes the policy — allowlist, authorization, redaction rules — so nothing can be recorded
until a new grant is made. Already-recorded exchanges are deliberately left alone: revoking
permission to record must not destroy the evidence of what was recorded. Discard those
explicitly with ``DELETE .../mock/captures``.

Operation id: `delete_version_mock_capture_policy_v1_versions__tenant_slug___project_id___version_record_id__mock_capture_policy_delete`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for delete version mock capture policy. | `application/json` [`VersionMockCapturePolicyResponse`](#schema-versionmockcapturepolicyresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/mock/captures` {#list-version-mock-captures-v1-versions-tenant-slug-project-id-version-record-id-mock-captures-get}

**List Version Mock Captures**

List the exchanges guarded capture has recorded for this version (#4747, PMR-2.4).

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

Operation id: `list_version_mock_captures_v1_versions__tenant_slug___project_id___version_record_id__mock_captures_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `state` | query | enum `"pending"`, `"approved"`, `"rejected"`, `"published"` or null | no | Filter by review state. |
| `limit` | query | integer | no | Page size. At most 200. |
| `cursor` | query | string or null | no | Opaque cursor from the previous page (`next_cursor`, or the `X-Next-Cursor` header). Omit for the first page. |
| `offset` | query | integer | no | Rows to skip. Deprecated: page with `cursor` instead. At most 10,000. |
| `includeExchange` | query | boolean | no | Include each capture's full redacted document, not only its summary. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list version mock captures. | `application/json` [`VersionMockCapturesResponse`](#schema-versionmockcapturesresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `DELETE /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/mock/captures` {#delete-version-mock-captures-v1-versions-tenant-slug-project-id-version-record-id-mock-captures-delete}

**Delete Version Mock Captures**

Discard recorded exchanges (#4747, PMR-2.4).

Recorded traffic is the one thing here that should never accumulate: this removes it outright
rather than flagging it. Captures also expire on their own; this is the manual path for an
owner who wants them gone now.

Operation id: `delete_version_mock_captures_v1_versions__tenant_slug___project_id___version_record_id__mock_captures_delete`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `state` | query | enum `"pending"`, `"approved"`, `"rejected"`, `"published"` or null | no | Discard only captures in this review state. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for delete version mock captures. | `application/json` object |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/mock/captures/publish` {#publish-version-mock-captures-v1-versions-tenant-slug-project-id-version-record-id-mock-captures-publish-post}

**Publish Version Mock Captures**

Convert approved captures into a fixture pack (#4747, PMR-2.4).

The publish half of "review before publish": only captures an owner has explicitly **approved**
are converted, and the resulting pack is stamped with a ``provenance`` block naming the
upstreams it drew from, how many captures went into it, and how many redactions were applied.
That block is what the runtime reports back on every pack listing and session reset, so a
fixture replayed months later still says where it came from.

Successful JSON responses whose operation identifies a CRUD collection become session seed
resources; everything else becomes named template fixture data. Anything that could not be
converted is reported in ``notes`` rather than dropped silently. Publishing to an existing pack
name replaces that pack.

Operation id: `publish_version_mock_captures_v1_versions__tenant_slug___project_id___version_record_id__mock_captures_publish_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for publish version mock captures.

- `application/json` — [`VersionMockCapturePublishRequest`](#schema-versionmockcapturepublishrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for publish version mock captures. | `application/json` [`VersionMockCapturePublishResponse`](#schema-versionmockcapturepublishresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/mock/captures/review` {#review-version-mock-captures-v1-versions-tenant-slug-project-id-version-record-id-mock-captures-review-post}

**Review Version Mock Captures**

Approve or reject recorded exchanges (#4747, PMR-2.4).

Nothing a capture recorded reaches a fixture pack without passing through here first. A capture
already published is never re-decided: the pack that carries its provenance would otherwise be
left claiming a source that disowns it.

Operation id: `review_version_mock_captures_v1_versions__tenant_slug___project_id___version_record_id__mock_captures_review_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for review version mock captures.

- `application/json` — [`VersionMockCaptureReviewRequest`](#schema-versionmockcapturereviewrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for review version mock captures. | `application/json` [`VersionMockCaptureReviewResponse`](#schema-versionmockcapturereviewresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/mock/correlation` {#get-version-mock-correlation-v1-versions-tenant-slug-project-id-version-record-id-mock-correlation-get}

**Get Version Mock Correlation**

Return the version's mock response-correlation settings (#5527, MSC-1.1).

Operation id: `get_version_mock_correlation_v1_versions__tenant_slug___project_id___version_record_id__mock_correlation_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get version mock correlation. | `application/json` [`VersionMockCorrelationResponse`](#schema-versionmockcorrelationresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PUT /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/mock/correlation` {#set-version-mock-correlation-v1-versions-tenant-slug-project-id-version-record-id-mock-correlation-put}

**Set Version Mock Correlation**

Replace the version's mock response-correlation settings (#5527, MSC-1.1).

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

Operation id: `set_version_mock_correlation_v1_versions__tenant_slug___project_id___version_record_id__mock_correlation_put`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `dryRun` | query | boolean | no | Validate and report what would be stored, without writing anything. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for set version mock correlation.

- `application/json` — [`VersionMockCorrelationRequest`](#schema-versionmockcorrelationrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for set version mock correlation. | `application/json` [`VersionMockCorrelationResponse`](#schema-versionmockcorrelationresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/mock/fixture-packs` {#get-version-mock-fixture-packs-v1-versions-tenant-slug-project-id-version-record-id-mock-fixture-packs-get}

**Get Version Mock Fixture Packs**

Return the version's mock fixture packs and their content digests (#4745, PMR-2.2).

Operation id: `get_version_mock_fixture_packs_v1_versions__tenant_slug___project_id___version_record_id__mock_fixture_packs_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get version mock fixture packs. | `application/json` [`VersionMockFixturePacksResponse`](#schema-versionmockfixturepacksresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PUT /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/mock/fixture-packs` {#set-version-mock-fixture-packs-v1-versions-tenant-slug-project-id-version-record-id-mock-fixture-packs-put}

**Set Version Mock Fixture Packs**

Replace the version's mock fixture packs (#4745, PMR-2.2).

Packs are validated against the versioned fixture pack schema (format id and version, name
shapes, collection path/resource rules, size caps) and stored canonically in
``versions.mock_settings`` under ``fixturePacks``, alongside the other mock knobs. The
response echoes each pack's content digest — the identity a test asserts when it resets a
session to the pack. An empty ``packs`` map clears them.

With ``?dryRun=true`` nothing is written: the same validation runs and the response describes
what *would* be stored (#5530, MSC-1.4).

Operation id: `set_version_mock_fixture_packs_v1_versions__tenant_slug___project_id___version_record_id__mock_fixture_packs_put`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `dryRun` | query | boolean | no | Validate and report what would be stored, without writing anything. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for set version mock fixture packs.

- `application/json` — [`VersionMockFixturePacksRequest`](#schema-versionmockfixturepacksrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for set version mock fixture packs. | `application/json` [`VersionMockFixturePacksResponse`](#schema-versionmockfixturepacksresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/mock/operations` {#get-version-mock-operations-v1-versions-tenant-slug-project-id-version-record-id-mock-operations-get}

**Get Version Mock Operations**

Return the mock-authoring catalogue for this version (#5529, MSC-1.3).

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

Operation id: `get_version_mock_operations_v1_versions__tenant_slug___project_id___version_record_id__mock_operations_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get version mock operations. | `application/json` [`VersionMockOperationsResponse`](#schema-versionmockoperationsresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/mock/preview` {#preview-version-mock-v1-versions-tenant-slug-project-id-version-record-id-mock-preview-post}

**Preview Version Mock**

Render one synthetic request against this version's mock, without sending it (#5528, MSC-1.2).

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

Operation id: `preview_version_mock_v1_versions__tenant_slug___project_id___version_record_id__mock_preview_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for preview version mock.

- `application/json` — [`VersionMockPreviewRequest`](#schema-versionmockpreviewrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for preview version mock. | `application/json` [`VersionMockPreviewResponse`](#schema-versionmockpreviewresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/mock/scenarios` {#get-version-mock-scenarios-v1-versions-tenant-slug-project-id-version-record-id-mock-scenarios-get}

**Get Version Mock Scenarios**

Return the version's mock scenario definitions (#4454 SIM-4.2).

Operation id: `get_version_mock_scenarios_v1_versions__tenant_slug___project_id___version_record_id__mock_scenarios_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get version mock scenarios. | `application/json` [`VersionMockScenariosResponse`](#schema-versionmockscenariosresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PUT /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/mock/scenarios` {#set-version-mock-scenarios-v1-versions-tenant-slug-project-id-version-record-id-mock-scenarios-put}

**Set Version Mock Scenarios**

Replace the version's mock scenario definitions (#4454 SIM-4.2).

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

Operation id: `set_version_mock_scenarios_v1_versions__tenant_slug___project_id___version_record_id__mock_scenarios_put`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `dryRun` | query | boolean | no | Validate and report what would be stored, without writing anything. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for set version mock scenarios.

- `application/json` — [`VersionMockScenariosRequest`](#schema-versionmockscenariosrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for set version mock scenarios. | `application/json` [`VersionMockScenariosResponse`](#schema-versionmockscenariosresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/original` {#get-version-original-v1-versions-tenant-slug-project-id-version-record-id-original-get}

**Get Version Original**

Download the file the import stored for a revision (COA-5.7).

For a single document this is the document; for a set of files it is the set's manifest
(``application/vnd.apiome.fileset-manifest+json``), whose ``members`` name each file to
fetch from ``…/original/{part_path}``.

Operation id: `get_version_original_v1_versions__tenant_slug___project_id___version_record_id__original_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `redirect` | query | `"presigned"` or null | no | `presigned`: answer `302` to a short-lived presigned URL when the store can sign one (`s3`) and the content is stored as it is; otherwise the file is streamed. |
| `Range` | header | string or null | no | Header parameter: Range. |
| `If-None-Match` | header | string or null | no | ETag from a prior response; returns 304 when unchanged. |
| `If-Range` | header | string or null | no | Header parameter: If Range. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | The original file, streamed, with `ETag`, `Accept-Ranges` and `Content-Disposition`. | `application/octet-stream` string (binary) |
| 206 | The requested byte range (`Content-Range` names it). | — |
| 302 | `?redirect=presigned`: a short-lived presigned URL in `Location`. | — |
| 304 | `If-None-Match` names the current ETag. | — |
| 404 | Unknown revision, or `original-not-stored`: nothing stored (or no file at the path). | — |
| 410 | `original-withheld`: the import withheld the source under the intake policy. | — |
| 416 | The `Range` starts past the end; `Content-Range: bytes */<size>`. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |
| 502 | `original-unreadable`: the document store did not return the bytes. | — |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/original/{part_path}` {#get-version-original-part-v1-versions-tenant-slug-project-id-version-record-id-original-part-path-get}

**Get Version Original Part**

Download one file of a revision's stored set of files, by its path inside the set (COA-5.7).

Operation id: `get_version_original_part_v1_versions__tenant_slug___project_id___version_record_id__original__part_path__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `part_path` | path | string | yes | Path parameter identifying the part path segment. |
| `redirect` | query | `"presigned"` or null | no | `presigned`: answer `302` to a short-lived presigned URL when the store can sign one (`s3`) and the content is stored as it is; otherwise the file is streamed. |
| `Range` | header | string or null | no | Header parameter: Range. |
| `If-None-Match` | header | string or null | no | ETag from a prior response; returns 304 when unchanged. |
| `If-Range` | header | string or null | no | Header parameter: If Range. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | The original file, streamed, with `ETag`, `Accept-Ranges` and `Content-Disposition`. | `application/octet-stream` string (binary) |
| 206 | The requested byte range (`Content-Range` names it). | — |
| 302 | `?redirect=presigned`: a short-lived presigned URL in `Location`. | — |
| 304 | `If-None-Match` names the current ETag. | — |
| 404 | Unknown revision, or `original-not-stored`: nothing stored (or no file at the path). | — |
| 410 | `original-withheld`: the import withheld the source under the intake policy. | — |
| 416 | The `Range` starts past the end; `Content-Range: bytes */<size>`. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |
| 502 | `original-unreadable`: the document store did not return the bytes. | — |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/overlays` {#list-version-overlays-v1-versions-tenant-slug-project-id-version-record-id-overlays-get}

**List Version Overlays**

List a revision's stored overlay chain, in the order it is applied.

Args:
    tenant_slug: The tenant slug (the tenant comes from the credential).
    project_id: The project id.
    version_record_id: The revision id.
    auth_data: Authenticated tenant context.

Returns:
    The chain, whether it is read-only, and the publish render record when there is one.

Operation id: `list_version_overlays_v1_versions__tenant_slug___project_id___version_record_id__overlays_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list version overlays. | `application/json` [`VersionOverlayChainOut`](#schema-versionoverlaychainout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/overlays` {#add-version-overlay-v1-versions-tenant-slug-project-id-version-record-id-overlays-post}

**Add Version Overlay**

Add an overlay to a draft revision's chain.

Args:
    tenant_slug: The tenant slug.
    project_id: The project id.
    version_record_id: The revision id.
    body: The overlay, its label, source and optional position.
    auth_data: Authenticated tenant context.

Returns:
    The stored overlay.

Raises:
    HTTPException: 404 unknown revision; 409 ``overlay-version-published``,
        ``overlay-chain-full`` or ``overlay-chain-conflict`` (a concurrent write; retry); 422 when
        the source is not OpenAPI or the body is invalid.

Operation id: `add_version_overlay_v1_versions__tenant_slug___project_id___version_record_id__overlays_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for add version overlay.

- `application/json` — [`VersionOverlayWrite`](#schema-versionoverlaywrite)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 201 | Successful response for add version overlay. | `application/json` [`VersionOverlayOut`](#schema-versionoverlayout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/overlays/apply` {#apply-version-overlays-v1-versions-tenant-slug-project-id-version-record-id-overlays-apply-post}

**Apply Version Overlays**

Apply the revision's stored chain as a new version of the same project.

The resolved document — exactly what the preview and an export render — passes the tenant's
import quality gate and is imported as a new version. The source revision and its chain are not
changed; the new version has an empty chain, since the overlays are now part of its source.

Args:
    tenant_slug: The tenant slug.
    project_id: The project id.
    version_record_id: The revision whose chain is applied.
    body: The new version's label (optional).
    auth_data: Authenticated tenant context.

Returns:
    The new version's id and label, and what was applied.

Raises:
    HTTPException: 404 unknown revision; 409 ``overlay-chain-empty``, ``overlay-no-changes``,
        ``version-exists`` or ``QUALITY_POLICY_BLOCKED``; 422 when the source is not OpenAPI,
        the chain cannot be applied, or the import fails (``overlay-apply-import-failed``).

Operation id: `apply_version_overlays_v1_versions__tenant_slug___project_id___version_record_id__overlays_apply_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (optional)

Request body for apply version overlays.

- `application/json` — [`VersionOverlayApplyRequest`](#schema-versionoverlayapplyrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 201 | Successful response for apply version overlays. | `application/json` [`VersionOverlayApplyOut`](#schema-versionoverlayapplyout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/overlays/preview` {#preview-version-overlays-v1-versions-tenant-slug-project-id-version-record-id-overlays-preview-get}

**Preview Version Overlays**

Render the revision's source with its stored chain, as an export would.

Args:
    tenant_slug: The tenant slug.
    project_id: The project id.
    version_record_id: The revision id.
    auth_data: Authenticated tenant context.

Returns:
    The resolved document, the source and resolved fingerprints, the ledger / per-action rows /
    findings, and the before / after rows.

Raises:
    HTTPException: 404 for an unknown revision; 422 (``{code, message}``) when the source is not
        OpenAPI or the chain cannot be applied.

Operation id: `preview_version_overlays_v1_versions__tenant_slug___project_id___version_record_id__overlays_preview_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for preview version overlays. | `application/json` [`VersionOverlayPreviewOut`](#schema-versionoverlaypreviewout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/overlays/preview` {#preview-version-overlay-draft-v1-versions-tenant-slug-project-id-version-record-id-overlays-preview-post}

**Preview Version Overlay Draft**

Render the chain with an unsaved draft overlay, so an edit can be checked before it is saved.

The draft is appended to the chain (a new overlay) or stands in for ``replace_overlay_id`` (an
edit). Nothing is written, so a published revision can be previewed too.

Args:
    tenant_slug: The tenant slug.
    project_id: The project id.
    version_record_id: The revision id.
    body: The draft and the overlay it replaces, if any.
    auth_data: Authenticated tenant context.

Returns:
    The preview, with ``draft`` naming the draft's label in the report.

Raises:
    HTTPException: 404 unknown revision or overlay; 422 when the source is not OpenAPI, the draft
        is not an Overlay document, or the chain cannot be applied.

Operation id: `preview_version_overlay_draft_v1_versions__tenant_slug___project_id___version_record_id__overlays_preview_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for preview version overlay draft.

- `application/json` — [`VersionOverlayPreviewRequest`](#schema-versionoverlaypreviewrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for preview version overlay draft. | `application/json` [`VersionOverlayPreviewOut`](#schema-versionoverlaypreviewout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PUT /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/overlays/{overlay_id}` {#replace-version-overlay-v1-versions-tenant-slug-project-id-version-record-id-overlays-overlay-id-put}

**Replace Version Overlay**

Replace one overlay of a draft revision's chain, keeping its position.

Args:
    tenant_slug: The tenant slug.
    project_id: The project id.
    version_record_id: The revision id.
    overlay_id: The overlay to replace.
    body: The new overlay (``position`` is ignored).
    auth_data: Authenticated tenant context.

Returns:
    The new stored overlay. It has a new id, because stored overlays are write-once.

Raises:
    HTTPException: 404 unknown revision or overlay; 409 ``overlay-version-published``.

Operation id: `replace_version_overlay_v1_versions__tenant_slug___project_id___version_record_id__overlays__overlay_id__put`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `overlay_id` | path | string | yes | Path parameter identifying the overlay id segment. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for replace version overlay.

- `application/json` — [`VersionOverlayWrite`](#schema-versionoverlaywrite)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for replace version overlay. | `application/json` [`VersionOverlayOut`](#schema-versionoverlayout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `DELETE /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/overlays/{overlay_id}` {#delete-version-overlay-v1-versions-tenant-slug-project-id-version-record-id-overlays-overlay-id-delete}

**Delete Version Overlay**

Remove one overlay from a draft revision's chain.

Args:
    tenant_slug: The tenant slug.
    project_id: The project id.
    version_record_id: The revision id.
    overlay_id: The overlay to remove.
    auth_data: Authenticated tenant context.

Returns:
    204 No Content.

Raises:
    HTTPException: 404 unknown revision or overlay; 409 ``overlay-version-published``.

Operation id: `delete_version_overlay_v1_versions__tenant_slug___project_id___version_record_id__overlays__overlay_id__delete`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `overlay_id` | path | string | yes | Path parameter identifying the overlay id segment. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 204 | Successful response for delete version overlay. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/pacts-publish-gate` {#get-pacts-publish-gate-v1-versions-tenant-slug-project-id-version-record-id-pacts-publish-gate-get}

**Preflight the pacts publish gate**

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

Operation id: `get_pacts_publish_gate_v1_versions__tenant_slug___project_id___version_record_id__pacts_publish_gate_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for preflight the pacts publish gate. | `application/json` [`PactsPublishGateOut`](#schema-pactspublishgateout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/preservation` {#get-preservation-envelope-v1-versions-tenant-slug-project-id-version-record-id-preservation-get}

**Get Preservation Envelope**

Return the revision's live preservation envelope and semantic fingerprint.

Operation id: `get_preservation_envelope_v1_versions__tenant_slug___project_id___version_record_id__preservation_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get preservation envelope. | `application/json` [`PreservationEnvelopeResponse`](#schema-preservationenveloperesponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PUT /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/preservation` {#put-preservation-envelope-v1-versions-tenant-slug-project-id-version-record-id-preservation-put}

**Put Preservation Envelope**

Validate and replace a draft revision's preservation envelope.

Responses:
    * **200** — envelope stored; body echoes the live envelope + fingerprint.
    * **404** — revision not in the caller's tenant/project scope.
    * **409** — revision is published (immutable); nothing mutated.
    * **422** — structured validation errors; nothing mutated.

Operation id: `put_preservation_envelope_v1_versions__tenant_slug___project_id___version_record_id__preservation_put`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for put preservation envelope.

- `application/json` — [`PreservationEnvelopePutRequest`](#schema-preservationenvelopeputrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for put preservation envelope. | `application/json` [`PreservationEnvelopeResponse`](#schema-preservationenveloperesponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/publish` {#publish-version-v1-versions-tenant-slug-project-id-version-record-id-publish-post}

**Publish Version**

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

Operation id: `publish_version_v1_versions__tenant_slug___project_id___version_record_id__publish_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (optional)

Request body for publish version.

- `application/json` — [`VersionPublishRequest`](#schema-versionpublishrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for publish version. | `application/json` [`VersionSchema`](#schema-versionschema) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/source-apply` {#apply-source-changes-v1-versions-tenant-slug-project-id-version-record-id-source-apply-post}

**Apply Source Changes**

Apply a reviewed candidate once, in a single transaction.

Operation id: `apply_source_changes_v1_versions__tenant_slug___project_id___version_record_id__source_apply_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for apply source changes.

- `application/json` — [`SourceApplyRequest`](#schema-sourceapplyrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for apply source changes. | `application/json` [`SourceApplyResponse`](#schema-sourceapplyresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/source-review` {#review-source-changes-v1-versions-tenant-slug-project-id-version-record-id-source-review-post}

**Review Source Changes**

Classify a candidate source text against the revision. Never mutates.

Operation id: `review_source_changes_v1_versions__tenant_slug___project_id___version_record_id__source_review_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for review source changes.

- `application/json` — [`SourceReviewRequest`](#schema-sourcereviewrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for review source changes. | `application/json` [`SourceReviewResponse`](#schema-sourcereviewresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/unpublish` {#unpublish-version-v1-versions-tenant-slug-project-id-version-record-id-unpublish-post}

**Unpublish Version**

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

Operation id: `unpublish_version_v1_versions__tenant_slug___project_id___version_record_id__unpublish_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (optional)

Request body for unpublish version.

- `application/json` — [`VersionUnpublishRequest`](#schema-versionunpublishrequest) or null

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for unpublish version. | `application/json` [`VersionUnpublishResponse`](#schema-versionunpublishresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## Schemas used {#schemas-used}

### `BreakingPublishGuardrailOut` {#schema-breakingpublishguardrailout}

Breaking-publish guardrail assessment for a candidate publish (CTG-3.4, #4478).

Shared verbatim by the preflight endpoint, the blocked-publish 422 body, and the audit
trail, so the dialog, the API error, and the audit row can never disagree.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `policy` | string | yes | Resolved guardrail level: off \| warn \| block. |
| `status` | string | yes | disabled \| no-baseline \| ok \| warning \| blocked \| unavailable. |
| `triggered` | boolean | yes | The guardrail has a warning or a block to report. |
| `blocked` | boolean | yes | Publish is refused unless force-published. |
| `breaking` | boolean | yes | Head classifies breaking against the baseline. |
| `majorBumped` | boolean or null | no | Null when a version label is not semver (unknown, never assumed). |
| `fromVersion` | string or null | no | From Version. |
| `toVersion` | string or null | no | To Version. |
| `baselineRevisionId` | string or null | no | Baseline Revision ID. |
| `breakingChanges` | array of `BreakingPublishChangeOut` | no | Breaking Changes. |
| `breakingCount` | integer | no | Number of breaking. |
| `truncated` | boolean | no | Listed changes omit some of breakingCount. |
| `counts` | map of integer | no | Counts. |
| `maxSeverity` | string or null | no | Max Severity. |
| `recommendedVersion` | string or null | no | Recommended Version. |
| `detail` | string or null | no | Detail. |
| `evaluatedUnder` | `EvaluatedUnderOut` or null | no | What the comparison was graded under: the project's compatibility mode, transitivity and Protobuf category, and the published revisions compared (XPC-4.5). |
| `consumers` | array of `BreakingPublishConsumerOut` or null | no | The registered consumers the breaking changes break, with the saved contracts that show it (SCT-7.4). Null when nothing breaks, without `consumer_contracts:view`, or when the registry could not be read. |
| `message` | string | yes | Message. |

### `ContractTestsPublishGateOut` {#schema-contracttestspublishgateout}

Contracts publish gate assessment for a candidate publish (SCT-7.1, #7412).

Shared by the preflight endpoint, the blocked-publish 422 body and the audit trail.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `policy` | string | yes | The workspace's `gate_policy`: off \| warn \| block. |
| `status` | string | yes | disabled \| no-contracts \| ok \| warning \| blocked \| checking \| unavailable. |
| `triggered` | boolean | yes | A bound contract fails. |
| `blocked` | boolean | yes | Publish is refused unless force-published. |
| `total` | integer | yes | How many contracts include this version. |
| `counts` | map of integer | no | Contracts per state. |
| `contracts` | array of `ContractTestsGateContractOut` | no | At most 50, failing ones first. |
| `reason` | string or null | no | Why `unavailable`: `contracts-forbidden` or `contracts-unreadable`. |
| `message` | string | yes | Message. |

### `FreezeSchemaRequest` {#schema-freezeschemarequest}

Optional body of ``POST /v1/versions/{tenant}/{project}/{id}/freeze-schema`` (#3214).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `dryRun` | boolean | no | Return the snapshot that would be stored (SHA-256, size, counts) without freezing. |

### `FreezeSchemaResponse` {#schema-freezeschemaresponse}

A version's frozen OpenAPI snapshot (#3214): freeze, dry run, status and unfreeze responses.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `versionId` | string | yes | Version record id. |
| `versionLabel` | string or null | no | Version Label. |
| `frozen` | boolean | yes | Whether the version is frozen after this call. |
| `dryRun` | boolean | no | Dry Run. |
| `sha256` | string or null | no | Lower-case hex SHA-256 of the snapshot bytes. |
| `sizeBytes` | integer or null | no | Size Bytes. |
| `snapshotUrl` | string or null | no | Where the frozen document is served: /v1/schema/{tenant}/{project}/{version}. |
| `classCount` | integer | no | Number of class. |
| `propertyCount` | integer | no | Number of property. |
| `pathCount` | integer | no | Number of path. |
| `frozenAt` | string (date-time) or string or null | no | Frozen At. |
| `frozenBy` | string or null | no | Frozen By. |
| `downloadCount` | integer | no | Successful GET /v1/schema fetches of the snapshot; above 0, unfreezing needs force. |

### `HTTPValidationError` {#schema-httpvalidationerror}

Validation error response emitted when request data fails schema checks.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `detail` | array of `ValidationError` | no | Detail. |

### `MergeSessionStatusPatchRequest` {#schema-mergesessionstatuspatchrequest}

Update merge session lifecycle state (#2573).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `status` | enum `"resolving"`, `"applied"`, `"aborted"` | yes | Target status: resolving, applied, or aborted (from preview/resolving only). |

### `PactsPublishGateOut` {#schema-pactspublishgateout}

Pacts publish gate assessment for a candidate publish (PFX-7.3, #6963).

Shared verbatim by the preflight endpoint, the blocked-publish 422 body and the audit trail,
so the dialog, the API error and the audit row can never disagree.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `policy` | string | yes | Resolved level: off \| warn \| block. |
| `status` | string | yes | disabled \| no-pacts \| ok \| warning \| blocked \| pending \| unavailable (`no-pacts` was `no-contracts` before SCT-1.1). |
| `triggered` | boolean | yes | The gate has a warning or a block to report. |
| `blocked` | boolean | yes | Publish is refused unless force-published. |
| `pacticipant` | string or null | no | The pacticipant bound to the project. |
| `version` | string or null | no | The pacticipant version asked about. |
| `environment` | string or null | no | The destination environment; null checks the latest counterparts. |
| `deployable` | boolean or null | no | can-i-deploy verdict; null when a verification result is missing. |
| `reasons` | array of object | no | Per-row reasons: `{type, code, text}`, at most 50. |
| `reasonCount` | integer | no | The true number of reasons, which may exceed `reasons`. |
| `counts` | map of integer | no | Counts. |
| `reason` | string or null | no | Stable reason code of the signal. |
| `link` | string or null | no | Link. |
| `detail` | string or null | no | Detail. |
| `message` | string | yes | Message. |

### `PreservationEnvelopePutRequest` {#schema-preservationenvelopeputrequest}

Replace a draft revision's preservation envelope.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `dialect` | string | yes | OAS dialect the claims target (e.g. 3.1.0). |
| `claims` | array of `PreservationClaimBody` | no | The full new set of claims (empty clears). |

### `PreservationEnvelopeResponse` {#schema-preservationenveloperesponse}

A revision's live preservation envelope plus its semantic fingerprint.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `envelopeVersion` | string | yes | Envelope payload contract version. |
| `dialect` | string | yes | OAS dialect the claims were validated under. |
| `claims` | array of `PreservationClaimBody` | yes | Claims. |
| `fingerprint` | `SemanticFingerprint` | yes | Semantic fingerprint of the merged (canonical + preserved) document, reporting the intentionally excluded lexical differences. |

### `ProjectTimelineResponse` {#schema-projecttimelineresponse}

A page of a project's activity timeline, newest first (#2594).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `projectId` | string | yes | Project ID. |
| `items` | array of `ProjectTimelineEventOut` | no | Items. |
| `limit` | integer | yes | The page size (after clamping). |
| `hasMore` | boolean | yes | Has More. |
| `nextCursor` | string or null | no | Pass as cursor for the next page when hasMore is true. |
| `restricted` | boolean | yes | True when failures and denied attempts were left out (callers who are not tenant admins). |

### `RevisionHistoryWindowResponse` {#schema-revisionhistorywindowresponse}

A bounded window of the revision DAG reachable from one or more tips (#2593).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `tips` | array of string | yes | The revisions the window starts from. |
| `depth` | integer | yes | The parent steps walked (after clamping). |
| `limit` | integer | yes | The most revisions returned (after clamping). |
| `truncated` | boolean | yes | True when the depth or the limit cut the history short. |
| `nodes` | array of `RevisionGraphNodeOut` | no | Nearest the tips first, then newest first. |

### `RevisionMergeBaseResponse` {#schema-revisionmergebaseresponse}

``mergeBase(revA, revB)`` — the best common ancestor of two revisions (#2593).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `a` | string | yes | The first revision. |
| `b` | string | yes | The second revision. |
| `mergeBase` | `RevisionMergeBaseOut` or null | no | Null when the two histories share no revision (disjoint). |
| `candidates` | array of string | no | Every best common ancestor, newest first; more than one in a criss-cross history. |
| `disjoint` | boolean | yes | True when the two revisions have no common ancestor. |

### `SourceApplyRequest` {#schema-sourceapplyrequest}

Apply a reviewed candidate under optimistic concurrency.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `sourceText` | string | yes | The full candidate source text. |
| `sourceFormat` | enum `"yaml"`, `"json"` | no | Serialization of source_text. |
| `baseDigest` | string | yes | The baseDigest the review endpoint returned; the apply is rejected as stale when the revision no longer fingerprints to it. |
| `changeSetDigest` | string | yes | The changeSetDigest the review endpoint returned for this candidate against that base. |

### `SourceApplyResponse` {#schema-sourceapplyresponse}

Apply outcome: exactly one revision mutation, or an idempotent no-op.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `applied` | boolean | yes | Applied. |
| `alreadyApplied` | boolean | no | Already Applied. |
| `noChanges` | boolean | no | No Changes. |
| `resultDigest` | string | yes | Result Digest. |
| `auditId` | string or null | no | Audit ID. |
| `counts` | `SourceChangeCounts` or null | no | Counts. |
| `enrichments` | array of string | no | Pointers the generator deterministically added during the apply (reported, never silent). |
| `claimCount` | integer | no | Preservation claims live after the apply. |

### `SourceReviewRequest` {#schema-sourcereviewrequest}

A candidate source text to classify against the revision.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `sourceText` | string | yes | The full candidate source text. |
| `sourceFormat` | enum `"yaml"`, `"json"` | no | Serialization of source_text. |

### `SourceReviewResponse` {#schema-sourcereviewresponse}

Review outcome: the classified change set, nothing mutated.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `dialect` | string | yes | Dialect. |
| `changeSet` | `SourceChangeSetBody` | yes | Change Set. |

### `SunsetTimelineResponse` {#schema-sunsettimelineresponse}

Aggregated sunset / deprecation timeline for accessible projects (#508).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `entries` | array of `SunsetTimelineEntryOut` | no | Entries. |
| `products` | array of `SunsetTimelineProductEntryOut` | no | Deprecated and retired API products and plans (APX-1.4), soonest retirement first. Empty without `projects:view`; with `projectId`, only products that include that project. |
| `hasMore` | boolean | no | Whether `entries` continues past this page (read it with a larger `offset`). |

### `VersionBranchCreateRequest` {#schema-versionbranchcreaterequest}

Create a named branch whose tip is an existing revision.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `name` | string | yes | Branch name; unique per project. |
| `fromVersionId` | string | yes | Existing revision (version row id) to use as the branch tip. |

### `VersionBranchDivergenceResponse` {#schema-versionbranchdivergenceresponse}

Branch-vs-branch divergence metrics and commit samples (#2721).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `branch` | `VersionBranchDivergenceBranchOut` | yes | Branch. |
| `against` | `VersionBranchDivergenceBranchOut` | yes | Against. |
| `mergeBase` | `VersionBranchDivergenceMergeBaseOut` or null | no | Merge Base. |
| `ahead` | integer | yes | Ahead. |
| `behind` | integer | yes | Behind. |
| `aheadSample` | array of `VersionBranchDivergenceSampleOut` | no | Ahead Sample. |
| `behindSample` | array of `VersionBranchDivergenceSampleOut` | no | Behind Sample. |

### `VersionBranchFromRevisionRequest` {#schema-versionbranchfromrevisionrequest}

Create a named branch whose tip is an existing revision (in-project; #2570).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `sourceRevisionId` | string | yes | Revision (versions.id) to use as the branch tip. |
| `branchName` | string | yes | New branch name; unique per project. |

### `VersionBranchFromRevisionResponse` {#schema-versionbranchfromrevisionresponse}

Result of branch-from-revision; idempotentReplay documents safe retries (#2570).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `branch` | `VersionBranchRecordOut` | yes | Branch. |
| `tipVersion` | [`VersionSchema`](#schema-versionschema) | yes | Tip Version. |
| `idempotentReplay` | boolean | no | True when the branch already existed with the same tip and lineage (safe retry). |

### `VersionBranchMergePreviewRequest` {#schema-versionbranchmergepreviewrequest}

Dry-run merge preview (three-way schema merge + merge-base).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `sourceBranchName` | string | yes | Source Branch Name. |
| `targetBranchName` | string | yes | Target Branch Name. |
| `includeMergedOpenApi` | boolean | no | When true (default), include merged OpenAPI preview when auto-merge is possible and under the size cap; set false to omit large payloads (counts and conflicts unchanged). |
| `persistMergeSession` | boolean | no | When true, insert merge_sessions + conflict rows for resumable resolution (#2573). |
| `overridePublishedImmutability` | boolean | no | Tenant admin only: preview merge when a branch tip is published immutable (#2586). |
| `overrideReason` | string or null | no | Audit text when overriding published immutability (#2586). |

### `VersionBranchMergeRequest` {#schema-versionbranchmergerequest}

Merge source branch into target: requires baseRevisionId = current target tip (optimistic lock).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `sourceBranchName` | string | yes | Source Branch Name. |
| `targetBranchName` | string | yes | Target Branch Name. |
| `baseRevisionId` | string | yes | Base Revision ID. |
| `skipCompatGate` | boolean | no | When true, skip optional project compatGateOnMerge check against merge result. |
| `compatGateOverrideReason` | string or null | no | Required when skipCompatGate is true and compatGateOnMerge is enabled (#2590). |
| `overridePublishedImmutability` | boolean | no | Tenant admin only: merge when a branch tip is published immutable (#2586). |
| `overrideReason` | string or null | no | Audit text when overriding published immutability (#2586). |

### `VersionBranchPolicyPatchRequest` {#schema-versionbranchpolicypatchrequest}

Tenant-admin: branch protection and merge-path policy (#504, #2583).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `protected` | boolean or null | no | Protected. |
| `isDefault` | boolean or null | no | Is Default. |
| `requireMergePath` | boolean or null | no | Require Merge Path. |

### `VersionBranchRollbackPreviewRequest` {#schema-versionbranchrollbackpreviewrequest}

Dry-run rollback: compatibility / deprecation signals before apply (#745).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `branchName` | string | yes | Named branch whose tip is rolled forward with restored content. |
| `targetRevisionId` | string | yes | Revision (versions.id) whose class snapshot is restored (must be an ancestor of the branch tip). |
| `overridePublishedImmutability` | boolean | no | Tenant admin only: preview rollback when branch tip is published immutable (#2586). |
| `overrideReason` | string or null | no | Audit text when overriding published immutability (#2586). |

### `VersionBranchRollbackRequest` {#schema-versionbranchrollbackrequest}

Revert-style rollback: new revision whose tree matches target; parent = prior branch tip (#745).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `branchName` | string | yes | Branch Name. |
| `targetRevisionId` | string | yes | Target Revision ID. |
| `baseRevisionId` | string | yes | Must equal current branch tip (optimistic concurrency). |
| `skipCompatWarning` | boolean | no | When true, apply even if compat analysis is not safe (still blocked if compatGateOnRollback is on). |
| `shortMessage` | string or null | no | Short Message. |
| `changelog` | string or null | no | Changelog. |
| `reason` | string or null | no | Optional audit reason persisted on rollback workflow audit (#2582). |
| `overridePublishedImmutability` | boolean | no | Tenant admin only: roll back when branch tip is published immutable (#2586). |
| `overrideReason` | string or null | no | Audit text when overriding published immutability (#2586). |

### `VersionCreateRequest` {#schema-versioncreaterequest}

Request model for creating a version.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `version_id` | string or null | no | Project version identifier or semantic version label, depending on context. |
| `shortMessage` | string or null | no | Revision note (commit message analog). |
| `changelog` | string or null | no | Changelog. |
| `author` | string or null | no | Author. |
| `message` | string or null | no | Message. |
| `externalRef` | string or null | no | External Ref. |
| `baseRevisionId` | string | yes | Revision id the client believes is the current head (optimistic lock; #2566). |
| `branchName` | string or null | no | Named branch to advance; required when the project has multiple branches. |
| `source_version_id` | string or null | no | Source Version ID. |
| `copyPaths` | boolean | no | Also copy the source version's paths (operations, parameters, request bodies, responses) — #771. Classes are always copied with source_version_id; requires it. |
| `sourceCommitSha` | string or null | no | Repository source commit SHA that triggered this revision (RAR-4.2 refresh provenance); recorded for repository auto-refresh imports. |
| `sourceCommittedAt` | string (date-time) or string or null | no | Commit timestamp of source_commit_sha (RAR-4.2 refresh provenance). |
| `bump_strategy` | string or null | no | Bump Strategy. |
| `overridePublishedImmutability` | boolean | no | Tenant admin only: allow push from an immutable published tip (#2586). |
| `overrideReason` | string or null | no | Audit text when overriding published immutability (#2586). |

### `VersionDraftLockAcquireRequest` {#schema-versiondraftlockacquirerequest}

Optional lease duration for draft lock acquire/renew (#2584).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `leaseSeconds` | integer or null | no | Lock duration in seconds (default 900). |

### `VersionDraftLockRenewRequest` {#schema-versiondraftlockrenewrequest}

VersionDraftLockRenewRequest schema.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `leaseSeconds` | integer or null | no | Lease Seconds. |

### `VersionDraftLockResponse` {#schema-versiondraftlockresponse}

Active draft edit lock on an unpublished revision (#2584).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `versionId` | string | yes | Version ID. |
| `ownerUserId` | string | yes | Owner User ID. |
| `expiresAt` | string (date-time) | yes | Expires At. |

### `VersionDraftLockStatusResponse` {#schema-versiondraftlockstatusresponse}

Draft lock presence for a revision — used for Studio polling (#2585).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `active` | boolean | yes | Active. |
| `versionId` | string or null | no | Version ID. |
| `ownerUserId` | string or null | no | Owner User ID. |
| `expiresAt` | string (date-time) or null | no | Expires At. |

### `VersionForkRequest` {#schema-versionforkrequest}

Fork a schema version line into another project from a source revision (cross-project sandbox).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `sourceRevisionId` | string | yes | Source version row id (revision) to copy from. |
| `upstreamProjectId` | string or null | no | Optional upstream project for merge-back; defaults to the source revision's project. |
| `versionId` | string or null | no | Explicit semantic version string for the forked version (e.g. '2.0.0'). |
| `shortMessage` | string or null | no | Short Message. |
| `changelog` | string or null | no | Changelog. |
| `author` | string or null | no | Author. |
| `message` | string or null | no | Message. |
| `externalRef` | string or null | no | External Ref. |
| `bumpStrategy` | string or null | no | Auto-versioning strategy when versionId is omitted: 'minor' or 'patch' (default). |

### `VersionMockCallbacksRequest` {#schema-versionmockcallbacksrequest}

Replace the version's mock callback definitions (#4746 PMR-2.3).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `callbacks` | map of `MockCallbackSpec` | no | Callback definitions keyed by callback name; an empty map clears them. |

### `VersionMockCallbacksResponse` {#schema-versionmockcallbacksresponse}

The version's persisted mock callback definitions and their content digests (#4746 PMR-2.3).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `callbacks` | map of `MockCallbackSpec` | no | Callback definitions keyed by callback name, in canonical stored form. |
| `digests` | map of string | no | sha256:&lt;hex&gt; content digest of each definition — the identity a test pins. |

### `VersionMockCapturePolicyRequest` {#schema-versionmockcapturepolicyrequest}

Grant, change, or switch off guarded proxy capture for a version (#4747 PMR-2.4).

The authorization block is never accepted from the client: the API stamps the authenticated
user and clamps the lifetime itself, so "who authorized this" cannot be claimed.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `enabled` | boolean | no | Switch capture on (the default) or off without losing the allowlist. |
| `upstreams` | array of string | no | Absolute http(s) base URLs capture may fetch; at least one is required. |
| `redaction` | `MockCaptureRedactionSpec` or null | no | Extra redaction rules on top of the always-on credential rules. |
| `validateResponses` | boolean | no | Check each captured response against the version's declared contract. |
| `ttlHours` | integer or null | no | Requested authorization lifetime in hours (clamped to at most 168). |
| `acknowledged` | boolean | no | Explicit confirmation that the caller is authorized to record traffic from these upstreams. Capture cannot be granted without it. |

### `VersionMockCapturePolicyResponse` {#schema-versionmockcapturepolicyresponse}

The version's stored capture policy, its digest, and whether capture is live (#4747 PMR-2.4).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `policy` | `MockCapturePolicySpec` or null | no | The stored policy, or null when capture was never configured. |
| `digest` | string or null | no | sha256:&lt;hex&gt; digest of the policy; recorded on every capture. |
| `state` | string | yes | Why capture is or is not live: authorized, unconfigured, disabled, no-upstreams, unauthorized, or expired. |
| `captures` | map of integer | no | Live capture counts by review state (pending/approved/rejected/published). |

### `VersionMockCapturePublishRequest` {#schema-versionmockcapturepublishrequest}

Convert approved captures into a fixture pack (#4747 PMR-2.4).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `packName` | string | yes | Name of the fixture pack to create or replace. |
| `captureIds` | array of string | no | Approved capture ids to publish; empty means every approved capture. |
| `description` | string | no | Description stored on the resulting pack. |

### `VersionMockCapturePublishResponse` {#schema-versionmockcapturepublishresponse}

The fixture pack produced from reviewed captures (#4747 PMR-2.4).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `packName` | string | yes | The pack that was written. |
| `digest` | string | yes | sha256:&lt;hex&gt; digest of the published pack. |
| `published` | array of string | no | Capture ids marked published. |
| `notes` | array of string | no | What the conversion skipped and why, so nothing is dropped silently. |
| `provenance` | `MockFixturePackProvenanceSpec` | yes | The provenance block stamped on the pack — its origin and redaction totals. |

### `VersionMockCaptureReviewRequest` {#schema-versionmockcapturereviewrequest}

Approve or reject recorded exchanges (#4747 PMR-2.4).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `captureIds` | array of string | no | Capture ids to decide. |
| `decision` | enum `"approve"`, `"reject"` | yes | The review decision to record. |
| `note` | string or null | no | Optional note stored with the decision. |

### `VersionMockCaptureReviewResponse` {#schema-versionmockcapturereviewresponse}

The result of a review decision (#4747 PMR-2.4).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `reviewed` | array of string | no | Capture ids whose review state changed. |
| `counts` | map of integer | no | Live capture counts by review state after the decision. |

### `VersionMockCapturesResponse` {#schema-versionmockcapturesresponse}

A version's recorded exchanges awaiting review (#4747 PMR-2.4).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `captures` | array of `MockCaptureSummary` | no | Recorded exchanges, newest first. |
| `counts` | map of integer | no | Live capture counts by review state. |
| `hasMore` | boolean | no | Whether another page exists. |
| `nextCursor` | string or null | no | Pass as `cursor` to read the next page; null on the last page. |

### `VersionMockCorrelationRequest` {#schema-versionmockcorrelationrequest}

Replace the version's mock response-correlation settings (#5527 MSC-1.1).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `correlation` | `MockResponseCorrelationSpec` or null | no | The correlation block; omit or send null to clear it (correlation reverts to off). |

### `VersionMockCorrelationResponse` {#schema-versionmockcorrelationresponse}

The version's persisted mock response-correlation settings (#5527 MSC-1.1).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `correlation` | `MockResponseCorrelationSpec` or null | no | The stored correlation block; null when the version has none (correlation is off). |

### `VersionMockFixturePacksRequest` {#schema-versionmockfixturepacksrequest}

Replace the version's mock fixture packs (#4745 PMR-2.2).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `packs` | map of `MockFixturePackSpec` | no | Fixture packs keyed by pack name; an empty map clears them. |

### `VersionMockFixturePacksResponse` {#schema-versionmockfixturepacksresponse}

The version's persisted mock fixture packs and their content digests (#4745 PMR-2.2).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `packs` | map of `MockFixturePackSpec` | no | Fixture packs keyed by pack name, in canonical stored form. |
| `digests` | map of string | no | sha256:&lt;hex&gt; content digest of each pack — the identity tests pin on reset. |

### `VersionMockOperationsResponse` {#schema-versionmockoperationsresponse}

The mock-authoring catalogue for one version (#5529 MSC-1.3).

What an author needs to configure correlation without hand-writing JSON: the version's own
operations and their parameters, the pointers a binding can target, the fixture names templates
can read, and — the part a preview exists for — which properties the ``path-params`` and
``inferred`` passes would bind, computed with the same name-matching rules the runtime applies.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `operations` | array of `MockAuthoringOperationSpec` | no | One entry per operation, in document order. |
| `fixtures` | array of string | no | Fixture names readable as {{fixture.&lt;name&gt;}} on this version. |

### `VersionMockPreviewRequest` {#schema-versionmockpreviewrequest}

Render one synthetic request against the version's mock (#5528 MSC-1.2).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `request` | `MockPreviewRequestSpec` | no | The synthetic request; defaults to GET / when omitted. |
| `settings` | `MockPreviewSettingsSpec` or null | no | An unsaved configuration to render against instead of the stored one. Requires versions:edit; nothing is persisted. |

### `VersionMockPreviewResponse` {#schema-versionmockpreviewresponse}

What the mock would serve for the previewed request, and why (#5528 MSC-1.2).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `operation` | string or null | no | Matched operation key ("GET /pets/{petId}"); null when nothing matched. |
| `pathParams` | map of string | no | Path template parameters routing extracted from the request. |
| `status` | integer | yes | The HTTP status the mock would return. |
| `headers` | map of string | no | Response headers the mock would return, including the X-Mock-* family. |
| `mediaType` | string | no | Negotiated response media type. |
| `body` | any | no | The response body, per bodyEncoding. |
| `bodyEncoding` | string | no | How `body` is carried: json, text, base64, or empty. |
| `trace` | `MockPreviewTrace` | yes | Which layer produced the body, and why. |
| `chaos` | `MockPreviewChaos` | no | What chaos the data plane would have applied. |
| `draft` | boolean | no | True when an unsaved settings override was rendered instead of the stored settings. |

### `VersionMockScenariosRequest` {#schema-versionmockscenariosrequest}

Replace the version's mock scenario definitions (#4454 SIM-4.2).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `scenarios` | map of `MockScenarioSpecInput` | no | Scenario definitions keyed by scenario name; an empty map clears them. |
| `chaos` | `MockChaosSpec` or null | no | Version-level latency/chaos knobs; omit or send null to clear them (#4455 SIM-4.3). |
| `activeScenario` | string or null | no | The scenario the mock serves when a request sends no X-Mock-Scenario header (#5531 MSC-2.1). It must name one of the scenarios in this same request. Sending null clears it; omitting the field entirely keeps whatever is stored, so an editor that does not know about it cannot silently drop a version's active scenario. |
| `graphql` | `MockGraphQlSettingsSpec` or null | no | GraphQL mock limits and list length (#5729 XPC-1.1). Sending null clears them; omitting the field keeps whatever is stored. |

### `VersionMockScenariosResponse` {#schema-versionmockscenariosresponse}

The version's persisted mock scenario definitions (#4454 SIM-4.2).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `scenarios` | map of `MockScenarioSpecOutput` | no | Scenario definitions keyed by scenario name. |
| `chaos` | `MockChaosSpec` or null | no | Version-level latency/chaos knobs (#4455 SIM-4.3). |
| `activeScenario` | string or null | no | The scenario served when a request sends no X-Mock-Scenario header; null when the version has none (#5531 MSC-2.1). |
| `graphql` | `MockGraphQlSettingsSpec` or null | no | GraphQL mock limits and list length; null when none are stored (#5729 XPC-1.1). |

### `VersionMockToggleRequest` {#schema-versionmocktogglerequest}

Enable or disable the hosted mock for a version (#4422 SIM-2.1, #4446 SIM-2.5).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `enabled` | boolean | yes | When true, apiome-mock serves this version (draft mocks are private/key-gated). |

### `VersionOverlayApplyOut` {#schema-versionoverlayapplyout}

The version an apply created.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `project_id` | string | yes | Project identifier the resource belongs to. |
| `version_record_id` | string | yes | The new version's id (versions.id). |
| `version_label` | string | yes | Version Label. |
| `source_version_record_id` | string | yes | The revision whose chain was applied. |
| `overlay_count` | integer | yes | Overlays in the applied chain. |
| `change_count` | integer | yes | Values the chain changed. |

### `VersionOverlayApplyRequest` {#schema-versionoverlayapplyrequest}

Body of ``POST …/overlays/apply``.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `version_label` | string or null | no | Label of the new version (for example 1.1.0). Default: a date/time label. |

### `VersionOverlayChainOut` {#schema-versionoverlaychainout}

``GET …/overlays``: the chain in application order.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `version_record_id` | string | yes | Version Record ID. |
| `published` | boolean | yes | True when the revision is published: the chain is read-only. |
| `max_overlays` | integer | no | Longest chain a revision may hold. |
| `overlays` | array of [`VersionOverlayOut`](#schema-versionoverlayout) | yes | Overlays. |
| `render` | `VersionOverlayRenderOut` or null | no | What the publish render recorded; null before publish or without a chain. |

### `VersionOverlayOut` {#schema-versionoverlayout}

One stored overlay of a revision's chain.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | string | yes | The overlay id. A replace gives the overlay a new id (rows are write-once). |
| `position` | integer | yes | Order in the chain; 0 applies first. |
| `name` | string | yes | Human-readable name. |
| `source` | enum `"manual"`, `"lint-fix"`, `"export-studio"`, `"enrichment-export"` | yes | Provenance source for the record (for example human or imported). |
| `content_fingerprint` | string | yes | `sha256:` of the document's canonical JSON. |
| `action_count` | integer | yes | How many actions the overlay declares. |
| `created_by` | string or null | no | Created By. |
| `created_at` | string (date-time) or null | no | Creation timestamp (ISO 8601). |
| `document` | object | yes | The Overlay document. |

### `VersionOverlayPreviewOut` {#schema-versionoverlaypreviewout}

``GET …/overlays/preview``: the resolved document and the provenance of every change.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `version_record_id` | string | yes | Version Record ID. |
| `source_fingerprint` | string | yes | Fingerprint of the source OpenAPI document. |
| `resolved_fingerprint` | string | yes | Fingerprint of the resolved document. |
| `document` | object | yes | The resolved OpenAPI document (source + chain). |
| `report` | `ExportOverlayReport` or null | no | Ledger rows, per-action match counts (`actions`) and `overlay.*` findings; null when the chain is empty. |
| `diff` | array of `VersionOverlayDiffRow` | no | One before / after row per changed value (at most 500), with the actions that changed it. |
| `draft` | string or null | no | The draft overlay's label in `report` (`draft:<name>`), when a draft was previewed. |

### `VersionOverlayPreviewRequest` {#schema-versionoverlaypreviewrequest}

Body of ``POST …/overlays/preview``: an optional draft, and the stored overlay it stands in for.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `draft` | `VersionOverlayDraft` or null | no | The unsaved overlay. Omitted: the stored chain alone (same as GET). |
| `replace_overlay_id` | string or null | no | Preview the draft in this stored overlay's place (an edit). Omitted: the draft is appended to the chain (a new overlay). |

### `VersionOverlayWrite` {#schema-versionoverlaywrite}

Body of ``POST`` / ``PUT …/overlays``: one Overlay document and its label and origin.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `name` | string | yes | The overlay's label, shown in ledger rows. |
| `source` | enum `"manual"`, `"lint-fix"`, `"export-studio"`, `"enrichment-export"` | no | Where the overlay came from: `manual` (uploaded), `lint-fix` (a saved fix plan), `export-studio` (saved from Export Studio) or `enrichment-export` (accepted agent-toolset enrichment). |
| `document` | object | yes | The parsed Overlay 1.0 / 1.1 / 1.2 document, at most 1 MiB serialized. |
| `position` | integer or null | no | POST only: where to insert it (0 applies first). Omitted or past the end appends. Ignored by PUT, which keeps the replaced overlay's position. |

### `VersionPublishRequest` {#schema-versionpublishrequest}

Publish: optional last-minute revision note / changelog applied before freeze.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `visibility` | string or null | no | Visibility. |
| `shortMessage` | string or null | no | Short Message. |
| `changelog` | string or null | no | Changelog. |
| `publishedImmutable` | boolean or null | no | If true (default), published revision rejects git-like writes unless admin override (#2586). |
| `changeReportBaselineMode` | enum `"auto"`, `"initial"`, `"manual"` | no | How to choose the baseline for the publication change report: auto (prior published ancestor), initial (empty baseline), or manual. |
| `changeReportBaselineRevisionId` | string or null | no | Required when changeReportBaselineMode is manual: published revision to diff from. |
| `allowBreaking` | boolean or null | no | Allow publishing when backward-compatibility vs the baseline is breaking (#3212). |
| `skipPublishChecks` | boolean or null | no | Bypass OpenAPI build, documentation, compatibility, and style-guide gates (emergency only). |
| `forcePublishReason` | string or null | no | Required when skipPublishChecks is true — recorded to the audit trail (GOV-2.5). |

### `VersionSchema` {#schema-versionschema}

Schema revision: shortMessage = commit-style note; changelog = release notes (markdown).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | string | yes | Stable resource identifier. |
| `project_id` | string | yes | Project identifier the resource belongs to. |
| `creator_id` | string or null | no | Creator ID. |
| `version_id` | string | yes | Project version identifier or semantic version label, depending on context. |
| `shortMessage` | string or null | no | Human-readable revision note (stored as description in DB). |
| `changelog` | string or null | no | Markdown changelog / release notes (stored as change_log in DB). |
| `author` | string or null | no | Optional commit author string (audit / CI identity; stored as commit_author). |
| `message` | string or null | no | Optional full commit message body (stored as commit_message). |
| `externalRef` | string or null | no | External work item id or URL (Jira, Linear, etc.). |
| `visibility` | string | no | Visibility. |
| `published` | boolean | no | Published. |
| `published_at` | string (date-time) or string or null | no | Published At timestamp (ISO 8601). |
| `publishedImmutable` | boolean | no | When published: if true, git-like writes require tenant-admin override (#2586). |
| `mockEnabled` | boolean | no | When true, apiome-mock serves this revision (#4422). Draft mocks require a tenant API key (#4446). |
| `mockPrivate` | boolean | no | When true, the mock is key-gated for an unpublished draft (#4446, SIM-2.5). |
| `mockBaseUrl` | string or null | no | Stable mock URL when mockEnabled is true (computed by REST). |
| `enabled` | boolean | no | Whether the resource is active. |
| `parent_version_id` | string or null | no | Parent Version ID. |
| `merge_parent_version_id` | string or null | no | Merge Parent Version ID. |
| `sourceCommitSha` | string or null | no | Repository source commit SHA that triggered this revision (RAR-4.2 refresh provenance); NULL for hand-authored revisions. |
| `sourceCommittedAt` | string (date-time) or string or null | no | Commit timestamp of source_commit_sha (RAR-4.2 refresh provenance). |
| `forkedFromRevisionId` | string or null | no | Source revision (versions.id) if this row is a fork. |
| `upstreamProjectId` | string or null | no | Upstream project for merge/sync (optional). |
| `forkSourceVersionLabel` | string or null | no | Fork Source Version Label. |
| `forkSourceProjectName` | string or null | no | Fork Source Project Name. |
| `upstreamProjectName` | string or null | no | Upstream Project Name. |
| `revisionLocked` | boolean | no | Tenant-admin lock: revision cannot be soft-deleted by non-admins. |
| `metadata` | object or null | no | Revision-level JSON (deprecation, sunset, successor revision id, lifecycle tag, etc.). |
| `lifecycle` | string | no | Governance lifecycle tag: stable \| beta \| deprecated \| archived (#739); aligns with metadata.lifecycle and #507 deprecation when unset. |
| `qualityScore` | integer or null | no | Stored 0-100 quality score for this revision (#5259); null when the revision has not been linted yet. Open GET .../lint to compute and store it. |
| `qualityGrade` | string or null | no | Stored A-F grade matching qualityScore; null when unscored. |
| `securityScore` | integer or null | no | Stored 0-100 security score for this revision (ASP-1.3), read from the newest persisted clx-axis-v1 evaluation; null when the security axis is not assessed (no security rule pack evaluated the revision, or its style guide disables the pack). |
| `securityGrade` | string or null | no | Stored A-F grade matching securityScore; null when securityScore is null. |
| `unpublishReason` | string or null | no | Reason recorded with the most recent unpublish (#3213); null when never unpublished or no reason was given. |
| `unpublishedAt` | string (date-time) or string or null | no | When the revision was most recently unpublished (#3213). |
| `unpublishedBy` | string or null | no | User id that most recently unpublished the revision (#3213). |
| `creator_name` | string or null | no | Creator Name. |
| `creator_email` | string or null | no | Creator Email. |
| `project_name` | string or null | no | Project Name. |
| `project_slug` | string or null | no | Project Slug. |
| `created_at` | string (date-time) or string or null | no | Creation timestamp (ISO 8601). |
| `updated_at` | string (date-time) or string or null | no | Last update timestamp (ISO 8601). |
| `copied_classes` | integer or null | no | Create only: classes copied from source_version_id. |
| `copied_paths` | integer or null | no | Create only, with copyPaths: paths copied from source_version_id (#771). |
| `copied_operations` | integer or null | no | Create only, with copyPaths: operations copied with those paths (#771). |
| `copy_warning` | string or null | no | Create only: why nothing was copied (e.g. the source version was not found). |

### `VersionUnpublishRequest` {#schema-versionunpublishrequest}

Optional body of ``POST /v1/versions/{tenant}/{project}/{id}/unpublish`` (#3213).

An empty body keeps the original behaviour: unpublish, move the revision's tags to the
previous published revision, and notify webhook subscribers.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `reason` | string or null | no | Why the revision is unpublished; stored as unpublishReason and sent in the webhook. |
| `silent` | boolean | no | Skip the version.unpublished webhook. Tenant administrators only (403 silent_requires_admin). |
| `keepTags` | boolean | no | Leave version tags on the unpublished revision instead of moving them to the previous published revision. |
| `dryRun` | boolean | no | Return the plan (tag moves, webhook subscribers) without unpublishing anything. |

### `VersionUnpublishResponse` {#schema-versionunpublishresponse}

The unpublished revision plus what the unpublish did (#3213).

On a dry run, the revision is returned as it is now (still published) and nothing is written.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | string | yes | Stable resource identifier. |
| `project_id` | string | yes | Project identifier the resource belongs to. |
| `creator_id` | string or null | no | Creator ID. |
| `version_id` | string | yes | Project version identifier or semantic version label, depending on context. |
| `shortMessage` | string or null | no | Human-readable revision note (stored as description in DB). |
| `changelog` | string or null | no | Markdown changelog / release notes (stored as change_log in DB). |
| `author` | string or null | no | Optional commit author string (audit / CI identity; stored as commit_author). |
| `message` | string or null | no | Optional full commit message body (stored as commit_message). |
| `externalRef` | string or null | no | External work item id or URL (Jira, Linear, etc.). |
| `visibility` | string | no | Visibility. |
| `published` | boolean | no | Published. |
| `published_at` | string (date-time) or string or null | no | Published At timestamp (ISO 8601). |
| `publishedImmutable` | boolean | no | When published: if true, git-like writes require tenant-admin override (#2586). |
| `mockEnabled` | boolean | no | When true, apiome-mock serves this revision (#4422). Draft mocks require a tenant API key (#4446). |
| `mockPrivate` | boolean | no | When true, the mock is key-gated for an unpublished draft (#4446, SIM-2.5). |
| `mockBaseUrl` | string or null | no | Stable mock URL when mockEnabled is true (computed by REST). |
| `enabled` | boolean | no | Whether the resource is active. |
| `parent_version_id` | string or null | no | Parent Version ID. |
| `merge_parent_version_id` | string or null | no | Merge Parent Version ID. |
| `sourceCommitSha` | string or null | no | Repository source commit SHA that triggered this revision (RAR-4.2 refresh provenance); NULL for hand-authored revisions. |
| `sourceCommittedAt` | string (date-time) or string or null | no | Commit timestamp of source_commit_sha (RAR-4.2 refresh provenance). |
| `forkedFromRevisionId` | string or null | no | Source revision (versions.id) if this row is a fork. |
| `upstreamProjectId` | string or null | no | Upstream project for merge/sync (optional). |
| `forkSourceVersionLabel` | string or null | no | Fork Source Version Label. |
| `forkSourceProjectName` | string or null | no | Fork Source Project Name. |
| `upstreamProjectName` | string or null | no | Upstream Project Name. |
| `revisionLocked` | boolean | no | Tenant-admin lock: revision cannot be soft-deleted by non-admins. |
| `metadata` | object or null | no | Revision-level JSON (deprecation, sunset, successor revision id, lifecycle tag, etc.). |
| `lifecycle` | string | no | Governance lifecycle tag: stable \| beta \| deprecated \| archived (#739); aligns with metadata.lifecycle and #507 deprecation when unset. |
| `qualityScore` | integer or null | no | Stored 0-100 quality score for this revision (#5259); null when the revision has not been linted yet. Open GET .../lint to compute and store it. |
| `qualityGrade` | string or null | no | Stored A-F grade matching qualityScore; null when unscored. |
| `securityScore` | integer or null | no | Stored 0-100 security score for this revision (ASP-1.3), read from the newest persisted clx-axis-v1 evaluation; null when the security axis is not assessed (no security rule pack evaluated the revision, or its style guide disables the pack). |
| `securityGrade` | string or null | no | Stored A-F grade matching securityScore; null when securityScore is null. |
| `unpublishReason` | string or null | no | Reason recorded with the most recent unpublish (#3213); null when never unpublished or no reason was given. |
| `unpublishedAt` | string (date-time) or string or null | no | When the revision was most recently unpublished (#3213). |
| `unpublishedBy` | string or null | no | User id that most recently unpublished the revision (#3213). |
| `creator_name` | string or null | no | Creator Name. |
| `creator_email` | string or null | no | Creator Email. |
| `project_name` | string or null | no | Project Name. |
| `project_slug` | string or null | no | Project Slug. |
| `created_at` | string (date-time) or string or null | no | Creation timestamp (ISO 8601). |
| `updated_at` | string (date-time) or string or null | no | Last update timestamp (ISO 8601). |
| `copied_classes` | integer or null | no | Create only: classes copied from source_version_id. |
| `copied_paths` | integer or null | no | Create only, with copyPaths: paths copied from source_version_id (#771). |
| `copied_operations` | integer or null | no | Create only, with copyPaths: operations copied with those paths (#771). |
| `copy_warning` | string or null | no | Create only: why nothing was copied (e.g. the source version was not found). |
| `dryRun` | boolean | no | Dry Run. |
| `tagsMoved` | array of `UnpublishTagMove` | no | Tags Moved. |
| `tagsKept` | array of `UnpublishTagKept` | no | Tags Kept. |
| `previousPublishedVersionId` | string or null | no | Revision the tags move to: the project's next-most-recent published revision. |
| `previousPublishedVersionLabel` | string or null | no | Previous Published Version Label. |
| `publishedVersionsRemaining` | integer | no | Published revisions the project has once this one is unpublished. |
| `notify` | boolean | no | Whether a version.unpublished webhook is (or would be) sent. |
| `webhookSubscribers` | integer or null | no | Active push-webhook subscriptions notified; null when the count could not be read. |

### `VersionUpdateRequest` {#schema-versionupdaterequest}

Request model for updating a version.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `shortMessage` | string or null | no | Short Message. |
| `changelog` | string or null | no | Changelog. |
| `enabled` | boolean or null | no | Whether the resource is active. |
| `revisionLocked` | boolean or null | no | Tenant admins only: lock revision against deletion. |
| `metadata` | object or null | no | Shallow-merge into versions.metadata (deprecation fields, lifecycle tag #739, etc.). |
