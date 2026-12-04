---
title: "Agreements"
description: "REST endpoints tagged agreements: 12 operations."
sidebar_position: 8
tags: [rest, reference]
generated: apiome-rest/scripts/generate_rest_reference_docs.py
---

<!-- GENERATED FILE — do not edit by hand.
     Regenerate with: cd apiome-rest && uv run python scripts/generate_rest_reference_docs.py -->

Generated from `apiome-rest/openapi.yaml` (API version **1.764.0**) — do not edit by hand. How to authenticate is on the [REST API reference](./index.mdx#authentication).

Tag: `agreements` · 12 operations

## `GET /v1/tenants/{tenant_slug}/agreements` {#list-workspace-agreements-v1-tenants-tenant-slug-agreements-get}

**List agreements**

One page of the workspace's agreements, newest first.

Filters: `status` (repeat for several), `party` (a party with exactly this name), and `effective_from` / `effective_to` (agreements in effect at some point in the range; an agreement with no start or end date is open-ended on that side). Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `list_workspace_agreements_v1_tenants__tenant_slug__agreements_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `status` | query | array of enum `"draft"`, `"in_review"`, `"active"`, `"expired"`, `"terminated"`, `"violated"` or null | no | Keep only these statuses. |
| `party` | query | string or null | no | Keep only agreements with this party. |
| `effective_from` | query | string (date) or null | no | In effect on or after this day. |
| `effective_to` | query | string (date) or null | no | In effect on or before this day. |
| `limit` | query | integer | no | Page size. |
| `cursor` | query | string or null | no | The previous page's `next_cursor`. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list agreements. | `application/json` [`AgreementPage`](#schema-agreementpage) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/agreements` {#create-workspace-agreement-v1-tenants-tenant-slug-agreements-post}

**Create an agreement**

Create a draft agreement with its parties (at least one provider and one consumer), its terms and its effective dates. Writes version 1 and a `create` event. `ETag` is the version. Requires `agreements:create`; API keys need `agreements:write`.

Operation id: `create_workspace_agreement_v1_tenants__tenant_slug__agreements_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for create an agreement.

- `application/json` — [`AgreementCreateBody`](#schema-agreementcreatebody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 201 | Successful response for create an agreement. | `application/json` [`AgreementOut`](#schema-agreementout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}` {#read-workspace-agreement-v1-tenants-tenant-slug-agreements-agreement-id-get}

**Read an agreement**

An agreement with its current terms. `ETag` is the current version: send it as `If-Match` on an edit. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `read_workspace_agreement_v1_tenants__tenant_slug__agreements__agreement_id__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for read an agreement. | `application/json` [`AgreementOut`](#schema-agreementout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PUT /v1/tenants/{tenant_slug}/agreements/{agreement_id}` {#update-workspace-agreement-v1-tenants-tenant-slug-agreements-agreement-id-put}

**Edit a draft agreement**

Replace a draft's whole content. Writes the next version and an `update` event. Only a draft can be edited (`409 agreement_not_a_draft`). With `If-Match: "v<n>"` the edit is `412` when the agreement is no longer at version n. Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `update_workspace_agreement_v1_tenants__tenant_slug__agreements__agreement_id__put`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `If-Match` | header | string or null | no | ETag of the resource version being updated (optimistic concurrency). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for edit a draft agreement.

- `application/json` — [`AgreementUpdateBody`](#schema-agreementupdatebody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for edit a draft agreement. | `application/json` [`AgreementOut`](#schema-agreementout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PATCH /v1/tenants/{tenant_slug}/agreements/{agreement_id}` {#patch-workspace-agreement-v1-tenants-tenant-slug-agreements-agreement-id-patch}

**Change some fields of a draft agreement**

Change only the fields sent — the terms editor sends `terms` alone, the whole list in the order the clauses are shown. The merged content is checked as `PUT` checks it, then written as the next version with an `update` event. Only a draft can be edited (`409 agreement_not_a_draft`). With `If-Match: "v<n>"` the edit is `412` when the agreement is no longer at version n; without it, the edit is `412` when someone else wrote between this call's read and its write. Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `patch_workspace_agreement_v1_tenants__tenant_slug__agreements__agreement_id__patch`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `If-Match` | header | string or null | no | ETag of the resource version being updated (optimistic concurrency). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for change some fields of a draft agreement.

- `application/json` — [`AgreementPatchBody`](#schema-agreementpatchbody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for change some fields of a draft agreement. | `application/json` [`AgreementOut`](#schema-agreementout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `DELETE /v1/tenants/{tenant_slug}/agreements/{agreement_id}` {#delete-workspace-agreement-v1-tenants-tenant-slug-agreements-agreement-id-delete}

**Delete a draft agreement**

Delete a draft with its versions and events. Any other status is `409 agreement_not_a_draft`: an agreement that was ever submitted keeps its history. Requires `agreements:delete`; API keys need full access.

Operation id: `delete_workspace_agreement_v1_tenants__tenant_slug__agreements__agreement_id__delete`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for delete a draft agreement. | `application/json` [`AgreementDeletedOut`](#schema-agreementdeletedout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/agreements/{agreement_id}/activate` {#activate-workspace-agreement-v1-tenants-tenant-slug-agreements-agreement-id-activate-post}

**Activate an agreement**

Move an agreement in review to `active`. A draft must be submitted first: any status but `in_review` is `409 invalid_transition`. Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `activate_workspace_agreement_v1_tenants__tenant_slug__agreements__agreement_id__activate_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (optional)

Request body for activate an agreement.

- `application/json` — [`AgreementTransitionBody`](#schema-agreementtransitionbody) or null

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for activate an agreement. | `application/json` [`AgreementOut`](#schema-agreementout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/events` {#list-agreement-events-v1-tenants-tenant-slug-agreements-agreement-id-events-get}

**List an agreement's events**

What happened to the agreement, newest first: created, edited, and each status move with who made it and why. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `list_agreement_events_v1_tenants__tenant_slug__agreements__agreement_id__events_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `limit` | query | integer | no | Page size. |
| `cursor` | query | string or null | no | The previous page's `next_cursor`. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list an agreement's events. | `application/json` [`AgreementEventPage`](#schema-agreementeventpage) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/agreements/{agreement_id}/submit` {#submit-workspace-agreement-v1-tenants-tenant-slug-agreements-agreement-id-submit-post}

**Submit an agreement for review**

Move a draft to `in_review`. Any other status is `409 invalid_transition`. An optional `reason` is kept on the event. Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `submit_workspace_agreement_v1_tenants__tenant_slug__agreements__agreement_id__submit_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (optional)

Request body for submit an agreement for review.

- `application/json` — [`AgreementTransitionBody`](#schema-agreementtransitionbody) or null

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for submit an agreement for review. | `application/json` [`AgreementOut`](#schema-agreementout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/agreements/{agreement_id}/terminate` {#terminate-workspace-agreement-v1-tenants-tenant-slug-agreements-agreement-id-terminate-post}

**Terminate an agreement**

Move an active agreement to `terminated`. Any other status is `409 invalid_transition`. Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `terminate_workspace_agreement_v1_tenants__tenant_slug__agreements__agreement_id__terminate_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (optional)

Request body for terminate an agreement.

- `application/json` — [`AgreementTransitionBody`](#schema-agreementtransitionbody) or null

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for terminate an agreement. | `application/json` [`AgreementOut`](#schema-agreementout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/versions` {#list-agreement-versions-v1-tenants-tenant-slug-agreements-agreement-id-versions-get}

**List an agreement's versions**

The agreement's write-once version snapshots, newest first: how its terms evolved. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `list_agreement_versions_v1_tenants__tenant_slug__agreements__agreement_id__versions_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `limit` | query | integer | no | Page size. |
| `cursor` | query | string or null | no | The previous page's `next_cursor`. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list an agreement's versions. | `application/json` [`AgreementVersionPage`](#schema-agreementversionpage) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/versions/{number}` {#read-agreement-version-v1-tenants-tenant-slug-agreements-agreement-id-versions-number-get}

**Read an agreement version**

One version snapshot. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `read_agreement_version_v1_tenants__tenant_slug__agreements__agreement_id__versions__number__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `number` | path | integer | yes | The version number. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for read an agreement version. | `application/json` [`AgreementVersionOut`](#schema-agreementversionout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## Schemas used {#schemas-used}

### `AgreementCreateBody` {#schema-agreementcreatebody}

The body of ``POST …/agreements``: a new draft.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `title` | string | yes | The agreement's title. |
| `description` | string or null | no | What the agreement is for. |
| `parties` | array of `Party` | yes | The organizations taking part: at least one provider and one consumer. |
| `terms` | array of `UptimeTerm` or `LatencyTerm` or `ErrorRateTerm` or `RateLimitTerm` or `DataRetentionTerm` | no | The SLA clauses. |
| `effective_start` | string (date) or null | no | The first day the agreement is in effect. |
| `effective_end` | string (date) or null | no | The last day; on or after the start. |
| `renewal_date` | string (date) or null | no | When the agreement is up for renewal. |

### `AgreementDeletedOut` {#schema-agreementdeletedout}

What a delete removed.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | string | yes | Stable resource identifier. |
| `deleted` | boolean | no | Deleted. |

### `AgreementEventPage` {#schema-agreementeventpage}

One page of an agreement's events, newest first.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `items` | array of `AgreementEventOut` | yes | Items. |
| `next_cursor` | string or null | no | Next Cursor. |

### `AgreementOut` {#schema-agreementout}

An agreement with its current content.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | string | yes | Stable resource identifier. |
| `title` | string | yes | Title. |
| `description` | string or null | no | Free-text description. |
| `status` | enum `"draft"`, `"in_review"`, `"active"`, `"expired"`, `"terminated"`, `"violated"` | yes | Status. |
| `parties` | array of `Party` | yes | Parties. |
| `terms` | array of `UptimeTerm` or `LatencyTerm` or `ErrorRateTerm` or `RateLimitTerm` or `DataRetentionTerm` | yes | Terms. |
| `effective_start` | string (date) or null | no | Effective Start. |
| `effective_end` | string (date) or null | no | Effective End. |
| `renewal_date` | string (date) or null | no | Renewal Date. |
| `version` | integer | yes | The number of the current version. |
| `created_by` | string or null | no | Created By. |
| `updated_by` | string or null | no | Updated By. |
| `created_at` | string (date-time) | yes | Creation timestamp (ISO 8601). |
| `updated_at` | string (date-time) | yes | Last update timestamp (ISO 8601). |

### `AgreementPage` {#schema-agreementpage}

One page of agreements.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `items` | array of [`AgreementOut`](#schema-agreementout) | yes | Items. |
| `next_cursor` | string or null | no | Send as `cursor` for the next page. |

### `AgreementPatchBody` {#schema-agreementpatchbody}

The body of ``PATCH …/agreements/{id}``: only the fields sent change — CAG-1.2 (#6976).

The terms editor sends ``terms`` alone: the whole list, in the order the clauses are shown. The
merged content is checked as a whole, as ``PUT`` checks it.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `title` | string or null | no | Title. |
| `description` | string or null | no | Free-text description. |
| `parties` | array of `Party` or null | no | Parties. |
| `terms` | array of `UptimeTerm` or `LatencyTerm` or `ErrorRateTerm` or `RateLimitTerm` or `DataRetentionTerm` or null | no | The whole new list. |
| `effective_start` | string (date) or null | no | Effective Start. |
| `effective_end` | string (date) or null | no | Effective End. |
| `renewal_date` | string (date) or null | no | Renewal Date. |

### `AgreementTransitionBody` {#schema-agreementtransitionbody}

The optional body of ``POST …/{id}/submit|activate|terminate``.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `reason` | string or null | no | Why, kept on the event. |

### `AgreementUpdateBody` {#schema-agreementupdatebody}

The body of ``PUT …/agreements/{id}``: the draft's whole new content (a full replacement).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `title` | string | yes | The agreement's title. |
| `description` | string or null | no | What the agreement is for. |
| `parties` | array of `Party` | yes | The organizations taking part: at least one provider and one consumer. |
| `terms` | array of `UptimeTerm` or `LatencyTerm` or `ErrorRateTerm` or `RateLimitTerm` or `DataRetentionTerm` | no | The SLA clauses. |
| `effective_start` | string (date) or null | no | The first day the agreement is in effect. |
| `effective_end` | string (date) or null | no | The last day; on or after the start. |
| `renewal_date` | string (date) or null | no | When the agreement is up for renewal. |

### `AgreementVersionOut` {#schema-agreementversionout}

A write-once snapshot of an agreement's content.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `number` | integer | yes | Number. |
| `title` | string | yes | Title. |
| `description` | string or null | no | Free-text description. |
| `parties` | array of `Party` | yes | Parties. |
| `terms` | array of object | yes | The terms as they were at this version, in the shape of their time: snapshots are write-once, so a version written before CAG-1.2 keeps the per-type fields of CAG-1.1 (`target_percent`, `threshold_ms`…). The live agreement's `terms` are always in the current `Term` shape. |
| `effective_start` | string (date) or null | no | Effective Start. |
| `effective_end` | string (date) or null | no | Effective End. |
| `renewal_date` | string (date) or null | no | Renewal Date. |
| `content_hash` | string | yes | SHA-256 (hex) of the canonical JSON of the content. |
| `author` | string or null | no | Author. |
| `created_at` | string (date-time) | yes | Creation timestamp (ISO 8601). |

### `AgreementVersionPage` {#schema-agreementversionpage}

One page of an agreement's versions, newest first.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `items` | array of [`AgreementVersionOut`](#schema-agreementversionout) | yes | Items. |
| `next_cursor` | string or null | no | Next Cursor. |

### `HTTPValidationError` {#schema-httpvalidationerror}

Validation error response emitted when request data fails schema checks.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `detail` | array of `ValidationError` | no | Detail. |
