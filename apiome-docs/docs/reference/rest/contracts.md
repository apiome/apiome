---
title: "Contracts"
description: "REST endpoints tagged contracts: 15 operations."
sidebar_position: 31
tags: [rest, reference]
generated: apiome-rest/scripts/generate_rest_reference_docs.py
---

<!-- GENERATED FILE — do not edit by hand.
     Regenerate with: cd apiome-rest && uv run python scripts/generate_rest_reference_docs.py -->

Generated from `apiome-rest/openapi.yaml` (API version **1.730.0**) — do not edit by hand. How to authenticate is on the [REST API reference](./index.mdx#authentication).

Tag: `contracts` · 15 operations

## `GET /v1/contracts/exchange-schema` {#get-exchange-schema-v1-contracts-exchange-schema-get}

**Get the exchange document JSON Schema**

The JSON Schema (2020-12) of `apiome.contract.exchange/v1`: a document of HTTP exchanges — a request, a response or both, with ordered headers and a decoded `json`, `text` or `base64` body — that a contract check reads. No credential is needed. The CLI embeds the same schema.

Operation id: `get_exchange_schema_v1_contracts_exchange_schema_get`

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | The schema document. | `application/schema+json` any |

## `GET /v1/tenants/{tenant_slug}/contracts` {#list-saved-contracts-v1-tenants-tenant-slug-contracts-get}

**List contracts**

One page of the workspace's saved contracts, ordered by handle.

Filters: `q` (a substring of the handle, name or description), `project` and `owner` (an id or a slug), `label` (exact), `verdict` (the latest run's: every contract is `never-run` until it is run) and `state=deleted` (the deleted contracts, to restore one). Pages hold at most 100; follow `next_cursor`.

Requires `contracts:view`; API keys need `contracts:read`.

Operation id: `list_saved_contracts_v1_tenants__tenant_slug__contracts_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `q` | query | string or null | no | A substring of the handle, name or description. |
| `project` | query | string or null | no | Only contracts bound to this project (id or slug). |
| `owner` | query | string or null | no | Only contracts owned by this team (id or slug). |
| `label` | query | string or null | no | Only contracts carrying this label. |
| `verdict` | query | enum `"passed"`, `"failed"`, `"unchecked"`, `"never-run"` or null | no | Only contracts whose latest run has this verdict. |
| `state` | query | enum `"live"`, `"deleted"` | no | `deleted` lists the deleted contracts. |
| `limit` | query | integer | no | Page size (at most 100). |
| `cursor` | query | string or null | no | `next_cursor` of the previous page. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list contracts. | `application/json` [`ContractPage`](#schema-contractpage) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/contracts` {#create-saved-contract-v1-tenants-tenant-slug-contracts-post}

**Create a contract**

Save a contract bound to a project, with its first cases (revision 1, possibly with no cases).

Cases come as `cases` (exchanges with optional `tags` and `enabled`) or as raw `input` text (exchange JSON, a HAR capture, HTTP messages or a curl command; `source` says which). Every exchange is redacted before it is stored. Each case is resolved against the version the policy names and the result is returned as `advice`: a case that resolves to no operation is saved and flagged.

At most 500 cases (`413`). A handle a live contract has is `409`. Requires `contracts:create`; API keys need `contracts:write`.

Operation id: `create_saved_contract_v1_tenants__tenant_slug__contracts_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for create a contract.

- `application/json` — [`ContractCreateBody`](#schema-contractcreatebody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 201 | Successful response for create a contract. | `application/json` [`ContractWriteOut`](#schema-contractwriteout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/contracts/check` {#check-contract-exchanges-v1-tenants-tenant-slug-contracts-check-post}

**Check exchanges against a version**

Check recorded HTTP exchanges — requests, responses or both — against one version of a spec, and store nothing.

- **`spec`** — `project/{slug}/{version}` or `catalog/{item}/{version}`; `{version}` is a version label (drafts included), a revision id, `latest` (the newest revision) or `latest-published` (a project's newest published revision).
- **Exchanges** — exactly one of `exchanges` (an `apiome.contract.exchange/v1` document, one exchange or an array) and `input` (raw text: exchange JSON, a HAR capture, HTTP messages or a curl command; `source` says which, detected otherwise). At most 5,000 exchanges, 2 MiB per body.
- **Options** — `profile` (`strict`, `balanced`, `lenient`), `mode` (`provider` or `consumer` reading of responses), `ignore` rules (`code`, `pointer`, `operation`, a required `reason`, an optional `expires`) and `base_path` (replaces the spec's servers).

The report has one entry per exchange (verdict `passed`, `failed` or `unchecked`, the resolved operation and the findings), a `summary` (counts by verdict, by operation and by code), `coverage` (every operation of the version and how many exchanges reached it) and the expired ignore rules. `Accept: application/junit+xml`, `text/markdown` or `application/sarif+json` renders the same report in that format.

A batch is checked whole within the time budget or refused (`413 contracts-check-over-time-budget`) — never answered in part. Requires `versions:view`; API keys need `contracts:check`.

Operation id: `check_contract_exchanges_v1_tenants__tenant_slug__contracts_check_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `accept` | header | string or null | no | Requested response content type (``Accept`` header). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for check exchanges against a version.

- `application/json` — object

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `spec` | string | yes | The version to check against: `project/{slug}/{version}` or `catalog/{item}/{version}`; `{version}` is a version label (drafts included), a revision id, `latest` or `latest-published` (projects only). |
| `exchanges` | any or null | no | An `apiome.contract.exchange/v1` document, one exchange, or an array of exchanges (at most 5,000). Exactly one of `exchanges` and `input`. |
| `input` | string or null | no | Raw text to read the exchanges from: exchange JSON, a HAR capture, HTTP messages or a curl command. |
| `source` | enum `"json"`, `"har"`, `"http"`, `"curl"` or null | no | How to read `input`; detected when left out. Only with `input`. |
| `profile` | enum `"strict"`, `"balanced"`, `"lenient"` | no | The strictness profile: what severity each rule code has. |
| `mode` | enum `"provider"`, `"consumer"` | no | How responses are read: `provider` (must satisfy the schema) or `consumer` (fields relied on). |
| `ignore` | array of object or null | no | Ignore rules: `code`, `pointer`, `operation`, a required `reason` and an optional `expires`. |
| `base_path` | string or null | no | A base path to remove from every request path instead of the spec's servers (`/v2`). |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | The check report, in the format `Accept` asks for. | `application/json` object; `application/junit+xml` string; `text/markdown` string; `application/sarif+json` object |
| 400 | `contracts-check-reference-invalid`: a malformed, registry or type-qualified reference. | — |
| 404 | `contracts-check-reference-not-found`: the project, item or version is not visible. | — |
| 413 | `contracts-check-too-large` (body over the limit), `contracts-check-limit-exceeded` (over 5,000 exchanges or a body over 2 MiB) or `contracts-check-over-time-budget` (split the batch). | — |
| 422 | `contracts-check-request-invalid`, `contracts-check-input-unreadable` (with `reason`, `line`, `index`, `location`), `contracts-check-policy-invalid` or `contracts-check-spec-unreadable` (the version has no HTTP operations). | — |
| 429 | `contracts-check-rate-limited`: over the workspace's budget; see `Retry-After`. | — |

## `GET /v1/tenants/{tenant_slug}/contracts/{contract_slug}` {#read-saved-contract-v1-tenants-tenant-slug-contracts-contract-slug-get}

**Read a contract**

A live contract's settings, binding and latest revision. `ETag` is the latest revision's content hash: send it as `If-Match` on a case write. Requires `contracts:view`; API keys need `contracts:read`.

Operation id: `read_saved_contract_v1_tenants__tenant_slug__contracts__contract_slug__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `contract_slug` | path | string | yes | The contract's handle. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for read a contract. | `application/json` [`ContractOut`](#schema-contractout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PATCH /v1/tenants/{tenant_slug}/contracts/{contract_slug}` {#update-saved-contract-v1-tenants-tenant-slug-contracts-contract-slug-patch}

**Edit a contract**

Change a contract's settings: only the fields sent change; the handle never does. Its cases and revisions are untouched. When the project or the version policy changes, the cases are resolved against the newly bound version and returned as `advice`. Requires `contracts:edit`; API keys need `contracts:write`.

Operation id: `update_saved_contract_v1_tenants__tenant_slug__contracts__contract_slug__patch`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `contract_slug` | path | string | yes | The contract's handle. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for edit a contract.

- `application/json` — [`ContractUpdateBody`](#schema-contractupdatebody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for edit a contract. | `application/json` [`ContractWriteOut`](#schema-contractwriteout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `DELETE /v1/tenants/{tenant_slug}/contracts/{contract_slug}` {#delete-saved-contract-v1-tenants-tenant-slug-contracts-contract-slug-delete}

**Delete a contract**

Soft-delete a contract: it leaves the list and its handle is free again, but its cases and revisions are kept. `GET …/contracts?state=deleted` lists it and `POST …/{id}/restore` brings it back. Requires `contracts:delete`; API keys must be full access.

Operation id: `delete_saved_contract_v1_tenants__tenant_slug__contracts__contract_slug__delete`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `contract_slug` | path | string | yes | The contract's handle. |
| `reason` | query | string or null | no | Why (kept with the contract). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for delete a contract. | `application/json` [`ContractOut`](#schema-contractout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/contracts/{contract_slug}/cases` {#list-contract-cases-v1-tenants-tenant-slug-contracts-contract-slug-cases-get}

**List a contract's cases**

Every case of the contract, in order (at most 500), with the latest revision. `ETag` is that revision's content hash. Requires `contracts:view`; API keys need `contracts:read`.

Operation id: `list_contract_cases_v1_tenants__tenant_slug__contracts__contract_slug__cases_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `contract_slug` | path | string | yes | The contract's handle. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list a contract's cases. | `application/json` [`ContractCaseList`](#schema-contractcaselist) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/contracts/{contract_slug}/cases` {#add-contract-cases-v1-tenants-tenant-slug-contracts-contract-slug-cases-post}

**Add cases**

Add one or many cases, at the end or at `position`: as `cases` (exchanges with optional `tags` and `enabled`) or as raw `input` (exchange JSON, a HAR capture, HTTP messages or a curl command). The cases are redacted, saved as a new revision and resolved against the bound version (`advice`). Send the `ETag` of your read as `If-Match` to be refused (`412`) when someone else changed the cases first. At most 500 cases in a contract (`413`). Requires `contracts:edit`; API keys need `contracts:write`.

Operation id: `add_contract_cases_v1_tenants__tenant_slug__contracts__contract_slug__cases_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `contract_slug` | path | string | yes | The contract's handle. |
| `If-Match` | header | string or null | no | The `ETag` of a read (the latest revision's content hash). A different latest revision is `412`. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for add cases.

- `application/json` — [`ContractCasesAddBody`](#schema-contractcasesaddbody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 201 | Successful response for add cases. | `application/json` [`ContractWriteOut`](#schema-contractwriteout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/contracts/{contract_slug}/cases/reorder` {#reorder-contract-cases-v1-tenants-tenant-slug-contracts-contract-slug-cases-reorder-post}

**Reorder cases**

Put the cases in a new order: `order` names every case id once. Saved as a new revision. Honors `If-Match`. Requires `contracts:edit`; API keys need `contracts:write`.

Operation id: `reorder_contract_cases_v1_tenants__tenant_slug__contracts__contract_slug__cases_reorder_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `contract_slug` | path | string | yes | The contract's handle. |
| `If-Match` | header | string or null | no | The `ETag` of a read (the latest revision's content hash). A different latest revision is `412`. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for reorder cases.

- `application/json` — [`ContractCasesReorderBody`](#schema-contractcasesreorderbody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for reorder cases. | `application/json` [`ContractWriteOut`](#schema-contractwriteout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PATCH /v1/tenants/{tenant_slug}/contracts/{contract_slug}/cases/{case_id}` {#update-contract-case-v1-tenants-tenant-slug-contracts-contract-slug-cases-case-id-patch}

**Edit, enable or disable a case**

Change one case: `name`, `expect`, `operation` (`null` removes the hint), `request`, `response`, `tags` or `enabled` (`false` disables it: a run skips it). An edited exchange is redacted again. Saved as a new revision; honors `If-Match`. Requires `contracts:edit`; API keys need `contracts:write`.

Operation id: `update_contract_case_v1_tenants__tenant_slug__contracts__contract_slug__cases__case_id__patch`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `contract_slug` | path | string | yes | The contract's handle. |
| `case_id` | path | string | yes | The case's id. |
| `If-Match` | header | string or null | no | The `ETag` of a read (the latest revision's content hash). A different latest revision is `412`. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for edit, enable or disable a case.

- `application/json` — [`ContractCaseUpdateBody`](#schema-contractcaseupdatebody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for edit, enable or disable a case. | `application/json` [`ContractWriteOut`](#schema-contractwriteout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `DELETE /v1/tenants/{tenant_slug}/contracts/{contract_slug}/cases/{case_id}` {#delete-contract-case-v1-tenants-tenant-slug-contracts-contract-slug-cases-case-id-delete}

**Delete a case**

Remove one case. Saved as a new revision; earlier revisions keep the case. Honors `If-Match`. Requires `contracts:edit`; API keys need `contracts:write`.

Operation id: `delete_contract_case_v1_tenants__tenant_slug__contracts__contract_slug__cases__case_id__delete`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `contract_slug` | path | string | yes | The contract's handle. |
| `case_id` | path | string | yes | The case's id. |
| `message` | query | string or null | no | The revision's message. |
| `If-Match` | header | string or null | no | The `ETag` of a read (the latest revision's content hash). A different latest revision is `412`. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for delete a case. | `application/json` [`ContractWriteOut`](#schema-contractwriteout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/contracts/{contract_slug}/restore` {#restore-saved-contract-v1-tenants-tenant-slug-contracts-contract-slug-restore-post}

**Restore a deleted contract**

Bring a deleted contract back with its cases and every revision. Name it by its id, or by the handle it had (the most recently deleted contract with that handle). A live contract that has taken the handle since is `409`. Requires `contracts:delete`; API keys must be full access.

Operation id: `restore_saved_contract_v1_tenants__tenant_slug__contracts__contract_slug__restore_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `contract_slug` | path | string | yes | The deleted contract's id, or the handle it had. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for restore a deleted contract. | `application/json` [`ContractOut`](#schema-contractout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/contracts/{contract_slug}/revisions` {#list-contract-revisions-v1-tenants-tenant-slug-contracts-contract-slug-revisions-get}

**List a contract's revisions**

The contract's revisions, newest first, without their cases. Pages hold at most 200; follow `next_before`. Requires `contracts:view`; API keys need `contracts:read`.

Operation id: `list_contract_revisions_v1_tenants__tenant_slug__contracts__contract_slug__revisions_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `contract_slug` | path | string | yes | The contract's handle. |
| `limit` | query | integer | no | Page size (at most 200). |
| `before` | query | integer or null | no | `next_before` of the previous page. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list a contract's revisions. | `application/json` [`ContractRevisionPage`](#schema-contractrevisionpage) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/contracts/{contract_slug}/revisions/{revision_number}` {#read-contract-revision-v1-tenants-tenant-slug-contracts-contract-slug-revisions-revision-number-get}

**Read a revision**

One revision with its cases exactly as they were saved. Requires `contracts:view`; API keys need `contracts:read`.

Operation id: `read_contract_revision_v1_tenants__tenant_slug__contracts__contract_slug__revisions__revision_number__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `contract_slug` | path | string | yes | The contract's handle. |
| `revision_number` | path | integer | yes | The revision number (1 is the first). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for read a revision. | `application/json` [`ContractRevisionOut`](#schema-contractrevisionout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## Schemas used {#schemas-used}

### `ContractCaseList` {#schema-contractcaselist}

A contract's cases, in order (at most 500).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `items` | array of `ContractCaseOut` | yes | Items. |
| `revision` | `ContractRevisionHead` | yes | Revision. |

### `ContractCaseUpdateBody` {#schema-contractcaseupdatebody}

The body of ``PATCH …/cases/{case_id}``: only the fields sent change.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `name` | string or null | no | Human-readable name. |
| `expect` | enum `"valid"`, `"invalid"` or null | no | Expect. |
| `operation` | object or null | no | The operation hint; `null` removes it. |
| `protocol` | string or null | no | Protocol. |
| `request` | object or null | no | Request. |
| `response` | object or null | no | Response. |
| `tags` | array of string or null | no | Associated tag labels. |
| `enabled` | boolean or null | no | `false` disables the case: a run skips it. |
| `message` | string or null | no | The revision's message. |

### `ContractCasesAddBody` {#schema-contractcasesaddbody}

The body of ``POST …/contracts/{slug}/cases``: one or many cases.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `cases` | array of object or null | no | Cases: `apiome.contract.exchange/v1` exchanges with optional `tags` and `enabled`. |
| `input` | string or null | no | Raw text to read cases from: exchange JSON, a HAR capture, HTTP messages or a curl command. |
| `source` | enum `"json"`, `"har"`, `"http"`, `"curl"` or null | no | How to read `input`; detected when left out. |
| `message` | string or null | no | The revision's message. |
| `position` | integer or null | no | Where the first new case goes (0-based); the end when left out. |

### `ContractCasesReorderBody` {#schema-contractcasesreorderbody}

The body of ``POST …/cases/reorder``.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `order` | array of string | yes | Every case id of the contract, once each, in the new order. |
| `message` | string or null | no | The revision's message. |

### `ContractCreateBody` {#schema-contractcreatebody}

The body of ``POST …/contracts``.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `cases` | array of object or null | no | Cases: `apiome.contract.exchange/v1` exchanges with optional `tags` and `enabled`. |
| `input` | string or null | no | Raw text to read cases from: exchange JSON, a HAR capture, HTTP messages or a curl command. |
| `source` | enum `"json"`, `"har"`, `"http"`, `"curl"` or null | no | How to read `input`; detected when left out. |
| `message` | string or null | no | The revision's message. |
| `slug` | string | yes | The handle: lowercase letters, digits and inner hyphens (1–128). |
| `name` | string | yes | Display name (1–255 characters). |
| `project` | string | yes | The bound project: its id or slug. |
| `description` | string or null | no | Free text (at most 5,000 characters). |
| `version_policy` | string | no | `pinned:<version label or revision id>`, `latest-published` (default) or `every-version`. |
| `profile` | string | no | `strict`, `balanced` (default) or `lenient`. |
| `mode` | string | no | `provider` (default) or `consumer`. |
| `ignore` | array of object | no | Ignore rules, as a check takes them (`code`, `pointer`, `operation`, `reason`, `expires`). |
| `owner_team` | string or null | no | The owner team: its id or slug. |
| `consumer` | string or null | no | A consumer of the registry: its id. |
| `labels` | array of string | no | Free-form labels (at most 50). |

### `ContractOut` {#schema-contractout}

A saved contract (its cases are listed separately).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | string | yes | Stable resource identifier. |
| `slug` | string | yes | URL-safe identifier. |
| `name` | string | yes | Human-readable name. |
| `description` | string or null | no | Free-text description. |
| `project` | `ContractRef` | yes | Project. |
| `binding` | enum `"ok"`, `"project-deleted"` | yes | Binding. |
| `version_policy` | string | yes | `pinned:<version>`, `latest-published` or `every-version`. |
| `profile` | string | yes | Profile. |
| `mode` | string | yes | Mode. |
| `ignore` | array of object | no | Ignore. |
| `labels` | array of string | no | Labels. |
| `owner_team` | `ContractRef` or null | no | Owner Team. |
| `consumer` | `ContractRef` or null | no | Consumer. |
| `revision` | `ContractRevisionHead` | yes | Revision. |
| `latest_verdict` | enum `"passed"`, `"failed"`, `"unchecked"`, `"never-run"` | no | `never-run` until the contract is run. |
| `created_at` | string (date-time) or null | no | Creation timestamp (ISO 8601). |
| `created_by_label` | string or null | no | Created By Label. |
| `updated_at` | string (date-time) or null | no | Last update timestamp (ISO 8601). |
| `updated_by_label` | string or null | no | Updated By Label. |
| `deleted_at` | string (date-time) or null | no | Deleted At timestamp (ISO 8601). |
| `deleted_by_label` | string or null | no | Deleted By Label. |
| `delete_reason` | string or null | no | Delete Reason. |

### `ContractPage` {#schema-contractpage}

One page of contracts.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `items` | array of [`ContractOut`](#schema-contractout) | yes | Items. |
| `next_cursor` | string or null | no | Pass as `cursor` for the next page; `null` at the end. |

### `ContractRevisionOut` {#schema-contractrevisionout}

One revision with its cases exactly as they were saved.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `number` | integer | yes | Number. |
| `content_hash` | string | yes | Content Hash. |
| `case_count` | integer | yes | Number of case. |
| `author_label` | string or null | no | Author Label. |
| `message` | string or null | no | Message. |
| `created_at` | string (date-time) or null | no | Creation timestamp (ISO 8601). |
| `cases` | array of object | yes | Cases. |

### `ContractRevisionPage` {#schema-contractrevisionpage}

One page of revisions, newest first.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `items` | array of `ContractRevisionSummary` | yes | Items. |
| `next_before` | integer or null | no | Pass as `before` for the next page; `null` at the end. |

### `ContractUpdateBody` {#schema-contractupdatebody}

The body of ``PATCH …/contracts/{slug}``: only the fields sent change.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `name` | string or null | no | Display name (1–255 characters). |
| `description` | string or null | no | Free text (at most 5,000 characters). `null` clears it. |
| `project` | string or null | no | The bound project: its id or slug. |
| `version_policy` | string or null | no | `pinned:<version label or revision id>`, `latest-published` (default) or `every-version`. |
| `profile` | string or null | no | `strict`, `balanced` (default) or `lenient`. |
| `mode` | string or null | no | `provider` (default) or `consumer`. |
| `ignore` | array of object or null | no | Ignore rules, as a check takes them (`code`, `pointer`, `operation`, `reason`, `expires`). |
| `owner_team` | string or null | no | The owner team: its id or slug. `null` clears it. |
| `consumer` | string or null | no | A consumer of the registry: its id. `null` clears it. |
| `labels` | array of string or null | no | Free-form labels (at most 50). |

### `ContractWriteOut` {#schema-contractwriteout}

The result of a write: the contract, its cases and the advice when cases were checked.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `contract` | [`ContractOut`](#schema-contractout) | yes | Contract. |
| `cases` | array of `ContractCaseOut` or null | no | Cases. |
| `advice` | `ContractAdvice` or null | no | Advice. |
| `revision_created` | boolean | no | Whether the write added a revision. |

### `HTTPValidationError` {#schema-httpvalidationerror}

Validation error response emitted when request data fails schema checks.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `detail` | array of `ValidationError` | no | Detail. |
