---
title: "Jobs"
description: "REST endpoints tagged jobs: 5 operations."
sidebar_position: 53
tags: [rest, reference]
generated: apiome-rest/scripts/generate_rest_reference_docs.py
---

<!-- GENERATED FILE — do not edit by hand.
     Regenerate with: cd apiome-rest && uv run python scripts/generate_rest_reference_docs.py -->

Generated from `apiome-rest/openapi.yaml` (API version **1.796.10**) — do not edit by hand. How to authenticate is on the [REST API reference](./index.mdx#authentication).

Tag: `jobs` · 5 operations

## `GET /v1/jobs/{job_id}` {#get-job-v1-jobs-job-id-get}

**Get a job**

Any background job's state (`queued`, `running`, `succeeded`, `failed`, `cancelled`), progress, attempts, result and error. While the job is unfinished the response carries `Retry-After`; send the `ETag` back in `If-None-Match` and an unchanged job answers `304`. A job-creating operation's `202` names this resource in its `Location` header.

Operation id: `get_job_v1_jobs__job_id__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `job_id` | path | string | yes | The job id (an import's `job_id` is one). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get a job. | `application/json` [`JobResource`](#schema-jobresource) |
| 304 | Not modified: the `If-None-Match` tag still matches. No body. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `DELETE /v1/jobs/{job_id}` {#delete-job-v1-jobs-job-id-delete}

**Cancel a job (DELETE)**

The same as `POST /v1/jobs/{job_id}/cancel`.

Operation id: `delete_job_v1_jobs__job_id__delete`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `job_id` | path | string | yes | The job id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for cancel a job (delete). | `application/json` [`JobResource`](#schema-jobresource) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/jobs/{job_id}/cancel` {#cancel-job-v1-jobs-job-id-cancel-post}

**Cancel a job**

Cancel a queued job at once, or ask a running one to stop at its next safe point (`cancel_requested` turns true; poll until `done`). A finished job is returned unchanged.

Operation id: `cancel_job_v1_jobs__job_id__cancel_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `job_id` | path | string | yes | The job id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for cancel a job. | `application/json` [`JobResource`](#schema-jobresource) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/jobs/{job_id}/result` {#get-job-result-v1-jobs-job-id-result-get}

**Get a job's result**

The answer of a job-creating operation whose work ran in a worker (conversion and round-trip, JOB-1.16): `202` with the job resource and `Retry-After` while the job is unfinished; once it succeeded, the response the operation would have given, with its own status (a `200` result, or a refusal such as `404` or `422`), read from the job row or, for a large result, from object storage (`result_ref`). A failed or cancelled job answers `409` with its error; a large result no longer stored answers `410`. A kind that keeps its own status (`import.spec`) answers `200` with the job's small result. Reading the result needs the grant its operation needs: `projects:create` for a committed conversion (`convert.commit`); a preview or a round-trip needs only access to the job's tenant.

Operation id: `get_job_result_v1_jobs__job_id__result_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `job_id` | path | string | yes | The job id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get a job's result. | `application/json` any |
| 202 | The job is unfinished; poll again after `Retry-After`. | `application/json` [`JobResource`](#schema-jobresource) |
| 403 | The caller lacks the grant the job's operation needs (`projects:create` for `convert.commit`). | — |
| 409 | The job failed or was cancelled: `detail`, `job_id`, `state`. | — |
| 410 | The job's large result is no longer stored; submit the work again. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/jobs` {#list-jobs-v1-tenants-tenant-slug-jobs-get}

**List the tenant's jobs**

The tenant's background jobs, newest first. Filter by `state` (repeat it, or separate states with commas) and `kind`. Pages by `cursor`: pass the previous page's `next_cursor` until `has_more` is false. Finished jobs are kept for `APIOME_JOB_RETENTION_HOURS`.

Operation id: `list_jobs_v1_tenants__tenant_slug__jobs_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `limit` | query | integer | no | Page size. At most 200. |
| `cursor` | query | string or null | no | Opaque cursor from the previous page (`next_cursor`, or the `X-Next-Cursor` header). Omit for the first page. |
| `state` | query | array of string or null | no | Only jobs in these states: queued, running, succeeded, failed, cancelled. |
| `kind` | query | string or null | no | Only jobs of this kind, such as `import.spec`. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list the tenant's jobs. | `application/json` [`JobListResponse`](#schema-joblistresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## Schemas used {#schemas-used}

### `HTTPValidationError` {#schema-httpvalidationerror}

Validation error response emitted when request data fails schema checks.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `detail` | array of `ValidationError` | no | Detail. |

### `JobListResponse` {#schema-joblistresponse}

One page of the tenant's jobs, newest first.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `jobs` | array of [`JobResource`](#schema-jobresource) | yes | Jobs. |
| `limit` | integer | yes | Page size applied to this response. |
| `has_more` | boolean | no | Whether another page exists. |
| `next_cursor` | string or null | no | Pass as `cursor` to read the next page; null on the last page. |

### `JobResource` {#schema-jobresource}

One background job, whatever its kind (JOB-1.7, #7905).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | string | yes | The job id. A feature's own job id (an import's `job_id`) is the same id. |
| `kind` | string | yes | The job kind, such as `import.spec`. |
| `state` | `JobState` | yes | `queued`, `running`, `succeeded`, `failed` or `cancelled`; the last three are final. |
| `done` | boolean | yes | True once the state is final: stop polling. |
| `progress` | integer or null | no | Percent complete when the kind reports it; null otherwise. The feature's own status endpoint carries its detailed progress. |
| `attempts` | integer | yes | Attempts so far, the current one included while running. |
| `max_attempts` | integer | yes | Attempts before the job fails for good. |
| `cancel_requested` | boolean | yes | Someone asked the running job to stop. |
| `result` | object or null | no | Small JSON outcome, once succeeded. |
| `result_ref` | string or null | no | Reference to a larger outcome in object storage. |
| `error` | string or null | no | The error of the last failed attempt. |
| `created_at` | string (date-time) or null | no | When the job was submitted. |
| `finished_at` | string (date-time) or null | no | When the job reached a final state. |
| `links` | `JobResourceLinks` | yes | Links. |
