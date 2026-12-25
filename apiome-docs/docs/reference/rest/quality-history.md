---
title: "Quality history"
description: "REST endpoints tagged quality-history: 4 operations."
sidebar_position: 88
tags: [rest, reference]
generated: apiome-rest/scripts/generate_rest_reference_docs.py
---

<!-- GENERATED FILE — do not edit by hand.
     Regenerate with: cd apiome-rest && uv run python scripts/generate_rest_reference_docs.py -->

Generated from `apiome-rest/openapi.yaml` (API version **1.796.10**) — do not edit by hand. How to authenticate is on the [REST API reference](./index.mdx#authentication).

Tag: `quality-history` · 4 operations

## `GET /v1/tenants/{tenant_slug}/projects/{project_ref}/quality/history` {#get-project-quality-history-v1-tenants-tenant-slug-projects-project-ref-quality-history-get}

**A project's quality history**

Every quality snapshot of the project's versions, newest first: one is recorded each time a version is scored (import, edit, publish, repository, and later scheduled and CI runs). Everyone in the workspace reads the same history. Scores are shown as recorded: a change to a style guide does not re-score versions already scored.

Requires `projects:view`.

Operation id: `get_project_quality_history_v1_tenants__tenant_slug__projects__project_ref__quality_history_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_ref` | path | string | yes | Path parameter identifying the project ref segment. |
| `limit` | query | integer | no | Page size (at most 200). |
| `cursor` | query | string or null | no | `next_cursor` of the previous page. |
| `since` | query | string or null | no | Only snapshots taken at or after this ISO-8601 instant. |
| `until` | query | string or null | no | Only snapshots taken at or before this ISO-8601 instant. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for a project's quality history. | `application/json` [`QualitySnapshotPage`](#schema-qualitysnapshotpage) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/projects/{project_ref}/versions/{version_ref}/quality/snapshots` {#capture-quality-snapshot-v1-tenants-tenant-slug-projects-project-ref-versions-version-ref-quality-snapshots-post}

**Score a version after an import and record the snapshot**

Scores the version on the server, stores the score on the version and records a quality snapshot with `source` `import` or `repository`. The import wizard and the repository file import call this when an import finishes. Calling it again for an unchanged version records nothing new and returns the newest snapshot.

A worker scores the version. The request waits briefly (`Prefer: wait=N`) and answers `201` with the snapshot, or `202` with the job's `job_id` and `status_path` when the scoring takes longer; the snapshot is then recorded when the job finishes.

Requires `imports:create`.

Operation id: `capture_quality_snapshot_v1_tenants__tenant_slug__projects__project_ref__versions__version_ref__quality_snapshots_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_ref` | path | string | yes | Path parameter identifying the project ref segment. |
| `version_ref` | path | string | yes | Path parameter identifying the version ref segment. |
| `Prefer` | header | string or null | no | RFC 7240 preferences. `wait=N` waits up to N seconds (at most `APIOME_JOB_SUBMIT_MAX_WAIT_SECONDS`, 10 by default) for the job to finish; `respond-async` alone answers 202 at once. Without it the server waits `APIOME_JOB_SUBMIT_WAIT_SECONDS` (2 by default). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (optional)

Request body for score a version after an import and record the snapshot.

- `application/json` — [`QualitySnapshotCaptureIn`](#schema-qualitysnapshotcapturein)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 201 | Successful response for score a version after an import and record the snapshot. | `application/json` [`QualitySnapshotOut`](#schema-qualitysnapshotout) |
| 202 | The job is still queued or running. Poll `Location` (the job resource) or the operation's own status path, waiting `Retry-After` seconds between reads. | `application/json` [`QualityCaptureAccepted`](#schema-qualitycaptureaccepted) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/quality/as-of` {#get-quality-as-of-v1-tenants-tenant-slug-quality-as-of-get}

**Each project's quality as of a date**

Each project's newest quality snapshot taken at or before `at` (now when omitted), ordered by project id. A project with no snapshot by then is left out. `project` narrows it to one project.

Requires `projects:view`.

Operation id: `get_quality_as_of_v1_tenants__tenant_slug__quality_as_of_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `at` | query | string or null | no | ISO-8601 instant; now when omitted. |
| `project` | query | string or null | no | Only this project (slug or id). |
| `limit` | query | integer | no | Page size (at most 200). |
| `cursor` | query | string or null | no | `next_cursor` of the previous page. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for each project's quality as of a date. | `application/json` [`QualitySnapshotPage`](#schema-qualitysnapshotpage) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/quality/history` {#get-workspace-quality-history-v1-tenants-tenant-slug-quality-history-get}

**The workspace's quality history**

The workspace roll-up: every project's quality snapshots, newest first. Use `since` and `until` to read a window.

Requires `projects:view`.

Operation id: `get_workspace_quality_history_v1_tenants__tenant_slug__quality_history_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `limit` | query | integer | no | Page size (at most 200). |
| `cursor` | query | string or null | no | `next_cursor` of the previous page. |
| `since` | query | string or null | no | Only snapshots taken at or after this ISO-8601 instant. |
| `until` | query | string or null | no | Only snapshots taken at or before this ISO-8601 instant. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for the workspace's quality history. | `application/json` [`QualitySnapshotPage`](#schema-qualitysnapshotpage) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## Schemas used {#schemas-used}

### `HTTPValidationError` {#schema-httpvalidationerror}

Validation error response emitted when request data fails schema checks.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `detail` | array of `ValidationError` | no | Detail. |

### `QualityCaptureAccepted` {#schema-qualitycaptureaccepted}

A quality capture that is still queued or running (the ``202`` body).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `job_id` | string | yes | The scoring job's id. |
| `state` | `JobState` | yes | The job's state when the answer was made. |
| `status_path` | string | yes | `GET` this path for the job's state. |
| `version_record_id` | string | yes | The version being scored. |

### `QualitySnapshotCaptureIn` {#schema-qualitysnapshotcapturein}

What finished: an import, or an import from a repository file.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `source` | enum `"import"`, `"repository"` | no | `import` (default) or `repository`. |

### `QualitySnapshotOut` {#schema-qualitysnapshotout}

One quality snapshot: a version's score at the moment it was scored.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | string | yes | Snapshot id. |
| `project_id` | string | yes | The project. |
| `version_id` | string | yes | The scored revision (`versions.id`). |
| `version_label` | string or null | no | The revision's version label. |
| `taken_at` | string | yes | When the score was taken (ISO-8601). |
| `source` | string | yes | What scored it: import, edit, publish, scheduled, ci, repository or backfill. |
| `actor_id` | string or null | no | The user who caused it, when one did. |
| `score` | integer | yes | Quality score, 0-100. |
| `grade` | string | yes | Grade A-F. |
| `axis_scores` | object | no | Per-axis scores. |
| `severity_counts` | map of integer | no | Findings by severity. |
| `rule_counts` | map of integer | no | Findings by rule id. |
| `report_fingerprint` | string or null | no | The scored report's fingerprint. |
| `style_guide_id` | string or null | no | The style guide it was scored against. |
| `style_guide_revision_id` | string or null | no | The style-guide revision it was scored against. |
| `policy_version_id` | string or null | no | The policy pack in force for that guide when it was scored. |
| `rules_versions_known` | boolean | yes | False when the style-guide and policy versions were not recorded (backfilled). |
| `coverage` | object or null | no | How much was checked: `rules` (applicable, ran, skipped, errored) and `objects` (operations, schemas, parameters: total, examined, share). Null when not recorded. |
| `incomplete` | boolean | yes | True when a rule errored: the score is not a complete one. |

### `QualitySnapshotPage` {#schema-qualitysnapshotpage}

One page of snapshots.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `items` | array of [`QualitySnapshotOut`](#schema-qualitysnapshotout) | yes | Items. |
| `has_more` | boolean | yes | Whether another page exists. |
| `next_cursor` | string or null | no | Cursor of the next page. |
