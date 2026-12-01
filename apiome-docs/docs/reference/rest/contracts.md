---
title: "Contracts"
description: "REST endpoints tagged contracts: 2 operations."
sidebar_position: 31
tags: [rest, reference]
generated: apiome-rest/scripts/generate_rest_reference_docs.py
---

<!-- GENERATED FILE — do not edit by hand.
     Regenerate with: cd apiome-rest && uv run python scripts/generate_rest_reference_docs.py -->

Generated from `apiome-rest/openapi.yaml` (API version **1.728.0**) — do not edit by hand. How to authenticate is on the [REST API reference](./index.mdx#authentication).

Tag: `contracts` · 2 operations

## `GET /v1/contracts/exchange-schema` {#get-exchange-schema-v1-contracts-exchange-schema-get}

**Get the exchange document JSON Schema**

The JSON Schema (2020-12) of `apiome.contract.exchange/v1`: a document of HTTP exchanges — a request, a response or both, with ordered headers and a decoded `json`, `text` or `base64` body — that a contract check reads. No credential is needed. The CLI embeds the same schema.

Operation id: `get_exchange_schema_v1_contracts_exchange_schema_get`

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | The schema document. | `application/schema+json` any |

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
