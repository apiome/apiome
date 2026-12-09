---
title: "Browse"
description: "REST endpoints tagged browse: 20 operations."
sidebar_position: 14
tags: [rest, reference]
generated: apiome-rest/scripts/generate_rest_reference_docs.py
---

<!-- GENERATED FILE — do not edit by hand.
     Regenerate with: cd apiome-rest && uv run python scripts/generate_rest_reference_docs.py -->

Generated from `apiome-rest/openapi.yaml` (API version **1.775.14**) — do not edit by hand. How to authenticate is on the [REST API reference](./index.mdx#authentication).

Tag: `browse` · 20 operations

## `GET /v1/browse/tenants` {#list-public-browse-tenants-v1-browse-tenants-get}

**List Public Browse Tenants**

The public tenant directory, one window at a time.

Two of the three sorts are aggregates (project count, latest activity), so the directory
pages by ``limit`` + ``offset`` rather than by cursor; ``has_more`` says whether another
window follows (#7196).

The directory is the same for every caller, so its statistics, each window and each facet
count are reused for ``BROWSE_PUBLIC_CACHE_TTL_SECONDS`` (default 120 s) per API instance, and
the response says so: ``Cache-Control: public, max-age=<that interval>``. A publish therefore
shows up within one interval. With the setting at ``0`` every request reads the database and
the response is ``no-store`` (DBP-1.16, #7199).

Operation id: `list_public_browse_tenants_v1_browse_tenants_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `search` | query | string or null | no | Case-insensitive substring filter on tenant name and slug. |
| `sort` | query | enum `"latest"`, `"name"`, `"projects"` | no | Sort order: name (default), projects (desc), or latest activity (desc). |
| `protocol` | query | string or null | no | Filter by canonical paradigm: rest, rpc, event, graph, data_schema, agent. Punctuation-insensitive (``data-schema`` works) and unknown values simply match nothing. |
| `format` | query | string or null | no | Filter by specific source format key as captured at import (e.g. openapi-3.1, protobuf, graphql). Case-insensitive; unknown values simply match nothing. |
| `limit` | query | integer | no | Page size. At most 1000. |
| `offset` | query | integer | no | Rows to skip. Deprecated: page with `cursor` instead. At most 10,000. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list public browse tenants. | `application/json` [`BrowsePublicTenantsResponse`](#schema-browsepublictenantsresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/browse/tenants/{tenant_slug}/agents.json` {#get-tenant-agents-json-v1-browse-tenants-tenant-slug-agents-json-get}

**The tenant's agents.json over its published public artifacts (no auth)**

An agents.txt-companion `agents.json` listing every published public artifact of the tenant (its latest published version): its Browse page under `x-apiome-apis`, and for an A2A, MCP or ACP artifact the agent endpoint its source declares under `a2a` / `mcp` / `acp` (MFX-32.3). Private and draft artifacts are never listed. Re-imports as an Agentic-web Site Manifest.

Operation id: `get_tenant_agents_json_v1_browse_tenants__tenant_slug__agents_json_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `site_url` | query | string or null | no | The apiome-browse site root (origin plus base path, e.g. `https://browse.example.com`) the manifest's links point at. Defaults to `APIOME_PUBLIC_BROWSE_URL`; without either, links are site-relative. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for the tenant's agents.json over its published public artifacts (no auth). | `application/json` any |
| 404 | Tenant not found. | — |
| 422 | `site_url` is not an absolute http(s) URL. | — |
| 429 | Public export rate limit exceeded. | — |

## `GET /v1/browse/tenants/{tenant_slug}/llms.txt` {#get-tenant-llms-txt-v1-browse-tenants-tenant-slug-llms-txt-get}

**The tenant's llms.txt over its published public artifacts (no auth)**

An `llms.txt` (llmstxt.org) for the tenant: an `## APIs` section linking every published public artifact's Browse page, an `## Agents` section with each agent artifact's endpoint, and the matching agents.json under `## Optional` (MFX-32.3). Private and draft artifacts are never listed.

Operation id: `get_tenant_llms_txt_v1_browse_tenants__tenant_slug__llms_txt_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `site_url` | query | string or null | no | The apiome-browse site root (origin plus base path, e.g. `https://browse.example.com`) the manifest's links point at. Defaults to `APIOME_PUBLIC_BROWSE_URL`; without either, links are site-relative. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for the tenant's llms.txt over its published public artifacts (no auth). | `text/plain` any |
| 404 | Tenant not found. | — |
| 422 | `site_url` is not an absolute http(s) URL. | — |
| 429 | Public export rate limit exceeded. | — |

## `GET /v1/browse/tenants/{tenant_slug}/projects` {#list-public-browse-projects-v1-browse-tenants-tenant-slug-projects-get}

**List Public Browse Projects**

A tenant's Browse projects in slug order, one page at a time (#7196).

Pass the previous page's ``next_cursor`` as ``cursor`` until ``has_more`` is false. A
malformed cursor is a ``400``.

Operation id: `list_public_browse_projects_v1_browse_tenants__tenant_slug__projects_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `search` | query | string or null | no | Case-insensitive substring filter on project slug and name. |
| `domain` | query | string or null | no | Filter by project metadata domain or domainCategory (case-insensitive). |
| `has_published` | query | boolean | no | Only include projects with at least one published version (visibility rules apply). |
| `protocol` | query | string or null | no | Filter by canonical paradigm: rest, rpc, event, graph, data_schema, agent. Punctuation-insensitive (``data-schema`` works) and unknown values simply match nothing. |
| `format` | query | string or null | no | Filter by specific source format key as captured at import (e.g. openapi-3.1, protobuf, graphql). Case-insensitive; unknown values simply match nothing. |
| `limit` | query | integer | no | Page size. At most 1000. |
| `cursor` | query | string or null | no | Opaque cursor from the previous page (`next_cursor`, or the `X-Next-Cursor` header). Omit for the first page. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list public browse projects. | `application/json` [`BrowsePublicProjectsResponse`](#schema-browsepublicprojectsresponse) |
| 401 | Credentials provided but could not be validated. | — |
| 403 | Credentials provided but not authorized for this tenant. | — |
| 404 | Tenant not found. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/browse/tenants/{tenant_slug}/projects/{project_slug}/changelog.md` {#get-public-browse-project-changelog-markdown-v1-browse-tenants-tenant-slug-projects-project-slug-changelog-md-get}

**Get Public Browse Project Changelog Markdown**

The public changelog of one API as Markdown (PCX-2.1, #5896).

Anonymous and cacheable. Every published **public** version from ``version_changelogs``,
newest first. A classified version's block is exactly ``render_changelog_markdown`` of its
stored payload (after the optional filters); initial, failed and pending versions render an
explicit note. Blocks are separated by a horizontal rule. Same content as the Browse
``/tenant/{t}/{p}/changelog`` page; ``severity``, ``pathGroup`` and ``since`` match its filters.

Operation id: `get_public_browse_project_changelog_markdown_v1_browse_tenants__tenant_slug__projects__project_slug__changelog_md_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_slug` | path | string | yes | URL-safe project slug within the tenant. |
| `severity` | query | enum `"breaking"`, `"non-breaking"`, `"docs-only"` or null | no | Only changes of this severity. |
| `pathGroup` | query | string or null | no | Only changes in this path group (for example `/paths/~1pets`). |
| `since` | query | string or null | no | Only versions published after this version label (exclusive). Unknown labels keep every version. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | The project changelog as Markdown, one block per published version, newest first. | `text/markdown` string |
| 304 | Not modified (``If-None-Match`` matched the ETag). | — |
| 404 | Tenant or project not found, or the project has no public published version. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/browse/tenants/{tenant_slug}/projects/{project_slug}/contract-badges/{contract_slug}/badge.svg` {#contract-badge-svg-v1-browse-tenants-tenant-slug-projects-project-slug-contract-badges-contract-slug-badge-svg-get}

**SVG badge of a contract**

``contract: <handle> | passed / failed / unchecked / unknown``, against the latest published version.

Operation id: `contract_badge_svg_v1_browse_tenants__tenant_slug__projects__project_slug__contract_badges__contract_slug__badge_svg_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_slug` | path | string | yes | URL-safe project slug within the tenant. |
| `contract_slug` | path | string | yes | Path parameter identifying the contract slug segment. |
| `token` | query | string or null | no | The contract's badge token; needed unless its project is public. |
| `If-None-Match` | header | string or null | no | ETag from a prior response; returns 304 when unchanged. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for svg badge of a contract. | `image/svg+xml` any |
| 304 | Unchanged. | — |
| 404 | No such contract, or it is private and the token is missing or wrong. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/browse/tenants/{tenant_slug}/projects/{project_slug}/contract-badges/{contract_slug}/shields.json` {#contract-badge-shields-v1-browse-tenants-tenant-slug-projects-project-slug-contract-badges-contract-slug-shields-json-get}

**shields.io endpoint of a contract**

The shields.io endpoint document of a contract's badge.

Operation id: `contract_badge_shields_v1_browse_tenants__tenant_slug__projects__project_slug__contract_badges__contract_slug__shields_json_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_slug` | path | string | yes | URL-safe project slug within the tenant. |
| `contract_slug` | path | string | yes | Path parameter identifying the contract slug segment. |
| `token` | query | string or null | no | The contract's badge token; needed unless its project is public. |
| `If-None-Match` | header | string or null | no | ETag from a prior response; returns 304 when unchanged. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for shields.io endpoint of a contract. | `application/json` any |
| 304 | Unchanged. | — |
| 404 | No such contract, or it is private and the token is missing or wrong. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/browse/tenants/{tenant_slug}/projects/{project_slug}/pact-badges` {#project-pact-status-v1-browse-tenants-tenant-slug-projects-project-slug-pact-badges-get}

**Pact status of a public project**

The state of every pacticipant bound to a public project, with badge URLs and its consumers.

Operation id: `project_pact_status_v1_browse_tenants__tenant_slug__projects__project_slug__pact_badges_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_slug` | path | string | yes | URL-safe project slug within the tenant. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for pact status of a public project. | `application/json` object |
| 404 | No such public project, or nothing bound to it by that name. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/browse/tenants/{tenant_slug}/projects/{project_slug}/pact-badges/pacticipants/{pacticipant_slug}/badge.svg` {#pacticipant-badge-svg-v1-browse-tenants-tenant-slug-projects-project-slug-pact-badges-pacticipants-pacticipant-slug-badge-svg-get}

**SVG badge of a pacticipant**

``pact: <pacticipant> | verified / failing / unknown``.

Operation id: `pacticipant_badge_svg_v1_browse_tenants__tenant_slug__projects__project_slug__pact_badges_pacticipants__pacticipant_slug__badge_svg_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_slug` | path | string | yes | URL-safe project slug within the tenant. |
| `pacticipant_slug` | path | string | yes | Path parameter identifying the pacticipant slug segment. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for svg badge of a pacticipant. | `image/svg+xml` any |
| 404 | No such public project, or nothing bound to it by that name. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/browse/tenants/{tenant_slug}/projects/{project_slug}/pact-badges/pacticipants/{pacticipant_slug}/shields.json` {#pacticipant-badge-shields-v1-browse-tenants-tenant-slug-projects-project-slug-pact-badges-pacticipants-pacticipant-slug-shields-json-get}

**shields.io endpoint of a pacticipant**

The shields.io endpoint document of a pacticipant.

Operation id: `pacticipant_badge_shields_v1_browse_tenants__tenant_slug__projects__project_slug__pact_badges_pacticipants__pacticipant_slug__shields_json_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_slug` | path | string | yes | URL-safe project slug within the tenant. |
| `pacticipant_slug` | path | string | yes | Path parameter identifying the pacticipant slug segment. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for shields.io endpoint of a pacticipant. | `application/json` any |
| 404 | No such public project, or nothing bound to it by that name. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/browse/tenants/{tenant_slug}/projects/{project_slug}/pact-badges/pacts/provider/{provider_slug}/consumer/{consumer_slug}/badge.svg` {#pact-badge-svg-v1-browse-tenants-tenant-slug-projects-project-slug-pact-badges-pacts-provider-provider-slug-consumer-consumer-slug-badge-svg-get}

**SVG badge of one pact**

``pact: <consumer> → <provider> | verified / failing / unknown``.

Operation id: `pact_badge_svg_v1_browse_tenants__tenant_slug__projects__project_slug__pact_badges_pacts_provider__provider_slug__consumer__consumer_slug__badge_svg_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_slug` | path | string | yes | URL-safe project slug within the tenant. |
| `provider_slug` | path | string | yes | Path parameter identifying the provider slug segment. |
| `consumer_slug` | path | string | yes | Path parameter identifying the consumer slug segment. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for svg badge of one pact. | `image/svg+xml` any |
| 404 | No such public project, or nothing bound to it by that name. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/browse/tenants/{tenant_slug}/projects/{project_slug}/pact-badges/pacts/provider/{provider_slug}/consumer/{consumer_slug}/shields.json` {#pact-badge-shields-v1-browse-tenants-tenant-slug-projects-project-slug-pact-badges-pacts-provider-provider-slug-consumer-consumer-slug-shields-json-get}

**shields.io endpoint of one pact**

The shields.io endpoint document of one pact.

Operation id: `pact_badge_shields_v1_browse_tenants__tenant_slug__projects__project_slug__pact_badges_pacts_provider__provider_slug__consumer__consumer_slug__shields_json_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_slug` | path | string | yes | URL-safe project slug within the tenant. |
| `provider_slug` | path | string | yes | Path parameter identifying the provider slug segment. |
| `consumer_slug` | path | string | yes | Path parameter identifying the consumer slug segment. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for shields.io endpoint of one pact. | `application/json` any |
| 404 | No such public project, or nothing bound to it by that name. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/browse/tenants/{tenant_slug}/projects/{project_slug}/versions` {#list-public-browse-versions-v1-browse-tenants-tenant-slug-projects-project-slug-versions-get}

**List Public Browse Versions**

A project's published versions, highest semantic version first (#7196).

The order is computed after the read, so the list pages by ``limit`` + ``offset`` (not by
cursor) over the project's 2,000 most recently published versions; ``has_more`` says whether
another window follows.

Operation id: `list_public_browse_versions_v1_browse_tenants__tenant_slug__projects__project_slug__versions_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_slug` | path | string | yes | URL-safe project slug within the tenant. |
| `since` | query | string (date-time) or null | no | Include only versions whose published_at is at or after this timestamp (ISO 8601). |
| `limit` | query | integer | no | Page size. At most 1000. |
| `offset` | query | integer | no | Rows to skip. Deprecated: page with `cursor` instead. At most 10,000. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list public browse versions. | `application/json` [`BrowsePublicVersionsResponse`](#schema-browsepublicversionsresponse) |
| 401 | Credentials provided but could not be validated. | — |
| 403 | Credentials provided but not authorized for this tenant. | — |
| 404 | Tenant or project not found. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/browse/tenants/{tenant_slug}/projects/{project_slug}/versions/{version_slug}/check` {#check-public-payload-v1-browse-tenants-tenant-slug-projects-project-slug-versions-version-slug-check-post}

**Check a payload against a published public version (no auth)**

Check **one** exchange — a request, a response or both — or **one** payload for a schema against a published, public version, without an account. Nothing is stored. The anonymous counterpart of `POST /v1/tenants/{tenant_slug}/contracts/check`; Browse's **Check a payload** calls it.

Send exactly one of `exchange` and `payload`. `payload` (SCT-9.11) is an `apiome.contract.payload/v1` document: the payload and the schema's name or JSON Pointer; the version must be OpenAPI and needs no operations. Both spend the same limits.

It is checked against the document `GET /v1/schema` serves (operations marked `x-private` are not in it), with the `balanced` profile and the `provider` reading. There is no batch, raw text, spec upload, ignore rule or base path. The report is the check report with `exchanges` (one entry) and `verdict`, without the summary and coverage.

Limits: `contracts_public_check_rate_limit_per_minute` checks per address, `contracts_public_check_project_rate_limit_per_minute` per project, a body of `contracts_public_check_max_bytes`, and `contracts_public_check_time_budget_seconds` of validation. The project's owner can turn the check off (`publicPayloadCheck` on the project).

Operation id: `check_public_payload_v1_browse_tenants__tenant_slug__projects__project_slug__versions__version_slug__check_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_slug` | path | string | yes | URL-safe project slug within the tenant. |
| `version_slug` | path | string | yes | Semantic version label or version slug (for example ``1.0.0``). |

**Request body** (required)

Request body for check a payload against a published public version (no auth).

- `application/json` — object

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `exchange` | object or null | no | One exchange, as in an `apiome.contract.exchange/v1` document: a `request`, a `response` or both. `operation` (`operationId`, or `method` and `path`) names the operation when the request does not. |
| `payload` | object or null | no | Instead of `exchange`, one `apiome.contract.payload/v1` document: a payload and the schema it is checked against. `schema` is a component schema's name, or the JSON Pointer of a schema in the document; `body` holds the payload as `json`, `text` or `base64`. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | The check report of the one exchange or payload. | `application/json` object |
| 403 | `contracts-public-check-disabled`: the project's owner turned the check off. | — |
| 404 | `contracts-check-reference-not-found`: no published public version matches the slugs (private, draft and unknown versions are indistinguishable). | — |
| 413 | `contracts-check-too-large` (body over the limit), `contracts-check-limit-exceeded` or `contracts-check-over-time-budget`. | — |
| 422 | `contracts-check-request-invalid` (not one exchange or one payload), `contracts-check-input-unreadable` or `contracts-check-spec-unreadable` (the version has no HTTP operations or, for a payload, is not OpenAPI). | — |
| 429 | `contracts-check-rate-limited`: over a budget; see `Retry-After`. | — |

## `POST /v1/browse/tenants/{tenant_slug}/projects/{project_slug}/versions/{version_slug}/export/document` {#emit-public-export-document-v1-browse-tenants-tenant-slug-projects-project-slug-versions-version-slug-export-document-post}

**Emit the export document for a published public version (no auth)**

Emit the published public version to one ``target`` through the Emitter SPI and return the document itself — JSON by default, YAML when ``Accept: application/yaml`` is sent — as a download. The anonymous counterpart of ``POST /v1/export/{tenant_slug}/document``. A target that writes more than one file (Bruno, Hoppscotch, Thunder Client) returns every file as an ``application/zip`` bundle with a ``manifest.json``. Strictly read-only: no field-identity state is persisted for anonymous exports.

Operation id: `emit_public_export_document_v1_browse_tenants__tenant_slug__projects__project_slug__versions__version_slug__export_document_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_slug` | path | string | yes | URL-safe project slug within the tenant. |
| `version_slug` | path | string | yes | Semantic version label or version slug (for example ``1.0.0``). |
| `accept` | header | string or null | no | Requested response content type (``Accept`` header). |

**Request body** (required)

Request body for emit the export document for a published public version (no auth).

- `application/json` — [`PublicExportDocumentRequest`](#schema-publicexportdocumentrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | The emitted document, or the zip bundle of a multi-file target. | `application/json` any; `application/x-yaml` any; `application/zip` any |
| 404 | No published public version matches the slugs (private, draft, and unknown versions are indistinguishable). | — |
| 413 | Emitted document exceeds the public download size cap (MFX-7.3). | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |
| 429 | Public export rate limit exceeded (MFX-7.3). | — |

## `POST /v1/browse/tenants/{tenant_slug}/projects/{project_slug}/versions/{version_slug}/export/preview` {#preview-public-export-fidelity-v1-browse-tenants-tenant-slug-projects-project-slug-versions-version-slug-export-preview-post}

**Preview export fidelity for a published public version (no auth)**

Compute the full fidelity report for exporting the published public version to one target — the per-construct LossinessReport, the user-facing advisory (MFX-2.4), and the tier summary — **without producing the artifact**. The anonymous counterpart of ``POST /v1/export/{tenant_slug}/preview``; backs the public fidelity advisory (MFX-7.2).

Operation id: `preview_public_export_fidelity_v1_browse_tenants__tenant_slug__projects__project_slug__versions__version_slug__export_preview_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_slug` | path | string | yes | URL-safe project slug within the tenant. |
| `version_slug` | path | string | yes | Semantic version label or version slug (for example ``1.0.0``). |

**Request body** (required)

Request body for preview export fidelity for a published public version (no auth).

- `application/json` — [`PublicExportPreviewRequest`](#schema-publicexportpreviewrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for preview export fidelity for a published public version (no auth). | `application/json` [`PublicExportPreviewResponse`](#schema-publicexportpreviewresponse) |
| 404 | No published public version matches the slugs (private, draft, and unknown versions are indistinguishable). | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |
| 429 | Public export rate limit exceeded (MFX-7.3). | — |

## `GET /v1/browse/tenants/{tenant_slug}/projects/{project_slug}/versions/{version_slug}/export/targets` {#list-public-export-targets-v1-browse-tenants-tenant-slug-projects-project-slug-versions-version-slug-export-targets-get}

**List export targets for a published public version (no auth)**

For the published public version identified by the slugs, enumerate every registered export target (descriptor + capability profile + options) with a cheap per-target fidelity badge (tier + preserved-%). The anonymous counterpart of ``GET /v1/export/{tenant_slug}/targets``; drives the public export dialog's target cards and fidelity warning (MFX-7.1).

Operation id: `list_public_export_targets_v1_browse_tenants__tenant_slug__projects__project_slug__versions__version_slug__export_targets_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_slug` | path | string | yes | URL-safe project slug within the tenant. |
| `version_slug` | path | string | yes | Semantic version label or version slug (for example ``1.0.0``). |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list export targets for a published public version (no auth). | `application/json` [`PublicExportTargetsResponse`](#schema-publicexporttargetsresponse) |
| 404 | No published public version matches the slugs (private, draft, and unknown versions are indistinguishable). | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |
| 429 | Public export rate limit exceeded (MFX-7.3). | — |

## `GET /v1/browse/tenants/{tenant_slug}/projects/{project_slug}/versions/{version_slug}/sdk` {#get-public-sdk-info-v1-browse-tenants-tenant-slug-projects-project-slug-versions-version-slug-sdk-get}

**Describe the public SDK available for a published public version (no auth)**

Return what the browse Get SDK panel needs to render itself.

A 404 is the panel's instruction to render nothing at all — it is what an unpublished, private
or non-opted-in project returns, so the caller needs no second question.

Args:
    tenant_slug: The owning tenant's slug.
    project_slug: The project (artifact) slug within the tenant.
    version_slug: The version label (e.g. ``1.0.0``) of the published revision.

Returns:
    The :class:`PublicSdkInfoResponse`.

Operation id: `get_public_sdk_info_v1_browse_tenants__tenant_slug__projects__project_slug__versions__version_slug__sdk_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_slug` | path | string | yes | URL-safe project slug within the tenant. |
| `version_slug` | path | string | yes | Semantic version label or version slug (for example ``1.0.0``). |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for describe the public sdk available for a published public version (no auth). | `application/json` [`PublicSdkInfoResponse`](#schema-publicsdkinforesponse) |
| 404 | No published public version matches the slugs, or the project has not enabled public SDK access. The two are deliberately indistinguishable. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |
| 429 | Public export rate limit exceeded (MFX-7.3). | — |

## `GET /v1/browse/tenants/{tenant_slug}/projects/{project_slug}/versions/{version_slug}/sdk/download` {#download-public-sdk-v1-browse-tenants-tenant-slug-projects-project-slug-versions-version-slug-sdk-download-get}

**Download the client kit for a published public version (no auth)**

Serve the ``sdk.client-kit.v1`` archive for one published public version.

The archive is built per request and is byte-deterministic, so its ``ETag`` is a digest of the
bytes themselves and a repeat request with ``If-None-Match`` short-circuits to 304 without the
body being sent.

Args:
    request: The incoming request, for the running API version.
    tenant_slug: The owning tenant's slug.
    project_slug: The project (artifact) slug within the tenant.
    version_slug: The version label (e.g. ``1.0.0``) of the published revision.
    if_none_match: Standard conditional-request header.

Returns:
    The zip archive, or an empty 304.

Raises:
    HTTPException: 404 when no public SDK is available; 413 when the kit exceeds the public
        download cap.

Operation id: `download_public_sdk_v1_browse_tenants__tenant_slug__projects__project_slug__versions__version_slug__sdk_download_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_slug` | path | string | yes | URL-safe project slug within the tenant. |
| `version_slug` | path | string | yes | Semantic version label or version slug (for example ``1.0.0``). |
| `If-None-Match` | header | string or null | no | ETag from a prior response; returns 304 when unchanged. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | The client kit archive. | `application/zip` any |
| 304 | Not modified (ETag matched If-None-Match). | — |
| 404 | No published public version matches the slugs, or the project has not enabled public SDK access. The two are deliberately indistinguishable. | — |
| 413 | The kit exceeds the public download limit. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |
| 429 | Public export rate limit exceeded (MFX-7.3). | — |

## `GET /v1/browse/tenants/{tenant_slug}/projects/{project_slug}/versions/{version_slug}/snippets/{operation_id}` {#get-public-operation-snippet-v1-browse-tenants-tenant-slug-projects-project-slug-versions-version-slug-snippets-operation-id-get}

**Render a usage snippet for one operation of a published public version (no auth)**

Return the install + call snippet for one operation of a published public version.

The anonymous counterpart of the authenticated snippet route, addressed by URL slugs.
Backs the browse operation pages' snippet tabs (SDK-3.3) and the Try It copy-as-code
feature (SIM-3.5) so both consume one source of truth.

Args:
    tenant_slug: The owning tenant's slug.
    project_slug: The project (artifact) slug within the tenant.
    version_slug: The version label (e.g. ``1.0.0``) of the published revision.
    operation_id: operationId, canonical name, or URL-encoded canonical key.
    lang: ``ts`` / ``python`` / ``curl`` (aliases ``fetch`` / ``httpx``).
    if_none_match: Standard conditional-request header.

Returns:
    The :class:`PublicSnippetResponse` JSON, or an empty 304.

Operation id: `get_public_operation_snippet_v1_browse_tenants__tenant_slug__projects__project_slug__versions__version_slug__snippets__operation_id__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_slug` | path | string | yes | URL-safe project slug within the tenant. |
| `version_slug` | path | string | yes | Semantic version label or version slug (for example ``1.0.0``). |
| `operation_id` | path | string | yes | Operation identifier within the path. |
| `lang` | query | string | yes | Snippet language: ts \| python \| curl (aliases: fetch → ts, httpx → python). |
| `If-None-Match` | header | string or null | no | ETag from a prior response; returns 304 when unchanged. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for render a usage snippet for one operation of a published public version (no auth). | `application/json` any |
| 304 | Not modified (ETag matched If-None-Match). | — |
| 400 | Unknown lang value. | — |
| 404 | No published public version matches the slugs (private, draft, and unknown versions are indistinguishable), the project has not enabled public SDK access (SDK-3.3), or the operation is unknown. | — |
| 422 | The operation has no HTTP binding (no snippet is defined). | — |
| 429 | Public export rate limit exceeded (MFX-7.3). | — |

## Schemas used {#schemas-used}

### `BrowsePublicProjectsResponse` {#schema-browsepublicprojectsresponse}

Published-public projects for a tenant (anonymous), or full tenant project list for members.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `tenant_slug` | string | yes | URL-safe tenant slug used in path parameters. |
| `tenant_name` | string | yes | Tenant Name. |
| `projects` | array of `BrowsePublicProjectRow` | yes | Projects. |
| `filtered_count` | integer | yes | How many projects this page holds. |
| `has_more` | boolean | no | Whether more projects follow this page (#7196). |
| `next_cursor` | string or null | no | Pass as ``cursor`` to read the next page; null on the last page. |
| `facets` | `BrowseFacets` | no | Protocol/format facet counts for this tenant, honouring ``search``/``domain`` (MFI-6.1). |

### `BrowsePublicTenantsResponse` {#schema-browsepublictenantsresponse}

Public tenant directory for CLI and integrations (no authentication).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `directory_stats` | `BrowseDirectoryStats` | yes | Directory Stats. |
| `tenants` | array of `BrowsePublicTenantRow` | yes | Tenants. |
| `filtered_count` | integer | yes | How many tenants this page holds. |
| `has_more` | boolean | no | Whether more tenants follow this page (#7196). |
| `facets` | `BrowseFacets` | no | Protocol/format facet counts across the directory, honouring ``search`` (MFI-6.1). |

### `BrowsePublicVersionsResponse` {#schema-browsepublicversionsresponse}

Published versions for browse parity (anonymous public slice or member-authenticated view).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `tenant_slug` | string | yes | URL-safe tenant slug used in path parameters. |
| `tenant_name` | string | yes | Tenant Name. |
| `project_slug` | string | yes | Project Slug. |
| `project_name` | string | yes | Project Name. |
| `versions` | array of `BrowsePublicVersionRow` | yes | Versions. |
| `filtered_count` | integer | yes | How many versions this page holds. |
| `has_more` | boolean | no | Whether more versions follow this page (#7196). |

### `HTTPValidationError` {#schema-httpvalidationerror}

Validation error response emitted when request data fails schema checks.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `detail` | array of `ValidationError` | no | Detail. |

### `PublicExportDocumentRequest` {#schema-publicexportdocumentrequest}

An emit request for the public path: the chosen target + per-emit options.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `target` | string | yes | Target emitter key (``asyncapi``) or format key (``asyncapi-3``). |
| `options` | object or null | no | Per-target emit options (MFX-1.4); null or empty applies the target defaults. |

### `PublicExportPreviewRequest` {#schema-publicexportpreviewrequest}

A dry-run fidelity preview request for the public path: just the chosen target.

Unlike the authenticated surface, the source coordinates live in the URL (the slugs), so
the body only selects the target and the advisory threshold.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `target` | string | yes | Target emitter key (``openapi``) or format key (``openapi-3.1``). |
| `min_severity` | `LossinessSeverity` | no | Lowest loss severity that raises the advisory (MFX-2.4); does not affect the report or counts. |

### `PublicExportPreviewResponse` {#schema-publicexportpreviewresponse}

The dry-run fidelity preview for one (published source, target) pair (MFX-7.1).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `tenant_slug` | string | yes | The owning tenant's slug, as requested. |
| `project_slug` | string | yes | The project (artifact) slug, as requested. |
| `version_slug` | string | yes | The version label, as requested (e.g. ``1.0.0``). |
| `version_record_id` | string | yes | The resolved revision (``versions.id``). |
| `version_label` | string or null | no | The resolved revision's source-declared version label. |
| `fidelity` | `ExportFidelity` | yes | The full fidelity envelope (target + tier + report + advisory), no artifact. |

### `PublicExportTargetsResponse` {#schema-publicexporttargetsresponse}

The per-target fidelity list for one published public revision (MFX-7.1).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `tenant_slug` | string | yes | The owning tenant's slug, as requested. |
| `project_slug` | string | yes | The project (artifact) slug, as requested. |
| `version_slug` | string | yes | The version label, as requested (e.g. ``1.0.0``). |
| `version_record_id` | string | yes | The resolved revision (``versions.id``). |
| `version_label` | string or null | no | The resolved revision's source-declared version label. |
| `targets` | array of `ExportTargetFidelity` | no | Every registered target with its per-source fidelity, in registry order. |

### `PublicSdkInfoResponse` {#schema-publicsdkinforesponse}

Everything the browse Get SDK panel needs, in one anonymous call.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `tenant_slug` | string | yes | The owning tenant's slug, as requested. |
| `project_slug` | string | yes | The project (artifact) slug, as requested. |
| `version_slug` | string | yes | The version label, as requested (e.g. ``1.0.0``). |
| `version_record_id` | string | yes | The resolved revision (``versions.id``). |
| `version_label` | string or null | no | The resolved revision's source-declared version label. |
| `api_title` | string or null | no | The API's declared title. |
| `languages` | array of `SdkLanguageModel` | no | Languages offered, in documentation order. |
| `packages` | array of `SdkPackageModel` | no | Resolved package names for this project, empty when none are configured. |
| `operation_count` | integer | yes | Operations the kit carries a snippet for (non-HTTP ones are excluded). |
| `total_operation_count` | integer | yes | Operations the API declares in total. |
| `truncated` | boolean | yes | True when the API has more operations than one kit carries. |
| `license_header` | string or null | no | The licence text stamped on every snippet, when configured. |
| `settings_fingerprint` | string or null | no | Fingerprint of the merged SDK settings the kit was branded with (SDK-3.4). |
| `go_client` | `SdkGoClientModel` | yes | The generated Go client the download carries (SDK-2.4). |
| `server_stubs` | `SdkServerStubsModel` | yes | The generated server stubs the download carries (SDK-2.5). |
| `terraform_provider` | `SdkTerraformProviderModel` | yes | The generated Terraform provider the download carries (SDK-4.4). |
| `mcp_server` | `SdkMcpServerModel` | yes | The generated MCP server the download carries (SDK-4.5). |
| `download` | `SdkDownloadModel` | yes | Download. |
