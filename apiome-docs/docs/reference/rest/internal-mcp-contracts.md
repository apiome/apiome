---
title: "Internal MCP contracts"
description: "REST endpoints tagged internal-mcp-contracts: 7 operations."
sidebar_position: 50
tags: [rest, reference]
generated: apiome-rest/scripts/generate_rest_reference_docs.py
---

<!-- GENERATED FILE — do not edit by hand.
     Regenerate with: cd apiome-rest && uv run python scripts/generate_rest_reference_docs.py -->

Generated from `apiome-rest/openapi.yaml` (API version **1.775.14**) — do not edit by hand. How to authenticate is on the [REST API reference](./index.mdx#authentication).

Tag: `internal-mcp-contracts` · 7 operations

## `POST /v1/internal/mcp/contracts/check` {#check-v1-internal-mcp-contracts-check-post}

**contract_check: check exchanges against a version**

Check exchanges against a version of a spec; nothing is stored.

Args:
    body: The key and the check request.

Returns:
    The check report, its entries bounded.

Raises:
    HTTPException: 403 for the key; otherwise the refusals of ``POST …/contracts/check``.

Operation id: `check_v1_internal_mcp_contracts_check_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `X-Internal-Service-Token` | header | string or null | no | Header parameter: X Internal Service Token. |

**Request body** (required)

Request body for contract_check: check exchanges against a version.

- `application/json` — [`McpContractCheckRequest`](#schema-mcpcontractcheckrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for contract_check: check exchanges against a version. | `application/json` object |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/internal/mcp/contracts/check-schema` {#check-schema-v1-internal-mcp-contracts-check-schema-post}

**contract_schema_check: check a payload against a schema**

Check one payload against a schema; nothing is stored.

Args:
    body: The key, the schema's reference and the validate request.

Returns:
    The validate route's answer with its Contracts ``report``, bounded (:func:`bound_schema_answer`).

Raises:
    HTTPException: 403 for the key; otherwise the refusals of ``POST …/schemas/{ref}/validate``.

Operation id: `check_schema_v1_internal_mcp_contracts_check_schema_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `X-Internal-Service-Token` | header | string or null | no | Header parameter: X Internal Service Token. |

**Request body** (required)

Request body for contract_schema_check: check a payload against a schema.

- `application/json` — [`McpContractSchemaRequest`](#schema-mcpcontractschemarequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for contract_schema_check: check a payload against a schema. | `application/json` object |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/internal/mcp/contracts/check-trace` {#check-trace-v1-internal-mcp-contracts-check-trace-post}

**contract_trace_check: check a workflow trace**

Check an Arazzo workflow trace step by step; nothing is stored.

Args:
    body: The key and the trace-check request.

Returns:
    The trace report, its steps bounded.

Raises:
    HTTPException: 403 for the key; otherwise the refusals of ``POST …/contracts/check-trace``.

Operation id: `check_trace_v1_internal_mcp_contracts_check_trace_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `X-Internal-Service-Token` | header | string or null | no | Header parameter: X Internal Service Token. |

**Request body** (required)

Request body for contract_trace_check: check a workflow trace.

- `application/json` — [`McpContractTraceRequest`](#schema-mcpcontracttracerequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for contract_trace_check: check a workflow trace. | `application/json` object |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/internal/mcp/contracts/get` {#get-contract-v1-internal-mcp-contracts-get-post}

**contract_get: read one contract**

One contract and a payload-free summary of its cases.

A case holds a recorded request and response, so the summary names each case and says what it expects —
never the payload.

Args:
    body: The key and the contract's handle.

Returns:
    The contract, plus ``cases`` (``id``, ``position``, ``kind``, ``name``, ``expect``, ``operation``,
    ``tags``, ``enabled``).

Operation id: `get_contract_v1_internal_mcp_contracts_get_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `X-Internal-Service-Token` | header | string or null | no | Header parameter: X Internal Service Token. |

**Request body** (required)

Request body for contract_get: read one contract.

- `application/json` — [`McpContractGetRequest`](#schema-mcpcontractgetrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for contract_get: read one contract. | `application/json` object |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/internal/mcp/contracts/list` {#list-contracts-v1-internal-mcp-contracts-list-post}

**contract_list: list saved contracts**

One page of saved contracts, by handle.

Args:
    body: The key, filters and page.

Returns:
    ``{items, next_cursor}``.

Operation id: `list_contracts_v1_internal_mcp_contracts_list_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `X-Internal-Service-Token` | header | string or null | no | Header parameter: X Internal Service Token. |

**Request body** (required)

Request body for contract_list: list saved contracts.

- `application/json` — [`McpContractListRequest`](#schema-mcpcontractlistrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for contract_list: list saved contracts. | `application/json` object |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/internal/mcp/contracts/run-get` {#get-run-v1-internal-mcp-contracts-run-get-post}

**contract_run_get: read one run**

One run and its report, as stored (never re-checked).

Args:
    body: The key, the contract's handle and the run number.

Returns:
    ``{run, report}``; ``report`` is ``null`` while the run is still checking, and its case list is bounded.

Operation id: `get_run_v1_internal_mcp_contracts_run_get_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `X-Internal-Service-Token` | header | string or null | no | Header parameter: X Internal Service Token. |

**Request body** (required)

Request body for contract_run_get: read one run.

- `application/json` — [`McpContractRunGetRequest`](#schema-mcpcontractrungetrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for contract_run_get: read one run. | `application/json` object |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/internal/mcp/contracts/run-start` {#start-run-v1-internal-mcp-contracts-run-start-post}

**contract_run_start: start a run of a saved contract**

Start a run of a saved contract — only when the workspace lets agents.

Args:
    body: The key, the contract's handle and the run's overrides.

Returns:
    The run (``state: running`` for a large contract: read it again with ``contract_run_get``).

Raises:
    HTTPException: 403 ``mcp-contract-agent-action-off`` (audited); otherwise the refusals of
        ``POST …/runs``.

Operation id: `start_run_v1_internal_mcp_contracts_run_start_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `X-Internal-Service-Token` | header | string or null | no | Header parameter: X Internal Service Token. |

**Request body** (required)

Request body for contract_run_start: start a run of a saved contract.

- `application/json` — [`McpContractRunStartRequest`](#schema-mcpcontractrunstartrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 201 | Successful response for contract_run_start: start a run of a saved contract. | `application/json` object |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## Schemas used {#schemas-used}

### `HTTPValidationError` {#schema-httpvalidationerror}

Validation error response emitted when request data fails schema checks.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `detail` | array of `ValidationError` | no | Detail. |

### `McpContractCheckRequest` {#schema-mcpcontractcheckrequest}

``contract_check``: the check request, as ``POST …/contracts/check`` reads it.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `tenantId` | string | yes | The MCP key's tenant (trusted: internal route). |
| `keyId` | string | yes | The MCP key; its owner's role is applied. |
| `check` | object | yes | The body of `POST …/contracts/check` (`spec`, `exchanges` or `input`, `profile`, …). |
| `maxEntries` | integer | no | Entries returned. |

### `McpContractGetRequest` {#schema-mcpcontractgetrequest}

``contract_get``: one contract by handle.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `tenantId` | string | yes | The MCP key's tenant (trusted: internal route). |
| `keyId` | string | yes | The MCP key; its owner's role is applied. |
| `contract` | string | yes | The contract's handle. |

### `McpContractListRequest` {#schema-mcpcontractlistrequest}

``contract_list``: optional filters and a page.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `tenantId` | string | yes | The MCP key's tenant (trusted: internal route). |
| `keyId` | string | yes | The MCP key; its owner's role is applied. |
| `q` | string or null | no | A substring of handle, name or description. |
| `project` | string or null | no | Only contracts of this project. |
| `label` | string or null | no | Only contracts carrying this label. |
| `verdict` | enum `"passed"`, `"failed"`, `"unchecked"`, `"never-run"` or null | no | Only contracts whose latest run has this verdict. |
| `limit` | integer | no | Contracts per page. |
| `cursor` | string or null | no | `next_cursor` of the previous page. |

### `McpContractRunGetRequest` {#schema-mcpcontractrungetrequest}

``contract_run_get``: one run of a contract.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `tenantId` | string | yes | The MCP key's tenant (trusted: internal route). |
| `keyId` | string | yes | The MCP key; its owner's role is applied. |
| `contract` | string | yes | The contract's handle. |
| `run` | integer | yes | The run's number. |
| `maxEntries` | integer | no | Cases returned. |

### `McpContractRunStartRequest` {#schema-mcpcontractrunstartrequest}

``contract_run_start``: start a run of a saved contract.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `tenantId` | string | yes | The MCP key's tenant (trusted: internal route). |
| `keyId` | string | yes | The MCP key; its owner's role is applied. |
| `contract` | string | yes | The contract's handle. |
| `version` | string or null | no | Check this version. |
| `profile` | enum `"strict"`, `"balanced"`, `"lenient"` or null | no | Override the contract's profile for this run. |
| `cases` | array of string or null | no | Only these cases (ids or names). |

### `McpContractSchemaRequest` {#schema-mcpcontractschemarequest}

``contract_schema_check``: a payload and the schema it is checked against.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `tenantId` | string | yes | The MCP key's tenant (trusted: internal route). |
| `keyId` | string | yes | The MCP key; its owner's role is applied. |
| `schemaRef` | string | yes | The validate route's reference: `project/{slug}/{version}/{type}`, `registry/{namespace}/{name}`, …. |
| `check` | `SchemaInstanceValidationRequest` | yes | The body of `POST …/schemas/{ref}/validate`. Without `profile`, `mode` and `ignore` it is `balanced`. |
| `maxFindings` | integer | no | Findings returned. |

### `McpContractTraceRequest` {#schema-mcpcontracttracerequest}

``contract_trace_check``: the request of ``POST …/contracts/check-trace``.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `tenantId` | string | yes | The MCP key's tenant (trusted: internal route). |
| `keyId` | string | yes | The MCP key; its owner's role is applied. |
| `check` | object | yes | The body of `POST …/contracts/check-trace`. |
| `maxEntries` | integer | no | Steps returned. |
