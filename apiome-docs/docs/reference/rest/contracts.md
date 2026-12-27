---
title: "Contracts"
description: "REST endpoints tagged contracts: 33 operations."
sidebar_position: 31
tags: [rest, reference]
generated: apiome-rest/scripts/generate_rest_reference_docs.py
---

<!-- GENERATED FILE — do not edit by hand.
     Regenerate with: cd apiome-rest && uv run python scripts/generate_rest_reference_docs.py -->

Generated from `apiome-rest/openapi.yaml` (API version **1.799.13**) — do not edit by hand. How to authenticate is on the [REST API reference](./index.mdx#authentication).

Tag: `contracts` · 33 operations

## `GET /v1/contracts/exchange-schema` {#get-exchange-schema-v1-contracts-exchange-schema-get}

**Get the exchange document JSON Schema**

The JSON Schema (2020-12) of `apiome.contract.exchange/v1`: a document of HTTP exchanges — a request, a response or both, with ordered headers and a decoded `json`, `text` or `base64` body — that a contract check reads. No credential is needed. The CLI embeds the same schema.

Operation id: `get_exchange_schema_v1_contracts_exchange_schema_get`

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | The schema document. | `application/schema+json` any |

## `GET /v1/contracts/file-schema` {#get-contract-file-schema-v1-contracts-file-schema-get}

**Get the contract file JSON Schema**

The JSON Schema (2020-12) of `apiome.contract/v1`, the contract file: name, project, version policy, profile, mode, owner, labels, ignore rules and cases (inline exchanges, `$file` references, workflow traces and payloads checked against a schema). Point an editor at it — in YAML, a first line `# yaml-language-server: $schema=<this URL>`. No credential is needed. The CLI embeds the same schema.

Operation id: `get_contract_file_schema_v1_contracts_file_schema_get`

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | The schema document. | `application/schema+json` any |

## `GET /v1/tenants/{tenant_slug}/contracts` {#list-saved-contracts-v1-tenants-tenant-slug-contracts-get}

**List contracts**

One page of the workspace's saved contracts, ordered by handle.

Filters: `q` (a substring of the handle, name or description), `project` and `owner` (an id or a slug), `label` (exact), `verdict` (the newest finished run's; `never-run` for a contract with none) and `state=deleted` (the deleted contracts, to restore one). Pages hold at most 100; follow `next_cursor`.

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

At most 500 cases (`413`). A handle another contract has, or a deleted one still holds, is `409`. Requires `contracts:create`; API keys need `contracts:write`.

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

Check recorded HTTP exchanges — requests, responses or both — event messages, GraphQL calls and gRPC calls against one version of a spec, and store nothing.

- **`spec`** — `project/{slug}/{version}` or `catalog/{item}/{version}`; `{version}` is a version label (drafts included), a revision id, `latest` (the newest revision) or `latest-published` (a project's newest published revision).
- **`spec_document`** — instead of `spec`, a spec file not imported yet (SCT-5.7): `{name, content}` for one OpenAPI 3.x or Swagger file, or `{name, archive, root?}` with a base64 zip or tar of a spec split across files. It is normalized in memory by the import's normalizer, checked as a version would be, and never stored; at most `contracts_check_spec_max_bytes` (5 MiB) — `413 contracts-check-spec-too-large`, `422 contracts-check-spec-document-invalid`.
- **Exchanges** — at most one of `exchanges` (an `apiome.contract.exchange/v1` document, one exchange or an array) and `input` (raw text: exchange JSON, a HAR capture, HTTP messages, a curl command, event messages, GraphQL calls or gRPC calls; `source` says which, detected otherwise). At most 5,000 exchanges, 2 MiB per body. One of them is required unless `payloads` is sent.
- **Payloads** (SCT-9.7) — `payloads` is a list of `apiome.contract.payload/v1` documents (`schema`, `body`, optional `name` and `expect`), alone or beside the exchanges. Each is checked against the schema it names (`payload.*` codes) as a schema case of a saved contract is: a schema the version does not have fails with `payload.target`. The report lists them after the exchanges with `kind: schema` and `target`. With `payloads` a version that declares nothing to call is read for its schemas, and its exchanges are `unchecked`. Exchanges and payloads together are at most 5,000.
- **Event messages** (SCT-8.1) — an exchange with `protocol: message` carries a `message` (`channel`, `messageId`, `key`, `correlationId`, `headers`, `payload`) instead of a request and response, and is checked against the version's AsyncAPI document: it is resolved to a channel (by id or address template) and one of its messages (by `messageId`, correlation id or payload), then its content type, headers, Kafka key, correlation id and payload — JSON Schema, Avro or Protobuf — are checked (`message.*` codes). `source: message` reads messages written plainly: one, an array or `{messages: [...]}` of `{channel, messageId, key, correlationId, headers, contentType, payload | payloadBase64}`. A message that lands on no single message of the version is `unchecked`.
- **GraphQL calls** (SCT-8.2) — an exchange with `protocol: graphql` is an HTTP exchange whose request carries a GraphQL document, and is checked against the version's GraphQL schema: the document (unknown fields and arguments, argument types; deprecated fields are warnings), `operationName`, the variables, and the response — its `data` against what the document selects, and the shape of its `errors` (`graphql.*` codes). `source: graphql` reads calls written plainly: one or an array of `{query, variables, operationName, response, status}`. A version without a GraphQL schema, or a request without a readable document, leaves the call `unchecked`.
- **gRPC calls** (SCT-8.3) — an exchange with `protocol: grpc` names its `operation` as `{service, method}`, and its `request` and `response` carry `headers` (the metadata), a `body` (the message as proto3 JSON, or its wire bytes as `base64`) and, on the response, a gRPC `status`. Both messages are checked against the version's protobuf descriptors (`grpc.*` codes). `source: grpc` reads calls written plainly: one or an array of `{service, method, request, reply, status}`. A streaming method is `unsupported`, and descriptors that cannot be built leave the call `unchecked`.
- **Options** — `profile` (`strict`, `balanced`, `lenient`), `mode` (`provider` or `consumer` reading of responses), `ignore` rules (`code`, `pointer`, `operation`, a required `reason`, an optional `expires`) and `base_path` (replaces the spec's servers).

The report has one entry per exchange (verdict `passed`, `failed` or `unchecked`, the resolved operation and the findings), a `summary` (counts by verdict, by operation and by code), `coverage` (every operation, message, root field and unary method of the version and how many exchanges reached it) and the expired ignore rules. `Accept: application/junit+xml`, `text/markdown` or `application/sarif+json` renders the same report in that format.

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
| `spec` | string or null | no | The version to check against: `project/{slug}/{version}` or `catalog/{item}/{version}`; `{version}` is a version label (drafts included), a revision id, `latest` or `latest-published` (projects only). Exactly one of `spec` and `spec_document`. |
| `spec_document` | `LocalDocument` or null | no | A spec file to check against instead of a version (SCT-5.7): an OpenAPI 3.x or Swagger document, normalized in memory by the import's normalizer and never stored. |
| `exchanges` | any or null | no | An `apiome.contract.exchange/v1` document, one exchange, or an array of exchanges (at most 5,000). Exactly one of `exchanges` and `input`, or neither with `payloads`. |
| `payloads` | array of object or null | no | Payloads with no request or response around them, each an `apiome.contract.payload/v1` document: `schema` (a component schema's name or a JSON Pointer), `body`, and optionally `name` and `expect`. Alone, or beside `exchanges` or `input`. They are judged as the schema cases of a saved contract are. |
| `input` | string or null | no | Raw text to read the exchanges from: exchange JSON, a HAR capture, HTTP messages, a curl command, event messages (`message`), GraphQL calls (`graphql`) or gRPC calls (`grpc`). |
| `source` | enum `"json"`, `"har"`, `"http"`, `"curl"`, `"message"`, `"graphql"`, … or null | no | How to read `input`; detected when left out. Only with `input`. |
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
| 413 | `contracts-check-too-large` (body over the limit), `contracts-check-limit-exceeded` (over 5,000 exchanges or a body over 2 MiB), `contracts-check-spec-too-large` (a `spec_document` over its limit) or `contracts-check-over-time-budget` (split the batch). | — |
| 422 | `contracts-check-spec-document-invalid` (a `spec_document` that is not OpenAPI or Swagger, or cannot be read), `contracts-check-request-invalid`, `contracts-check-input-unreadable` (with `reason`, `line`, `index`, `location`), `contracts-check-policy-invalid` or `contracts-check-spec-unreadable` (the version has no HTTP operations, no AsyncAPI channels and no GraphQL schema, and is not protobuf). | — |
| 429 | `contracts-check-rate-limited`: over the workspace's budget; see `Retry-After`. | — |

## `POST /v1/tenants/{tenant_slug}/contracts/check-trace` {#check-contract-trace-v1-tenants-tenant-slug-contracts-check-trace-post}

**Check a workflow trace**

Check a recorded run of an Arazzo workflow — its calls, in order — against the stored workflow and the OpenAPI version its steps call, and store nothing.

- **`workflow`** — the version that stores the workflow: `project/{slug}/{version}` or `catalog/{item}/{version}`. **`workflow_id`** names the workflow; a trace document names its own.
- **The trace** — exactly one of `trace` (an `apiome.contract.trace/v1` document) and `input` (raw text: trace JSON, or a HAR capture whose entries are the calls; `inputs` and `har_urls`, `har_methods`, `har_statuses` apply to a HAR). At most 5,000 calls.
- **`spec`** — the OpenAPI version to check the steps against; left out, the one version the workflow's steps resolved to.
- **Files not imported yet** (SCT-5.7) — `workflow_document` instead of `workflow` (an Arazzo file), and `spec_document` instead of `spec` (an OpenAPI or Swagger file), each `{name, content}` or `{name, archive, root?}` as for `…/contracts/check`. They are read in memory and never stored. A `workflow_document` needs `spec` or `spec_document`: its steps resolve to no stored version.
- **Options** — `profile`, `mode`, `ignore` and `base_path`, as for `…/contracts/check`.

Each call is mapped to a step (its `stepId`, or the operation it called among the steps that may come next) and checked: the operation (the same checks as `…/contracts/check`), the step's success criteria against the recorded response, the values passed between steps, and the declared outputs. The report has one entry per checked call, an `order` section (calls out of order, extra calls, steps no call reached) and a `summary`. `Accept: application/junit+xml`, `text/markdown` or `application/sarif+json` renders the same report with a step table.

Requires `versions:view`; API keys need `contracts:check`.

Operation id: `check_contract_trace_v1_tenants__tenant_slug__contracts_check_trace_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `accept` | header | string or null | no | Requested response content type (``Accept`` header). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for check a workflow trace.

- `application/json` — object

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `workflow` | string or null | no | The version that stores the Arazzo workflow: `project/{slug}/{version}` or `catalog/{item}/{version}`; `{version}` is a version label, a revision id, `latest` or `latest-published` (projects only). Exactly one of `workflow` and `workflow_document`. |
| `workflow_document` | `LocalDocument` or null | no | An Arazzo file not imported yet, instead of `workflow` (SCT-5.7): read in memory, never stored. Needs `spec` or `spec_document`. |
| `workflow_id` | string or null | no | The workflow's `workflowId`. Required with a HAR; a trace document names its own. |
| `trace` | object or null | no | An `apiome.contract.trace/v1` document. Exactly one of `trace` and `input`. |
| `input` | string or null | no | Raw text to read the trace from: trace JSON, or a HAR capture (its entries in order). |
| `inputs` | object or null | no | The workflow's inputs for a HAR; a trace document holds its own. |
| `har_urls` | array of string or null | no | HAR only: keep entries whose URL matches a pattern (`*` globs). |
| `har_methods` | array of string or null | no | HAR only: keep entries with these methods. |
| `har_statuses` | array of string or null | no | HAR only: keep entries with these statuses (`201`, `2xx`). |
| `spec` | string or null | no | The OpenAPI version the steps are checked against, as in `…/contracts/check`. Left out: the one version the workflow's steps resolved to. |
| `spec_document` | `LocalDocument` or null | no | An OpenAPI or Swagger file not imported yet, instead of `spec` (SCT-5.7): normalized in memory by the import's normalizer, never stored. |
| `profile` | enum `"strict"`, `"balanced"`, `"lenient"` | no | The strictness profile: what severity each rule code has. |
| `mode` | enum `"provider"`, `"consumer"` | no | How responses are read: `provider` (must satisfy the schema) or `consumer` (fields relied on). |
| `ignore` | array of object or null | no | Ignore rules: `code`, `pointer`, `operation`, a required `reason` and an optional `expires`. |
| `base_path` | string or null | no | A base path to remove from every request path instead of the spec's servers (`/v2`). |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | The trace report, in the format `Accept` asks for. | `application/json` object; `application/junit+xml` string; `text/markdown` string; `application/sarif+json` object |
| 400 | `contracts-check-reference-invalid`: a malformed `workflow` or `spec` reference. | — |
| 404 | `contracts-check-reference-not-found` (the version is not visible) or `contracts-trace-workflow-not-found` (it stores no such workflow). | — |
| 413 | `contracts-check-too-large`, `contracts-check-limit-exceeded` (over 5,000 calls) or `contracts-check-spec-too-large` (a sent document over its limit). | — |
| 422 | `contracts-check-spec-document-invalid` (a sent document that cannot be read), `contracts-check-request-invalid`, `contracts-check-input-unreadable` (with `reason` and `location`), `contracts-check-policy-invalid`, `contracts-check-spec-unreadable` or `contracts-trace-spec-required` (name the OpenAPI version with `spec`). | — |
| 429 | `contracts-check-rate-limited`: over the workspace's budget; see `Retry-After`. | — |

## `GET /v1/tenants/{tenant_slug}/contracts/runs` {#list-workspace-contract-runs-v1-tenants-tenant-slug-contracts-runs-get}

**List every run of the workspace**

Every run of the workspace's live contracts, newest first: the Contracts **Runs** page. Filter by `contract` (a handle), `project` (an id or slug), `version` (a label or version id), `verdict` (`passed`, `failed`, `unchecked`, or `running` / `error` for the state), `trigger` and `since` (runs started at or after this time). Each run carries its contract's handle and name and its project. Pages hold at most 100; follow `next_cursor`. Requires `contracts:view`; API keys need `contracts:read`.

Operation id: `list_workspace_contract_runs_v1_tenants__tenant_slug__contracts_runs_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `contract` | query | string or null | no | Only runs of this contract (handle). |
| `project` | query | string or null | no | Only runs of contracts bound to this project (id or slug). |
| `version` | query | string or null | no | Only runs against this version. |
| `verdict` | query | enum `"passed"`, `"failed"`, `"unchecked"`, `"running"`, `"error"` or null | no | Only runs with this verdict or state. |
| `trigger` | query | enum `"manual"`, `"cli"`, `"publish"`, `"schedule"`, `"draft-change"` or null | no | Only runs started this way. |
| `since` | query | string (date-time) or null | no | Only runs started at or after this time. |
| `limit` | query | integer | no | Page size (at most 100). |
| `cursor` | query | string or null | no | `next_cursor` of the previous page. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list every run of the workspace. | `application/json` [`ContractWorkspaceRunPage`](#schema-contractworkspacerunpage) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/contracts/runs/by-version` {#read-project-contract-verdicts-v1-tenants-tenant-slug-contracts-runs-by-version-get}

**Read a project's contract count and latest verdicts**

How many live contracts are bound to a project or Library item (`project`, an id or slug) and how they stand: over each contract's newest finished run, and for every version contracts were run against. Each verdict is the worst: `failed`, then `unchecked`, then `never-run`, else `passed`. A version no contract was run against is not listed. An id outside this workspace counts no contracts. Requires `contracts:view`; API keys need `contracts:read`.

Operation id: `read_project_contract_verdicts_v1_tenants__tenant_slug__contracts_runs_by_version_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project` | query | string | yes | The project or Library item (id or slug). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for read a project's contract count and latest verdicts. | `application/json` [`ContractProjectVerdictsOut`](#schema-contractprojectverdictsout) |
| 404 | `contracts-project-not-found`: no project or Library item with this slug. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/contracts/settings` {#read-contract-settings-v1-tenants-tenant-slug-contracts-settings-get}

**Read the Contracts settings**

The workspace's Contracts settings: the strictness profile and reading mode a new contract and the Check page start with, the run retention (`run_keep_count` runs per contract and `run_keep_days` days; the newest finished run per version is always kept), the workspace-wide `ignore` rules every contract run and check applies after its own, `agent_run_start` (whether an MCP agent may start a run) and `gate_policy` (`off`, `warn` or `block`: what the Publish dialog does with failing bound contracts). `configured: false` shows the defaults of a workspace that never saved settings. `can_edit` says whether the caller may change them (`contracts:delete`).

Requires `contracts:view`; API keys need `contracts:read`.

Operation id: `read_contract_settings_v1_tenants__tenant_slug__contracts_settings_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for read the contracts settings. | `application/json` [`WorkspaceContractSettings`](#schema-workspacecontractsettings) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PUT /v1/tenants/{tenant_slug}/contracts/settings` {#save-contract-settings-v1-tenants-tenant-slug-contracts-settings-put}

**Save the Contracts settings**

Replace every setting. Each ignore rule needs a `reason` and at least one of `code`, `pointer` or `operation`; an `expires` date is optional and an expired rule stops ignoring. A rule the check engine refuses is `422 contracts-settings-invalid` naming the rule. Retention takes effect at the next sweep; the defaults apply to contracts and checks created from now on. The change is audited as `contracts.settings.update` with the names of the settings that changed.

Requires `contracts:delete` (the Contracts admin permission); API keys need full access.

Operation id: `save_contract_settings_v1_tenants__tenant_slug__contracts_settings_put`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for save the contracts settings.

- `application/json` — [`ContractSettingsBody`](#schema-contractsettingsbody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for save the contracts settings. | `application/json` [`WorkspaceContractSettings`](#schema-workspacecontractsettings) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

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

Soft-delete a contract: it leaves the list and its handle stays reserved, and its cases and revisions are kept. `GET …/contracts?state=deleted` lists it and `POST …/{id}/restore` brings it back. Requires `contracts:delete`; API keys must be full access.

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

## `GET /v1/tenants/{tenant_slug}/contracts/{contract_slug}/badge` {#read-contract-badge-v1-tenants-tenant-slug-contracts-contract-slug-badge-get}

**A contract's README badge**

The badge's addresses and what it says now. A contract bound to a public project has a public badge. Otherwise the URLs carry a token that opens this badge and nothing else. Requires `contracts:view`; API keys need `contracts:read`.

Operation id: `read_contract_badge_v1_tenants__tenant_slug__contracts__contract_slug__badge_get`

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
| 200 | Successful response for a contract's readme badge. | `application/json` [`ContractBadgeOut`](#schema-contractbadgeout) |
| 404 | No such contract, or its project was deleted. | — |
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

Add one or many cases, at the end or at `position`: as `cases` (exchanges with optional `tags` and `enabled`, trace cases, or schema cases `{kind: "schema", payload}` — a payload checked against a schema of the version) or as raw `input` (exchange JSON, a HAR capture, HTTP messages or a curl command). The cases are redacted, saved as a new revision and resolved against the bound version (`advice`). Send the `ETag` of your read as `If-Match` to be refused (`412`) when someone else changed the cases first. At most 500 cases in a contract (`413`). Requires `contracts:edit`; API keys need `contracts:write`.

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

## `POST /v1/tenants/{tenant_slug}/contracts/{contract_slug}/cases/from` {#build-cases-from-source-v1-tenants-tenant-slug-contracts-contract-slug-cases-from-post}

**Build candidate cases from a source**

Build candidate cases for a contract from what you already have, and get them back **for review**: each candidate redacted, resolved to an operation and checked against the contract's bound version. **Nothing is saved** — send the candidates you keep (each one's `case`) to `POST …/cases`.

`source` says where the cases come from; its material is the request body:

- **`examples`** — the bound version's own examples: one case per operation × response example, its request built from the parameter and request-body examples. What a valid request needs and the spec gives no example for is built from the schema and listed in `origin.synthesized`. No body.
- **`har`** — the body is a HAR capture, as the file is (up to 64 MiB; walked one entry at a time). `url`, `method` and `status` filter its entries.
- **`capture`** — a mock capture session of a consumer, named by `session`: its real calls and the mock's answers. With field-usage reports the cases are read as the consumer reads them (`reading.mode` is `consumer`) and each response is trimmed to the fields it read. Also needs `pacts:view`, as reading the session does. No body.
- **`tryit`** — the body is the request and response of a Try-it or mock try-out call, as exchange JSON (`apiome.contract.exchange/v1`: one exchange, an array or a document).
- **`workflow-run`** — the evidence of an `apiome arazzo run`, named by `run`: one **trace case** whose calls are the run's steps, `stepId` known. The evidence keeps each step's method, path and status only, so the trace is `recorded: status` and what reads headers, the query or bodies is left unchecked. Also needs `verification_evidence:view`. No body.
- **`suite`** — a Test bench suite, named by `suite`: one **schema case** per payload, with its name and expectation (`valid` for the class `valid`, else `invalid`). `schema` names the schema when the suite names none the version has. The suite is not changed. A suite on a registry type, a Library item or another project gives no candidate and is counted in `summary.skipped`, as are XML payloads. Also needs `types:view`. No body.

`capture` with `workflow` (a `workflowId`) proposes one **trace case** too: the session's calls, in the order the mock received them, mapped onto that workflow's steps. A trace candidate is checked with the trace engine against the stored workflow (the run's version, else the bound version).

`har` and `capture` keep one call per operation and status; the rest are counted as `duplicate`. A call that lands on no operation of the bound version is not a candidate. At most 500 candidates come back; `summary.skipped` counts everything that was read and not kept, by reason.

Requires `contracts:edit`; API keys need `contracts:write`. Counted against the workspace's contract check budget; not audited, because it stores nothing.

Operation id: `build_cases_from_source_v1_tenants__tenant_slug__contracts__contract_slug__cases_from_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `contract_slug` | path | string | yes | The contract's handle. |
| `source` | query | enum `"examples"`, `"har"`, `"capture"`, `"tryit"`, `"workflow-run"`, `"suite"` | yes | Where the candidate cases come from. |
| `url` | query | array of string or null | no | `har`: keep entries whose URL matches (a glob with `*` or `?`, else a substring). Repeatable. |
| `method` | query | array of string or null | no | `har`: keep entries with this method. Repeatable. |
| `status` | query | array of string or null | no | `har`: keep entries with this status (`201`) or class (`2xx`). Repeatable. |
| `session` | query | string or null | no | `capture`: the capture session's id. |
| `run` | query | string or null | no | `workflow-run`: the verification run (evidence) id. |
| `workflow` | query | string or null | no | `capture`: a `workflowId` — the session's calls become one trace case of that workflow. |
| `suite` | query | string or null | no | `suite`: the Test bench suite's id. |
| `schema` | query | string or null | no | `suite`: the schema the payloads are checked against, a component schema's name or a JSON Pointer. It wins over the suite's own. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (optional)

`source=har`: the HAR capture. `source=tryit`: exchange JSON. Otherwise empty.

- `application/json` — object

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for build candidate cases from a source. | `application/json` [`CasesFromOut`](#schema-casesfromout) |
| 404 | No such contract, `contracts-cases-from-session-not-found`, `contracts-cases-from-run-not-found`, `contracts-cases-from-suite-not-found`, or `contracts-trace-workflow-not-found`. | — |
| 409 | `contracts-cases-from-version-unavailable`: the bound version cannot be read. | — |
| 413 | `contracts-check-too-large` (the body is over the limit) or `contracts-check-over-time-budget` (narrow the capture with the filters). | — |
| 422 | `contracts-cases-from-invalid` (a missing `session`, `run`, `suite` or body, a session or run of another project, a `schema` the version does not have, a run that is not a workflow run, a bad status filter) or `contracts-cases-from-input-unreadable` (with `reason`, `line`, `index`). | — |
| 429 | `contracts-check-rate-limited`: over the workspace's budget; see `Retry-After`. | — |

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

Change one case: `name`, `expect`, `operation` (`null` removes the hint), `request`, `response`, `tags` or `enabled` (`false` disables it: a run skips it). A trace case changes `name`, `trace` (the whole document), `tags` or `enabled`. A schema case changes `name`, `expect`, `payload` (the whole document), `tags` or `enabled`. An edited exchange, trace or payload is redacted again. Saved as a new revision; honors `If-Match`. Requires `contracts:edit`; API keys need `contracts:write`.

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

## `GET /v1/tenants/{tenant_slug}/contracts/{contract_slug}/file` {#export-contract-file-v1-tenants-tenant-slug-contracts-contract-slug-file-get}

**Export a contract file**

The contract as an `apiome.contract/v1` file, ready to commit next to the consumer's code: `format=yaml` (default) or `json` with every case inline, or `zip` — the contract file plus one file per case: an exchange named by `$file`, or a schema case's JSON payload named by `file`. The output is canonical (keys in a fixed order, defaults left out), so the same contract always exports the same bytes and a diff shows only what changed. Stored bodies are the redacted ones. `ETag` is the latest revision's content hash.

Requires `contracts:view`; API keys need `contracts:read`.

Operation id: `export_contract_file_v1_tenants__tenant_slug__contracts__contract_slug__file_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `contract_slug` | path | string | yes | The contract's handle. |
| `format` | query | enum `"yaml"`, `"json"`, `"zip"` | no | `yaml` (default), `json`, or `zip` (one file per case). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | The contract file (or zip). | `application/yaml` any; `application/json` any; `application/zip` any |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PUT /v1/tenants/{tenant_slug}/contracts/{contract_slug}/file` {#import-contract-file-v1-tenants-tenant-slug-contracts-contract-slug-file-put}

**Import a contract file**

Make the contract what an `apiome.contract/v1` file says. Send the file as YAML or JSON, or a zip of the contract file and the files its cases name — `.json`, `.har` and `.http` by `$file`, a schema case's `.json` payload by `file` (paths relative to the contract file, never outside the zip). The file states the whole contract: its settings replace the stored ones (a key it leaves out is cleared or set to its default) and its cases become a new revision — none when they equal the latest revision's, so importing an export changes nothing. A case keeps its id when its name matches a stored case. Every exchange and payload is redacted before it is stored and resolved against the bound version (`advice`).

`commit` names the commit the file comes from in the revision's message. Send the `ETag` of a read as `If-Match` to be refused (`412`) when the cases changed since. A file that cannot be read (an unknown key, a `$file` that leaves the suite) is `422` with the JSON `pointer` of the problem; over 32 MiB or 500 cases is `413`.

`dry_run=true` saves nothing and answers what the import would do (`ContractFilePlanOut`): the settings and cases it would change, whether it would add a revision, and — when no live contract has the handle — `outcome: create` with the `POST /contracts` body that creates it. The file is read and checked exactly as for the import, so a file the import would refuse is refused the same way.

Requires `contracts:edit`; API keys need `contracts:write`.

Operation id: `import_contract_file_v1_tenants__tenant_slug__contracts__contract_slug__file_put`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `contract_slug` | path | string | yes | The contract's handle. |
| `commit` | query | string or null | no | The commit the file comes from (its SHA); named in the message. |
| `message` | query | string or null | no | The revision's message. |
| `dry_run` | query | boolean | no | Save nothing; answer what the import would do. |
| `If-Match` | header | string or null | no | The `ETag` of a read (the latest revision's content hash). A different latest revision is `412`. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

A contract file (YAML or JSON), or a zip of one and the files it names.

- `application/yaml` — string
- `application/json` — object
- `application/zip` — string (binary)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for import a contract file. | `application/json` [`ContractWriteOut`](#schema-contractwriteout) or [`ContractFilePlanOut`](#schema-contractfileplanout) |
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

## `GET /v1/tenants/{tenant_slug}/contracts/{contract_slug}/runs` {#list-contract-runs-v1-tenants-tenant-slug-contracts-contract-slug-runs-get}

**List a contract's runs**

The contract's runs, newest first. Filter by `verdict` (`passed`, `failed`, `unchecked`, or `running` / `error` for the state), `trigger` and `version` (a label or version id). Pages hold at most 100; follow `next_before`. Requires `contracts:view`; API keys need `contracts:read`.

Operation id: `list_contract_runs_v1_tenants__tenant_slug__contracts__contract_slug__runs_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `contract_slug` | path | string | yes | The contract's handle. |
| `limit` | query | integer | no | Page size (at most 100). |
| `before` | query | integer or null | no | `next_before` of the previous page. |
| `verdict` | query | enum `"passed"`, `"failed"`, `"unchecked"`, `"running"`, `"error"` or null | no | Only runs with this verdict or state. |
| `trigger` | query | enum `"manual"`, `"cli"`, `"publish"`, `"schedule"`, `"draft-change"` or null | no | Only runs started this way. |
| `version` | query | string or null | no | Only runs against this version. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list a contract's runs. | `application/json` [`ContractRunPage`](#schema-contractrunpage) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/contracts/{contract_slug}/runs` {#start-contract-run-v1-tenants-tenant-slug-contracts-contract-slug-runs-post}

**Run a contract**

Check every enabled case of the contract's current revision against the version its policy names — or `version` — and store the run: the revision, the version and the spec's content stamp, the verdict, the counts and each case's findings. `profile` overrides the contract's for this run; `cases` checks only the cases named (ids or names); disabled cases are counted, not checked.

**Live** — with `live: {target}` each HTTP and GraphQL case's stored request is sent to that verification target through its guarded client (SSRF policy, timeouts, the target's own credential) and the answer is checked against the version *and* compared with the stored response: the same status and every field the stored response has, with the same JSON type (`live.status.changed`, `live.field.missing`, `live.field.type`). Each case's entry has a `live` block with both responses. A request that changes data is refused unless `live.allow_mutating` is set and the target's policy allows it; gRPC calls, event messages and workflow traces are not sent. A case that is refused, not sent or not answered is `unchecked`. When the target does not answer the first request the run ends in state `error` with `live.outcome: could-not-connect`. A live run never counts as the contract's verdict for a version. It also requires `verification_evidence:create`.

A stored run of up to `contracts_run_inline_max_cases` enabled cases (100 by default) answers **201** finished. A larger one, and every live run, is checked by a worker (job kind `contract.run`): the request waits briefly for it (`Prefer: wait=N`, else `APIOME_JOB_SUBMIT_WAIT_SECONDS`) and answers **201** if it ended, else **202** in state `running` with the run's `job_id` and a `Link` to the job. Read the run again for `cases_done` until it ends, or cancel it with `POST /v1/jobs/{job_id}/cancel` (the run then ends in `error`). Runs never change once finished. Requires `contracts:create`; API keys need `contracts:write`.

Operation id: `start_contract_run_v1_tenants__tenant_slug__contracts__contract_slug__runs_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `contract_slug` | path | string | yes | The contract's handle. |
| `Prefer` | header | string or null | no | RFC 7240 preferences. `wait=N` waits up to N seconds (at most `APIOME_JOB_SUBMIT_MAX_WAIT_SECONDS`, 10 by default) for the job to finish; `respond-async` alone answers 202 at once. Without it the server waits `APIOME_JOB_SUBMIT_WAIT_SECONDS` (2 by default). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (optional)

Request body for run a contract.

- `application/json` — [`ContractRunBody`](#schema-contractrunbody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 201 | Successful response for run a contract. | `application/json` [`ContractRunOut`](#schema-contractrunout) |
| 202 | The run was handed to a worker (state `running`, with its `job_id`). | `application/json` [`ContractRunOut`](#schema-contractrunout) |
| 400 | The live target cannot be used: it is turned off, or its URL fails its network policy. | — |
| 404 | No such contract, the version does not exist, or `target-not-found` for `live.target`. | — |
| 409 | `contracts-run-project-deleted`: the contract's project is deleted. | — |
| 422 | `contracts-run-invalid`, or the version declares no operations. For a live run: `contracts-run-live-protocol` (the target speaks gRPC or Connect), `contracts-run-live-mutating-production` (`allow_mutating` against a production target) or `contracts-run-live-auth` (the target's credential cannot be opened). | — |

## `GET /v1/tenants/{tenant_slug}/contracts/{contract_slug}/runs/{run_number}` {#read-contract-run-v1-tenants-tenant-slug-contracts-contract-slug-runs-run-number-get}

**Read a run (or export it)**

One run and its report, rebuilt from what was stored (never re-checked). `Accept: application/junit+xml`, `text/markdown` or `application/sarif+json` downloads the report in that format once the run has finished (`409 contracts-run-not-finished` before). A run removed by the workspace's retention rule answers `404` saying so. Requires `contracts:view`; API keys need `contracts:read`.

Operation id: `read_contract_run_v1_tenants__tenant_slug__contracts__contract_slug__runs__run_number__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `contract_slug` | path | string | yes | The contract's handle. |
| `run_number` | path | integer | yes | The run number (#1 is the contract's first run). |
| `accept` | header | string or null | no | Requested response content type (``Accept`` header). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | The run, or its report in the format `Accept` asks for. | `application/json` [`ContractRunDetail`](#schema-contractrundetail); `application/junit+xml` string; `text/markdown` string; `application/sarif+json` object |
| 404 | `contracts-run-not-found`, or `contracts-run-pruned` (removed by retention). | — |
| 409 | `contracts-run-not-finished`: an export of a run still checking. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/contracts/{contract_slug}/runs/{run_number}/cases/{n}` {#read-contract-run-case-v1-tenants-tenant-slug-contracts-contract-slug-runs-run-number-cases-n-get}

**Read one case of a run**

One checked case of a run, by its position among the run's checked cases (0 is the first): its verdict, the operation it resolved to and its findings. Requires `contracts:view`; API keys need `contracts:read`.

Operation id: `read_contract_run_case_v1_tenants__tenant_slug__contracts__contract_slug__runs__run_number__cases__n__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `contract_slug` | path | string | yes | The contract's handle. |
| `run_number` | path | integer | yes | The run number (#1 is the contract's first run). |
| `n` | path | integer | yes | The case's position in the run (0-based). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for read one case of a run. | `application/json` [`ContractRunCaseOut`](#schema-contractruncaseout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/contracts/{contract_slug}/schedule` {#read-contract-schedule-v1-tenants-tenant-slug-contracts-contract-slug-schedule-get}

**Read Contract Schedule**

The contract's run schedule: how often it runs against the project's latest published version, and how the last scheduled run went. **404** `contracts-schedule-not-found` when it has none. Requires `contracts:view`; API keys need `contracts:read`.

Operation id: `read_contract_schedule_v1_tenants__tenant_slug__contracts__contract_slug__schedule_get`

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
| 200 | Successful response for read contract schedule. | `application/json` [`ContractScheduleOut`](#schema-contractscheduleout) |
| 404 | No such contract, or it has no schedule. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PUT /v1/tenants/{tenant_slug}/contracts/{contract_slug}/schedule` {#put-contract-schedule-v1-tenants-tenant-slug-contracts-contract-slug-schedule-put}

**Put Contract Schedule**

Set the contract's run schedule (creating or replacing it). Every `cadence` the contract runs against the project's latest published version; a contract revision already run against that spec stamp is not run again. Only `latest-published` and `every-version` contracts take a schedule (**422** `contracts-schedule-invalid` otherwise, or for a cadence outside 5 minutes to 30 days). Requires `contracts:edit`; API keys need `contracts:write`.

Operation id: `put_contract_schedule_v1_tenants__tenant_slug__contracts__contract_slug__schedule_put`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `contract_slug` | path | string | yes | The contract's handle. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for put contract schedule.

- `application/json` — [`ContractScheduleBody`](#schema-contractschedulebody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for put contract schedule. | `application/json` [`ContractScheduleOut`](#schema-contractscheduleout) |
| 404 | No such contract. | — |
| 422 | `contracts-schedule-invalid`: a pinned contract, or a cadence out of bounds. | — |

## `DELETE /v1/tenants/{tenant_slug}/contracts/{contract_slug}/schedule` {#delete-contract-schedule-v1-tenants-tenant-slug-contracts-contract-slug-schedule-delete}

**Delete Contract Schedule**

Remove the contract's run schedule. Runs on publish and on draft changes go on. **404** `contracts-schedule-not-found` when it has none. Requires `contracts:edit`; API keys need `contracts:write`.

Operation id: `delete_contract_schedule_v1_tenants__tenant_slug__contracts__contract_slug__schedule_delete`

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
| 204 | Successful response for delete contract schedule. | — |
| 404 | No such contract, or it has no schedule. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/contracts/{contract_slug}/status` {#read-contract-status-v1-tenants-tenant-slug-contracts-contract-slug-status-get}

**Read a contract's latest verdicts**

The contract's newest finished run per version its policy covers, for badges and gates: `pinned:<v>` covers that version, `latest-published` the project's newest published version, `every-version` every version the contract was run against. `verdict` is the worst target's: `failed`, then `unchecked`, then `never-run` (a target with no run), else `passed`. Requires `contracts:view`; API keys need `contracts:read`.

Operation id: `read_contract_status_v1_tenants__tenant_slug__contracts__contract_slug__status_get`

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
| 200 | Successful response for read a contract's latest verdicts. | `application/json` [`ContractStatusOut`](#schema-contractstatusout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## Schemas used {#schemas-used}

### `CasesFromOut` {#schema-casesfromout}

The review of ``POST …/cases/from``.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `format` | string | yes | `apiome.contract.cases-from/v1`. |
| `source` | enum `"examples"`, `"har"`, `"capture"`, `"tryit"`, `"workflow-run"`, `"suite"` | yes | Provenance source for the record (for example human or imported). |
| `reference` | string or null | no | The `project/{slug}/{version}` checked against. |
| `version` | object or null | no | `{revision_id, version_label}`. |
| `revision_hash` | string or null | no | The contract's `ETag`; send it as `If-Match` when you save the candidates. |
| `reading` | `CasesFromReading` | yes | Reading. |
| `summary` | `CasesFromSummary` | yes | Short summary suitable for navigation and reference docs. |
| `candidates` | array of `CasesFromCandidate` | yes | Candidates. |
| `notes` | array of string | no | Notes. |

### `ContractBadgeOut` {#schema-contractbadgeout}

Where a contract's badge is and what it says.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `public` | boolean | yes | Whether anyone can read the badge; otherwise its URLs carry a token. |
| `status` | enum `"passed"`, `"failed"`, `"unchecked"`, `"unknown"` | yes | The verdict against the latest published version; `unknown` without a whole run against it. |
| `svg_url` | string | yes | The SVG image. |
| `shields_url` | string | yes | The shields.io endpoint document. |
| `markdown` | string | yes | The image as a README embeds it. |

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
| `event` | object or null | no | A message case's whole `message` object — channel, messageId, key, correlationId, headers, payload (message cases only; named `event` because `message` is the revision's message). |
| `trace` | object or null | no | A trace case's whole `apiome.contract.trace/v1` document (trace cases only). |
| `payload` | object or null | no | A schema case's whole `apiome.contract.payload/v1` document (schema cases only). A `name` or `expect` it leaves out is kept. |
| `tags` | array of string or null | no | Associated tag labels. |
| `enabled` | boolean or null | no | `false` disables the case: a run skips it. |
| `message` | string or null | no | The revision's message. |

### `ContractCasesAddBody` {#schema-contractcasesaddbody}

The body of ``POST …/contracts/{slug}/cases``: one or many cases.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `cases` | array of object or null | no | Cases: `apiome.contract.exchange/v1` exchanges with optional `tags` and `enabled`, trace cases `{kind: "trace", trace, name, tags, enabled}` holding an `apiome.contract.trace/v1` document, or schema cases `{kind: "schema", payload, tags, enabled}` holding an `apiome.contract.payload/v1` document (its `schema`, `body`, `name` and `expect`). |
| `input` | string or null | no | Raw text to read cases from: exchange JSON, a HAR capture, HTTP messages, a curl command, event messages (`message`), GraphQL calls (`graphql`) or gRPC calls (`grpc`). |
| `source` | enum `"json"`, `"har"`, `"http"`, `"curl"`, `"message"`, `"graphql"`, … or null | no | How to read `input`; detected when left out. |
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
| `cases` | array of object or null | no | Cases: `apiome.contract.exchange/v1` exchanges with optional `tags` and `enabled`, trace cases `{kind: "trace", trace, name, tags, enabled}` holding an `apiome.contract.trace/v1` document, or schema cases `{kind: "schema", payload, tags, enabled}` holding an `apiome.contract.payload/v1` document (its `schema`, `body`, `name` and `expect`). |
| `input` | string or null | no | Raw text to read cases from: exchange JSON, a HAR capture, HTTP messages, a curl command, event messages (`message`), GraphQL calls (`graphql`) or gRPC calls (`grpc`). |
| `source` | enum `"json"`, `"har"`, `"http"`, `"curl"`, `"message"`, `"graphql"`, … or null | no | How to read `input`; detected when left out. |
| `message` | string or null | no | The revision's message. |
| `slug` | string | yes | The handle: lowercase letters, digits and inner hyphens (1–128). |
| `name` | string | yes | Display name (1–255 characters). |
| `project` | string | yes | The bound project: its id or slug. |
| `description` | string or null | no | Free text (at most 5,000 characters). |
| `version_policy` | string | no | `pinned:<version label or revision id>`, `latest-published` (default) or `every-version`. |
| `profile` | string or null | no | `strict`, `balanced` (default) or `lenient`. Left out: the workspace's default (SCT-6.8). |
| `mode` | string or null | no | `provider` (default) or `consumer`. Left out: the workspace's default (SCT-6.8). |
| `ignore` | array of object | no | Ignore rules, as a check takes them (`code`, `pointer`, `operation`, `reason`, `expires`). |
| `owner_team` | string or null | no | The owner team: its id or slug. |
| `consumer` | string or null | no | A consumer of the registry: its id. |
| `labels` | array of string | no | Free-form labels (at most 50). |

### `ContractFilePlanOut` {#schema-contractfileplanout}

What importing a file would do (`dry_run=true`): nothing is saved.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `dry_run` | `true` | no | Dry Run. |
| `outcome` | enum `"create"`, `"change"`, `"no-change"` | yes | `create` when no live contract has the handle; `no-change` when importing changes nothing. |
| `contract` | [`ContractOut`](#schema-contractout) or null | no | The live contract, when there is one. |
| `settings` | array of `ContractFileSettingChange` | no | Settings. |
| `cases` | array of `ContractFileCaseChange` | no | Added and changed cases in file order, then removed ones. |
| `reordered` | boolean | no | The cases both have are in a different order. |
| `case_count` | integer | yes | The file's case count. |
| `revision_created` | boolean | yes | Whether importing would add a revision. |
| `create` | object or null | no | For `create`: the `POST /contracts` body that creates the contract (no cases); import the file into it afterwards. Creating needs `contracts:create`. |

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
| `latest_verdict` | enum `"passed"`, `"failed"`, `"unchecked"`, `"never-run"` | no | The newest finished run's verdict; `never-run` when it has none. |
| `latest_run` | `ContractLatestRun` or null | no | The newest finished run, or `null`. |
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

### `ContractProjectVerdictsOut` {#schema-contractprojectverdictsout}

A project's contract count and latest verdicts.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `project_id` | string | yes | Project identifier the resource belongs to. |
| `contracts` | integer | yes | Live contracts bound to the project. |
| `verdict` | enum `"passed"`, `"failed"`, `"unchecked"`, `"never-run"` | yes | The worst of each contract's newest finished run: `failed`, then `unchecked`, then `never-run`, else `passed` (`never-run` without contracts). |
| `versions` | array of `ContractVersionVerdictOut` | yes | The versions contracts were run against, the most recently run first (at most 500). |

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

### `ContractRunBody` {#schema-contractrunbody}

The body of ``POST …/runs`` (every field optional).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `version` | string or null | no | Check against this version instead of the one the policy names: a version label (drafts included), a revision id, `latest` or `latest-published`. |
| `profile` | enum `"strict"`, `"balanced"`, `"lenient"` or null | no | Override the contract's profile for this run. |
| `cases` | array of string or null | no | Check only these cases (ids or names); every enabled case when left out. |
| `trigger` | enum `"manual"`, `"cli"` | no | What started the run: `manual` (a person) or `cli` (a pipeline). |
| `message` | string or null | no | A note kept with the run. |
| `live` | `ContractRunLive` or null | no | Run live: send each case's stored request to this verification target and check the answer — against the version, and against the response the case stores. Left out, the run checks the stored cases. |

### `ContractRunCaseOut` {#schema-contractruncaseout}

One checked case of a run.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `position` | integer | yes | Position. |
| `case_id` | string or null | no | Case ID. |
| `name` | string | yes | Human-readable name. |
| `verdict` | enum `"passed"`, `"failed"`, `"unchecked"` | yes | Verdict. |
| `operation` | object or null | no | HTTP method name (GET, POST, PUT, PATCH, DELETE, …). |
| `entry` | object | yes | The check report entry: resolution, findings, reason. |

### `ContractRunDetail` {#schema-contractrundetail}

A run and, once finished, its report.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `run` | [`ContractRunOut`](#schema-contractrunout) | yes | Run. |
| `report` | object or null | no | The check report rebuilt from the stored run (`null` while running). |

### `ContractRunOut` {#schema-contractrunout}

One run of a contract.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `number` | integer | yes | The run number, per contract. |
| `state` | enum `"running"`, `"complete"`, `"error"` | yes | State. |
| `verdict` | enum `"passed"`, `"failed"`, `"unchecked"` or null | no | `null` until complete. |
| `revision_number` | integer | yes | The contract revision whose cases were checked. |
| `version_id` | string or null | no | The version checked (`null` once it is deleted). |
| `version_label` | string or null | no | Version Label. |
| `spec_ref` | string | yes | `project/{slug}/{version}` as the run resolved it. |
| `spec_sha256` | string | yes | The spec content stamp: SHA-256 of the document checked against. |
| `trigger` | enum `"manual"`, `"cli"`, `"publish"`, `"schedule"`, `"draft-change"` | yes | Trigger. |
| `actor_label` | string or null | no | Actor Label. |
| `message` | string or null | no | Message. |
| `profile` | string | yes | Profile. |
| `mode` | string | yes | Mode. |
| `counts` | map of integer | no | Cases by verdict, and `disabled`. |
| `case_count` | integer | yes | Cases the run checks. |
| `cases_done` | integer | yes | Cases checked so far (progress while `running`). |
| `error` | string or null | no | Error. |
| `started_at` | string (date-time) or null | no | Started At timestamp (ISO 8601). |
| `finished_at` | string (date-time) or null | no | Finished At timestamp (ISO 8601). |
| `duration_ms` | integer or null | no | Duration Ms. |
| `gate_referenced_at` | string (date-time) or null | no | Gate Referenced At timestamp (ISO 8601). |
| `policy_target` | string or null | no | The policy target the run answers for: `latest-published`, `pinned:<version>`, or `version:<id>` (an `every-version` contract, a draft, or a `version` override). A verdict that differs from the previous run's for the same target raises `contract.verdict.changed`. |
| `live` | `ContractRunLiveOut` or null | no | Set for a live run: where its requests were sent. A live run is in the history and never the contract's verdict for a version (status, badge, gates, `contract.verdict.changed`); its `policy_target` is `null`. |
| `job_id` | string or null | no | Only when a worker checked (or is checking) this run: its `contract.run` job. Read the run for its progress; `POST /v1/jobs/{job_id}/cancel` stops it (it then ends in `error`). |

### `ContractRunPage` {#schema-contractrunpage}

One page of runs, newest first.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `items` | array of [`ContractRunOut`](#schema-contractrunout) | yes | Items. |
| `next_before` | integer or null | no | Pass as `before` for the next page; `null` at the end. |

### `ContractScheduleBody` {#schema-contractschedulebody}

A contract's run schedule.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `cadence` | integer or string | yes | How often: a preset (`5m`, `15m`, `30m`, `hourly`, `6h`, `12h`, `daily`, `weekly`) or a number of seconds from 300 (5 minutes) to 2592000 (30 days). |
| `enabled` | boolean | no | Whether it runs; a paused schedule keeps its history. |

### `ContractScheduleOut` {#schema-contractscheduleout}

A contract's run schedule and how its last tick went.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `cadence_seconds` | integer | yes | Seconds between runs. |
| `enabled` | boolean | yes | Whether the resource is active. |
| `last_run_at` | string (date-time) or null | no | When it last asked for a run. |
| `last_status` | enum `"passed"`, `"failed"`, `"errored"` or null | no | The verdict of the last scheduled run that ran (`errored`: it could not run). |
| `last_success_at` | string (date-time) or null | no | Last Success At timestamp (ISO 8601). |
| `consecutive_failures` | integer | no | Consecutive Failures. |
| `run_count` | integer | no | Ticks so far (a tick whose pair already ran adds no run). |
| `created_at` | string (date-time) or null | no | Creation timestamp (ISO 8601). |
| `updated_at` | string (date-time) or null | no | Last update timestamp (ISO 8601). |

### `ContractSettingsBody` {#schema-contractsettingsbody}

The body of ``PUT …/contracts/settings``: every setting (the call replaces them all).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `default_profile` | enum `"strict"`, `"balanced"`, `"lenient"` | yes | Strictness a new contract and the Check page start with. |
| `default_mode` | enum `"provider"`, `"consumer"` | yes | How responses are read (`provider` or `consumer`) by default. |
| `run_keep_count` | integer | yes | Keep each contract's newest N runs. |
| `run_keep_days` | integer | yes | Also keep every run younger than D days. |
| `ignore` | array of object | yes | Workspace-wide ignore rules, as a check takes them: `code`, `pointer`, `operation` (at least one), a required `reason` and an optional `expires` (YYYY-MM-DD). |
| `agent_run_start` | boolean | yes | Whether an MCP-connected agent may start a contract run. |
| `gate_policy` | enum `"off"`, `"warn"`, `"block"` | yes | The Publish dialog's Contracts card: `off`, `warn` (default) or `block` (publishing needs a reason). |

### `ContractStatusOut` {#schema-contractstatusout}

The contract's latest verdict per version-policy target, for badges and gates.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `contract` | string | yes | Contract. |
| `version_policy` | string | yes | Version Policy. |
| `verdict` | enum `"passed"`, `"failed"`, `"unchecked"`, `"never-run"` | yes | The worst target: `failed`, then `unchecked`, then `never-run` (a target with no run), else `passed`. |
| `targets` | array of `ContractStatusTarget` | yes | Targets. |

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

### `ContractWorkspaceRunPage` {#schema-contractworkspacerunpage}

One page of the workspace's runs, newest first.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `items` | array of `ContractWorkspaceRunOut` | yes | Items. |
| `next_cursor` | string or null | no | Pass as `cursor` for the next page; `null` at the end. |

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

### `WorkspaceContractSettings` {#schema-workspacecontractsettings}

The workspace's settings, as ``GET`` and ``PUT`` answer.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `default_profile` | enum `"strict"`, `"balanced"`, `"lenient"` | yes | Strictness a new contract and the Check page start with. |
| `default_mode` | enum `"provider"`, `"consumer"` | yes | How responses are read (`provider` or `consumer`) by default. |
| `run_keep_count` | integer | yes | Keep each contract's newest N runs. |
| `run_keep_days` | integer | yes | Also keep every run younger than D days. |
| `ignore` | array of object | yes | Workspace-wide ignore rules, as a check takes them: `code`, `pointer`, `operation` (at least one), a required `reason` and an optional `expires` (YYYY-MM-DD). |
| `agent_run_start` | boolean | yes | Whether an MCP-connected agent may start a contract run. |
| `gate_policy` | enum `"off"`, `"warn"`, `"block"` | yes | The Publish dialog's Contracts card: `off`, `warn` (default) or `block` (publishing needs a reason). |
| `configured` | boolean | yes | `false` while the workspace has never saved settings (these are defaults). |
| `can_edit` | boolean | yes | Whether the caller may change them (`contracts:delete`). |
| `updated_at` | string (date-time) or null | no | When they were last saved. |
