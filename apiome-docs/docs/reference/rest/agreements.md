---
title: "Agreements"
description: "REST endpoints tagged agreements: 54 operations."
sidebar_position: 8
tags: [rest, reference]
generated: apiome-rest/scripts/generate_rest_reference_docs.py
---

<!-- GENERATED FILE — do not edit by hand.
     Regenerate with: cd apiome-rest && uv run python scripts/generate_rest_reference_docs.py -->

Generated from `apiome-rest/openapi.yaml` (API version **1.775.13**) — do not edit by hand. How to authenticate is on the [REST API reference](./index.mdx#authentication).

Tag: `agreements` · 54 operations

## `GET /v1/tenants/{tenant_slug}/agreement-templates` {#list-agreement-templates-v1-tenants-tenant-slug-agreement-templates-get}

**List agreement templates**

The templates this workspace can create an agreement from: the built-in ones (Standard API, Data Sharing, Data Processing, Internal SLA, Partner Integration) first, then the workspace's custom templates, each by name. At most 500. `category` keeps one kind. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `list_agreement_templates_v1_tenants__tenant_slug__agreement_templates_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `category` | query | enum `"api"`, `"data_sharing"`, `"data_processing"`, `"internal"`, `"partner"`, `"other"` or null | no | Keep only this kind of template. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list agreement templates. | `application/json` [`AgreementTemplateList`](#schema-agreementtemplatelist) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/agreement-templates` {#create-agreement-template-v1-tenants-tenant-slug-agreement-templates-post}

**Save a custom agreement template**

Save a template only this workspace sees. Send either `source_agreement_id` — **Save as template**: the agreement's title, parties, terms and legal text are copied, and with `replace_party_names` each party's name becomes a placeholder (`{{provider_name}}`, `{{consumer_name}}`…) — or `content`. Every `{{name}}` the text uses becomes a placeholder. Names are unique in the workspace (`409 template_name_taken`); a workspace keeps at most 200 (`409 template_limit_reached`). Requires `agreements:create`; API keys need `agreements:write`.

Operation id: `create_agreement_template_v1_tenants__tenant_slug__agreement_templates_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for save a custom agreement template.

- `application/json` — [`AgreementTemplateCreateBody`](#schema-agreementtemplatecreatebody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 201 | Successful response for save a custom agreement template. | `application/json` [`AgreementTemplateOut`](#schema-agreementtemplateout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreement-templates/{template_id}` {#read-agreement-template-v1-tenants-tenant-slug-agreement-templates-template-id-get}

**Read an agreement template**

A template with its parties, terms, legal text and placeholders. Another workspace's custom template is `404`. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `read_agreement_template_v1_tenants__tenant_slug__agreement_templates__template_id__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `template_id` | path | string | yes | The template's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for read an agreement template. | `application/json` [`AgreementTemplateOut`](#schema-agreementtemplateout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/agreement-templates/{template_id}/instantiate` {#instantiate-agreement-template-v1-tenants-tenant-slug-agreement-templates-template-id-instantiate-post}

**Create a draft agreement from a template**

Create a draft agreement pre-filled with the template's title, parties, terms and legal text, every `{{placeholder}}` replaced by its value in `variables` (or its default). The draft is an ordinary draft: every field stays editable. `title` and the effective dates may be sent too. A placeholder with neither a value nor a default is `422 missing_variables`, a variable the template does not have `422 unknown_variables`; both name them in `names`. Writes version 1 and a `create` event naming the template. `ETag` is the version. Requires `agreements:create`; API keys need `agreements:write`.

Operation id: `instantiate_agreement_template_v1_tenants__tenant_slug__agreement_templates__template_id__instantiate_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `template_id` | path | string | yes | The template's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (optional)

Request body for create a draft agreement from a template.

- `application/json` — [`AgreementInstantiateBody`](#schema-agreementinstantiatebody) or null

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 201 | Successful response for create a draft agreement from a template. | `application/json` [`AgreementOut`](#schema-agreementout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements` {#list-workspace-agreements-v1-tenants-tenant-slug-agreements-get}

**List agreements**

One page of the workspace's agreements, newest first.

Filters: `status` (repeat for several), `party` (a party with exactly this name), and `effective_from` / `effective_to` (agreements in effect at some point in the range; an agreement with no start or end date is open-ended on that side). `view` is one of the dashboard's views: `expiring` keeps agreements in effect whose end date is today or within the next 90 days, `violations` those that are violated or have an open breach; it combines with the other filters. Each agreement carries its `open_breaches`, `compliance_score` and `health`. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `list_workspace_agreements_v1_tenants__tenant_slug__agreements_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `status` | query | array of enum `"draft"`, `"in_review"`, `"active"`, `"expired"`, `"terminated"`, `"violated"`, … or null | no | Keep only these statuses. |
| `party` | query | string or null | no | Keep only agreements with this party. |
| `effective_from` | query | string (date) or null | no | In effect on or after this day. |
| `effective_to` | query | string (date) or null | no | In effect on or before this day. |
| `view` | query | enum `"all"`, `"expiring"`, `"violations"` | no | A dashboard view: every agreement, those expiring soon, or violations. |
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

## `GET /v1/tenants/{tenant_slug}/agreements/dashboard` {#read-agreements-dashboard-v1-tenants-tenant-slug-agreements-dashboard-get}

**Read the agreements dashboard counts**

The counts the agreements dashboard shows above its list: `active` agreements, agreements in effect that end this calendar month (`expiring_this_month`), those that end within 90 days (`expiring_soon`, the `view=expiring` list) and those that are violated or have an open breach (`violations`, the `view=violations` list). Days are counted in UTC from `as_of`. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `read_agreements_dashboard_v1_tenants__tenant_slug__agreements_dashboard_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for read the agreements dashboard counts. | `application/json` [`AgreementDashboardOut`](#schema-agreementdashboardout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/shareable-schemas` {#list-agreement-shareable-schemas-v1-tenants-tenant-slug-agreements-shareable-schemas-get}

**List the schemas an agreement can share**

The frozen class schemas of the workspace's project versions — written when a version is published or frozen — with the properties each declares, ordered by project, version and class. This is what the data-sharing schema picker browses; a draft version's classes are not listed until it is captured. `q` keeps classes whose name, project slug or project name contains the text; `project` keeps one project (its slug). Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `list_agreement_shareable_schemas_v1_tenants__tenant_slug__agreements_shareable_schemas_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `q` | query | string or null | no | Text in the class name, project slug or project name. |
| `project` | query | string or null | no | Keep only this project (its slug). |
| `limit` | query | integer | no | Page size. |
| `cursor` | query | string or null | no | The previous page's `next_cursor`. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list the schemas an agreement can share. | `application/json` [`ShareableSchemaPage`](#schema-shareableschemapage) |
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

Move an agreement in review to `active`. A draft must be submitted first: any status but `in_review` is `409 invalid_transition`. Every required party — each provider and each consumer — must have approved the current version (`POST …/approve`); otherwise `409 approvals_incomplete`, with the parties still `missing`. Every required party must then have signed it (`POST …/sign`); otherwise `409 signatures_incomplete`, with the parties still `missing`. The last signature activates the agreement itself, so this call is not needed: it answers what an agreement in review is still waiting for. Requires `agreements:edit`; API keys need `agreements:write`.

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

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/approvals` {#read-agreement-approvals-v1-tenants-tenant-slug-agreements-agreement-id-approvals-get}

**Read an agreement's approval state**

The approval checklist: one row per party saying whether it has approved the current version, who recorded it, and the newest version it ever approved — and `history`, every approval recorded. `complete` is true when every required party (each provider and consumer) has approved the current version, which is what `POST …/activate` needs. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `read_agreement_approvals_v1_tenants__tenant_slug__agreements__agreement_id__approvals_get`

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
| 200 | Successful response for read an agreement's approval state. | `application/json` [`AgreementApprovalsOut`](#schema-agreementapprovalsout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/agreements/{agreement_id}/approve` {#approve-agreement-version-v1-tenants-tenant-slug-agreements-agreement-id-approve-post}

**Approve the current version for a party**

Record that a party approves the agreement's current version. Any workspace member who may edit agreements records it on the party's behalf; the approval keeps who did. Only a provider or a consumer approves (`422 party_does_not_approve` for an observer, `422 unknown_party` for a name the agreement does not have), once per version (`409 already_approved`). Send the `version` you read: the call is `412` when a proposal has moved the agreement on. Only an agreement in review is approved (`409 agreement_not_in_review`). When every required party has approved the same version, `POST …/activate` is allowed. Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `approve_agreement_version_v1_tenants__tenant_slug__agreements__agreement_id__approve_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for approve the current version for a party.

- `application/json` — [`AgreementApproveBody`](#schema-agreementapprovebody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for approve the current version for a party. | `application/json` [`AgreementApprovalsOut`](#schema-agreementapprovalsout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/breaches` {#list-agreement-breaches-v1-tenants-tenant-slug-agreements-agreement-id-breaches-get}

**List an agreement's breaches**

The breaches reported against the agreement's clauses, newest report first. `state=open` keeps the ones that still make the agreement violated, `state=resolved` the closed ones. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `list_agreement_breaches_v1_tenants__tenant_slug__agreements__agreement_id__breaches_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `state` | query | enum `"open"`, `"resolved"` or null | no | Keep only open or only resolved breaches. |
| `limit` | query | integer | no | Page size. |
| `cursor` | query | string or null | no | The previous page's `next_cursor`. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list an agreement's breaches. | `application/json` [`AgreementBreachPage`](#schema-agreementbreachpage) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/agreements/{agreement_id}/breaches` {#report-agreement-breach-v1-tenants-tenant-slug-agreements-agreement-id-breaches-post}

**Report a breach of a clause**

Record that one clause of the agreement was breached: `term_id` names the clause (a term's `id` — `422 unknown_term` otherwise), `observed` what was measured, `note` what happened and `occurred_at` when (now when left out; `422 occurred_in_future` for a later time). Apiome does not measure SLAs itself, so this is how a person or a monitoring tool flags a violation.

Only an agreement in effect takes a breach (`active`, `partially_active` or `violated`; otherwise `409 agreement_not_in_effect`). The breach is open until it is resolved, and an `active` agreement becomes `violated` in the same call (`moved: violate`, logged as a `violate` event). Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `report_agreement_breach_v1_tenants__tenant_slug__agreements__agreement_id__breaches_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for report a breach of a clause.

- `application/json` — [`AgreementBreachBody`](#schema-agreementbreachbody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 201 | Successful response for report a breach of a clause. | `application/json` [`AgreementBreachChangeOut`](#schema-agreementbreachchangeout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/agreements/{agreement_id}/breaches/{breach_id}/resolve` {#resolve-agreement-breach-v1-tenants-tenant-slug-agreements-agreement-id-breaches-breach-id-resolve-post}

**Resolve a breach**

Close an open breach, with an optional `note` saying what resolved it. A breach is resolved once (`409 breach_already_resolved`); `404 agreement_breach_not_found` when the agreement has no such breach. When it was the agreement's last open breach, a `violated` agreement becomes `active` again in the same call (`moved: restore`, logged as a `restore` event). A breach of an agreement that has since expired or been terminated can still be resolved; the status then stays as it is. Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `resolve_agreement_breach_v1_tenants__tenant_slug__agreements__agreement_id__breaches__breach_id__resolve_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `breach_id` | path | string | yes | The breach's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (optional)

Request body for resolve a breach.

- `application/json` — [`AgreementBreachResolveBody`](#schema-agreementbreachresolvebody) or null

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for resolve a breach. | `application/json` [`AgreementBreachChangeOut`](#schema-agreementbreachchangeout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/comments` {#list-agreement-comments-v1-tenants-tenant-slug-agreements-agreement-id-comments-get}

**List an agreement's negotiation comments**

The discussion of an agreement, oldest first. A comment is on one clause (`term_id`) or on the agreement as a whole; a reply names the comment that opened its thread in `parent_id`. `term_id` keeps one clause's comments. Comments are never edited or deleted, and stay readable after the agreement leaves review. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `list_agreement_comments_v1_tenants__tenant_slug__agreements__agreement_id__comments_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `term_id` | query | string or null | no | Only the comments on the clause with this id. |
| `limit` | query | integer | no | Page size. |
| `cursor` | query | string or null | no | The previous page's `next_cursor`. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list an agreement's negotiation comments. | `application/json` [`AgreementCommentPage`](#schema-agreementcommentpage) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/agreements/{agreement_id}/comments` {#create-agreement-comment-v1-tenants-tenant-slug-agreements-agreement-id-comments-post}

**Comment on an agreement in review**

Add a comment on one clause (`term_id`, a term's `id` in the current version — `422 unknown_term` otherwise) or on the agreement as a whole, or answer a comment (`parent_id`: the comment that opened the thread; `422 reply_to_reply` for a reply). Only an agreement in review is commented on (`409 agreement_not_in_review`). The other participants are emailed when the installation sends email. Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `create_agreement_comment_v1_tenants__tenant_slug__agreements__agreement_id__comments_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for comment on an agreement in review.

- `application/json` — [`AgreementCommentBody`](#schema-agreementcommentbody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 201 | Successful response for comment on an agreement in review. | `application/json` [`AgreementCommentOut`](#schema-agreementcommentout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/consent` {#list-agreement-consent-v1-tenants-tenant-slug-agreements-agreement-id-consent-get}

**List an agreement's consent grants**

The consent grants recorded for the agreement's shared classes, newest first, each with its status: `active`, `revoked` or `expired` (an active grant past its `expires_at` already reads `expired`; the lifecycle engine appends its `expired` entry within the hour). `status` keeps one status, `class_schema_id` one shared class. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `list_agreement_consent_v1_tenants__tenant_slug__agreements__agreement_id__consent_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `status` | query | enum `"active"`, `"revoked"`, `"expired"` or null | no | Keep only grants of this status. |
| `class_schema_id` | query | string or null | no | Keep only grants for this class. |
| `limit` | query | integer | no | Page size. |
| `cursor` | query | string or null | no | The previous page's `next_cursor`. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list an agreement's consent grants. | `application/json` [`ConsentGrantPage`](#schema-consentgrantpage) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/agreements/{agreement_id}/consent` {#record-agreement-consent-v1-tenants-tenant-slug-agreements-agreement-id-consent-post}

**Record consent**

Record one consent grant for a class the agreement shares: `class_schema_id` names an element of its data sharing (`422 unknown_shared_class` otherwise), `granting_party` and `granting_party_kind` (`organization` or `data_subject`) who granted it, `collection_method` how (`explicit_opt_in`, `implied`, `contractual_obligation`), `granted_at` when (now when left out; `422 granted_in_future`), `expires_at` until when (`422 expiry_before_grant` when not after the grant) and `evidence_urls` up to 10 links to a signed form or a confirming email. Only an agreement in review or in effect takes consent (`409 agreement_not_open_for_consent`). The log is append-only: the grant is never edited. Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `record_agreement_consent_v1_tenants__tenant_slug__agreements__agreement_id__consent_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for record consent.

- `application/json` — [`ConsentGrantBody`](#schema-consentgrantbody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 201 | Successful response for record consent. | `application/json` [`ConsentGrantDetailOut`](#schema-consentgrantdetailout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/consent/export` {#export-agreement-consent-v1-tenants-tenant-slug-agreements-agreement-id-consent-export-get}

**Export an agreement's consent audit trail**

Every entry of the agreement's consent log, oldest first, as a download for compliance reporting: `format=csv` (default; columns `entry_id`, `grant_id`, `status`, `recorded_at`, `recorded_by`, `project_slug`, `version_label`, `class_name`, `class_schema_id`, `granting_party`, `granting_party_kind`, `granting_party_reference`, `collection_method`, `granted_at`, `expires_at`, `evidence_urls`, `note`; evidence URLs joined by `;`) or `format=json` (`format: apiome.agreement-consent-log/v1`, the agreement and `entries`). Each entry repeats what its grant covered, so a revocation or an expiry reads on its own. At most 50,000 entries: a longer log is cut (`X-Apiome-Truncated: true`, `truncated` in JSON). Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `export_agreement_consent_v1_tenants__tenant_slug__agreements__agreement_id__consent_export_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `format` | query | enum `"csv"`, `"json"` | no | `csv` or `json`. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for export an agreement's consent audit trail. | `text/csv` string; `application/json` object |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/consent/status` {#read-agreement-consent-status-v1-tenants-tenant-slug-agreements-agreement-id-consent-status-get}

**Read an agreement's consent status**

How consent stands: per class the agreement's data sharing names, whether it has an active grant, how many, how many expire within 30 days and the soonest expiry; for the agreement, `all_consented`, `partial`, `missing` or `no_data_sharing`. `accepts_consent` says whether new consent can be recorded. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `read_agreement_consent_status_v1_tenants__tenant_slug__agreements__agreement_id__consent_status_get`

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
| 200 | Successful response for read an agreement's consent status. | `application/json` [`ConsentStatusOut`](#schema-consentstatusout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/consent/{grant_id}` {#read-agreement-consent-v1-tenants-tenant-slug-agreements-agreement-id-consent-grant-id-get}

**Read a consent grant**

One consent grant with every entry of its log, oldest first: the grant and, once it has ended, the `revoked` or `expired` entry with its reason. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `read_agreement_consent_v1_tenants__tenant_slug__agreements__agreement_id__consent__grant_id__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `grant_id` | path | string | yes | The consent grant's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for read a consent grant. | `application/json` [`ConsentGrantDetailOut`](#schema-consentgrantdetailout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/agreements/{agreement_id}/consent/{grant_id}/confirm-deletion` {#confirm-agreement-recall-deletion-v1-tenants-tenant-slug-agreements-agreement-id-consent-grant-id-confirm-deletion-post}

**Confirm the deletion of recalled data**

Record that a consumer party deleted or returned the data a revoked consent grant covered: `party` names one of the agreement's `consumer` parties (`422 unknown_consumer_party` otherwise), with an optional `note` and `evidence_url` (`http`/`https`). It completes the grant's recall notice — and acknowledges it too when nobody had. A grant with no recall notice answers `404 agreement_recall_notice_not_found`; a deletion is confirmed once (`409 recall_already_completed`). A confirmation after the deadline is kept as `late`; a breach the escalation opened stays open until it is resolved. Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `confirm_agreement_recall_deletion_v1_tenants__tenant_slug__agreements__agreement_id__consent__grant_id__confirm_deletion_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `grant_id` | path | string | yes | The revoked consent grant's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for confirm the deletion of recalled data.

- `application/json` — [`RecallDeletionBody`](#schema-recalldeletionbody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for confirm the deletion of recalled data. | `application/json` [`RecallNoticeOut`](#schema-recallnoticeout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/agreements/{agreement_id}/consent/{grant_id}/revoke` {#revoke-agreement-consent-v1-tenants-tenant-slug-agreements-agreement-id-consent-grant-id-revoke-post}

**Revoke consent**

Revoke an active consent grant, with a mandatory `reason`: a `revoked` entry (who, when, why) is appended to the log and the grant reads `revoked` from then on. Consent can be revoked whatever the agreement's status. The revocation sets off the cascade (CAG-2.5): a data recall notice tells the consumer parties to delete or return the data by a compliance deadline (`recall_deadline_days`, default 30, 1–365; the participants are emailed); the shared class is suspended when no active grant is left for it; and an agreement in effect moves to `partially_active` — or to `terminated` when every shared class is suspended and it has no clause. A grant that has already been revoked or has expired answers `409 consent_not_active`. Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `revoke_agreement_consent_v1_tenants__tenant_slug__agreements__agreement_id__consent__grant_id__revoke_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `grant_id` | path | string | yes | The consent grant's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for revoke consent.

- `application/json` — [`ConsentRevokeBody`](#schema-consentrevokebody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for revoke consent. | `application/json` [`ConsentRevocationOut`](#schema-consentrevocationout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/data-sharing` {#read-agreement-data-sharing-v1-tenants-tenant-slug-agreements-agreement-id-data-sharing-get}

**Read an agreement's data sharing**

The schema classes the agreement shares, in order: per class the included properties, the access level (`read`, `write`, `aggregate_only`) and the handling requirements (`encryption_at_rest`, `no_export`, `retention_days`), with every property the class schema declares. An element whose project version was deleted keeps its address and reads `available: false`; `unknown_properties` lists included properties a re-published schema no longer declares. An agreement that shares nothing answers an empty `elements`. `ETag` is the agreement's current version. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `read_agreement_data_sharing_v1_tenants__tenant_slug__agreements__agreement_id__data_sharing_get`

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
| 200 | Successful response for read an agreement's data sharing. | `application/json` [`DataSharingOut`](#schema-datasharingout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PUT /v1/tenants/{tenant_slug}/agreements/{agreement_id}/data-sharing` {#replace-agreement-data-sharing-v1-tenants-tenant-slug-agreements-agreement-id-data-sharing-put}

**Replace an agreement's data sharing**

Replace the whole definition of a draft agreement; an empty `elements` removes it. Each element names a `class_schema_id` from `GET …/agreements/shareable-schemas` (`422 unknown_class_schema` with `ids` for one that is not a captured schema of this workspace), at least one of its properties (`422 unknown_properties` with `class_schema_id` and `names`), an `access_level`, optional `handling_requirements` and optional daily `usage_limits` (CAG-2.4); a class is shared once. Only a draft's data sharing changes (`409 agreement_not_a_draft`). A change writes the agreement's next version — whose snapshot and content hash carry the definition — and an `update` event; sending the definition it already has writes nothing (`changed: false`). With `If-Match: "v<n>"` the change is `412` when the agreement is no longer at version n. Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `replace_agreement_data_sharing_v1_tenants__tenant_slug__agreements__agreement_id__data_sharing_put`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `If-Match` | header | string or null | no | ETag of the resource version being updated (optimistic concurrency). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for replace an agreement's data sharing.

- `application/json` — [`DataSharingBody`](#schema-datasharingbody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for replace an agreement's data sharing. | `application/json` [`DataSharingChangeOut`](#schema-datasharingchangeout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/agreements/{agreement_id}/data-sharing` {#define-agreement-data-sharing-v1-tenants-tenant-slug-agreements-agreement-id-data-sharing-post}

**Define an agreement's data sharing**

Name the schema classes a draft agreement shares, with at least one element (`422 no_elements`). `409 data_sharing_exists` when it already shares a schema: change it with `PUT`. Each element names a `class_schema_id` from `GET …/agreements/shareable-schemas` (`422 unknown_class_schema` with `ids` for one that is not a captured schema of this workspace), at least one of its properties (`422 unknown_properties` with `class_schema_id` and `names`), an `access_level`, optional `handling_requirements` and optional daily `usage_limits` (CAG-2.4); a class is shared once. Only a draft's data sharing changes (`409 agreement_not_a_draft`). A change writes the agreement's next version — whose snapshot and content hash carry the definition — and an `update` event; sending the definition it already has writes nothing (`changed: false`). With `If-Match: "v<n>"` the change is `412` when the agreement is no longer at version n. Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `define_agreement_data_sharing_v1_tenants__tenant_slug__agreements__agreement_id__data_sharing_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `If-Match` | header | string or null | no | ETag of the resource version being updated (optimistic concurrency). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for define an agreement's data sharing.

- `application/json` — [`DataSharingBody`](#schema-datasharingbody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 201 | Successful response for define an agreement's data sharing. | `application/json` [`DataSharingChangeOut`](#schema-datasharingchangeout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/data-sharing/spec` {#export-agreement-data-sharing-spec-v1-tenants-tenant-slug-agreements-agreement-id-data-sharing-spec-get}

**Export an agreement's data-sharing spec**

The machine-readable data-sharing spec (`format: apiome.agreement-data-sharing/v1`) as a JSON download, for a gateway, a data catalog or a review to enforce: `enabled` (the sharing is in force only while the agreement is in effect; `disabled_reason` says why not: `not_in_effect`, `expired` or `terminated`), the agreement (id, title, status, version, the version's `content_hash`, parties, dates) and per shared class its address, JSON Schema `$id`, included properties with their types, access level, handling requirements, daily `usage_limits` and `suspended` (a consent revocation took the class's last consent, CAG-2.5: stop sharing it). Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `export_agreement_data_sharing_spec_v1_tenants__tenant_slug__agreements__agreement_id__data_sharing_spec_get`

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
| 200 | Successful response for export an agreement's data-sharing spec. | `application/json` object |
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

## `POST /v1/tenants/{tenant_slug}/agreements/{agreement_id}/opt-out-renewal` {#opt-out-agreement-renewal-v1-tenants-tenant-slug-agreements-agreement-id-opt-out-renewal-post}

**Opt out of an agreement's auto-renewal**

Record that a provider or consumer (`party`, a name from the agreement's parties) does not want the agreement renewed; it then ends on its end date. Open while a scheduled auto-renewal's window lasts (through `opt_out_until`; `409 opt_out_window_closed` after), and before one is scheduled for an agreement in effect set to `auto` (the opt-out holds for the current end date). Otherwise `409 not_auto_renewing`; a second opt-out for the same end date `409 already_opted_out`; an observer or an unknown name `422 party_cannot_opt_out`. The agreement's participants are emailed. Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `opt_out_agreement_renewal_v1_tenants__tenant_slug__agreements__agreement_id__opt_out_renewal_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for opt out of an agreement's auto-renewal.

- `application/json` — [`RenewalOptOutBody`](#schema-renewaloptoutbody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for opt out of an agreement's auto-renewal. | `application/json` [`RenewalStateOut`](#schema-renewalstateout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/agreements/{agreement_id}/propose` {#propose-agreement-revision-v1-tenants-tenant-slug-agreements-agreement-id-propose-post}

**Propose changes to an agreement in review**

Propose a revision: send the fields to change, as for `PATCH` (`terms` is the whole new list), and an optional `summary`. The merged content is checked as a whole and written as the next version with a `propose` event. Approvals name the version they are for, so the new version has none: every required party approves again. A proposal that changes nothing is `422 no_changes`; only an agreement in review takes one (`409 agreement_not_in_review`). With `If-Match: "v<n>"` the proposal is `412` when the agreement is no longer at version n. The other participants are emailed when the installation sends email. Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `propose_agreement_revision_v1_tenants__tenant_slug__agreements__agreement_id__propose_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `If-Match` | header | string or null | no | ETag of the resource version being updated (optimistic concurrency). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for propose changes to an agreement in review.

- `application/json` — [`AgreementProposeBody`](#schema-agreementproposebody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for propose changes to an agreement in review. | `application/json` [`AgreementOut`](#schema-agreementout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/recall-notices` {#list-agreement-recall-notices-v1-tenants-tenant-slug-agreements-agreement-id-recall-notices-get}

**List an agreement's data recall notices**

The data recall notices consent revocations sent, newest first, each with its `status`: `pending`, `acknowledged`, `completed` (the deletion is confirmed; `late` when after the deadline) or `overdue`. `state` keeps `open` notices (the default: deletion not confirmed yet), `overdue` ones, `completed` ones or `all`. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `list_agreement_recall_notices_v1_tenants__tenant_slug__agreements__agreement_id__recall_notices_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `state` | query | enum `"open"`, `"overdue"`, `"completed"`, `"all"` | no | Which notices to keep. |
| `limit` | query | integer | no | Page size. |
| `cursor` | query | string or null | no | The previous page's `next_cursor`. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list an agreement's data recall notices. | `application/json` [`RecallNoticePage`](#schema-recallnoticepage) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/recall-notices/{notice_id}` {#read-agreement-recall-notice-v1-tenants-tenant-slug-agreements-agreement-id-recall-notices-notice-id-get}

**Read a data recall notice**

One data recall notice with its acknowledgement, deletion confirmation and escalation. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `read_agreement_recall_notice_v1_tenants__tenant_slug__agreements__agreement_id__recall_notices__notice_id__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `notice_id` | path | string | yes | The recall notice's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for read a data recall notice. | `application/json` [`RecallNoticeOut`](#schema-recallnoticeout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/agreements/{agreement_id}/recall-notices/{notice_id}/acknowledge` {#acknowledge-agreement-recall-v1-tenants-tenant-slug-agreements-agreement-id-recall-notices-notice-id-acknowledge-post}

**Acknowledge a data recall notice**

Record that a consumer party received the recall: `party` names one of the agreement's `consumer` parties (`422 unknown_consumer_party` otherwise), with an optional `note`. A notice is acknowledged once (`409 recall_already_acknowledged`). Acknowledging does not stop the escalation: only confirming the deletion before the deadline does (`POST …/consent/{grant_id}/confirm-deletion`). Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `acknowledge_agreement_recall_v1_tenants__tenant_slug__agreements__agreement_id__recall_notices__notice_id__acknowledge_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `notice_id` | path | string | yes | The recall notice's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for acknowledge a data recall notice.

- `application/json` — [`RecallAcknowledgeBody`](#schema-recallacknowledgebody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for acknowledge a data recall notice. | `application/json` [`RecallNoticeOut`](#schema-recallnoticeout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/agreements/{agreement_id}/renew` {#renew-agreement-v1-tenants-tenant-slug-agreements-agreement-id-renew-post}

**Renew an agreement manually**

Copy the agreement into a successor draft for the next period — title, description, parties, terms (with their ids), legal text and data sharing, the dates moved on by one period of the same length — and record a `pending` renewal. The draft is negotiated and signed like any agreement; when it is activated the renewal is `renewed`, and the original stays in effect until its own end date. Only an agreement in effect or expired can be renewed (`409 agreement_not_renewable`); one renewal at a time (`409 renewal_in_progress`, with `renewal_id`). Deleting the draft deletes the pending renewal. Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `renew_agreement_v1_tenants__tenant_slug__agreements__agreement_id__renew_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (optional)

Request body for renew an agreement manually.

- `application/json` — [`RenewalRequestBody`](#schema-renewalrequestbody) or null

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 201 | Successful response for renew an agreement manually. | `application/json` [`RenewalStartedOut`](#schema-renewalstartedout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/renewal-config` {#read-agreement-renewal-v1-tenants-tenant-slug-agreements-agreement-id-renewal-config-get}

**Read an agreement's renewal settings**

How the agreement renews (`mode`, `notice_days`, `decision_days`; the defaults — `manual`, 90/60/30/7, 30 — until somebody saves them), its dates, the `decision_deadline`, the `next_period` a renewal covers, the renewal in progress (`current`), the renewal done or opt-out of the current end date (`decided`), the renewal it is the successor of (`renewed_from`) and which actions are open now. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `read_agreement_renewal_v1_tenants__tenant_slug__agreements__agreement_id__renewal_config_get`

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
| 200 | Successful response for read an agreement's renewal settings. | `application/json` [`RenewalStateOut`](#schema-renewalstateout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PUT /v1/tenants/{tenant_slug}/agreements/{agreement_id}/renewal-config` {#set-agreement-renewal-config-v1-tenants-tenant-slug-agreements-agreement-id-renewal-config-put}

**Set an agreement's renewal settings**

Set how the agreement renews. `mode`: `manual` (renewed with `POST …/renew`) or `auto` (the lifecycle engine schedules the renewal at the decision deadline, the parties have 14 days to opt out, then the agreement's next version carries identical terms for the next period). `notice_days`: 1 to 6 lead times (1–365 days) of the renewal emails; `decision_days`: when the decision is due (at least 14 for `auto`). `auto` needs both dates (`409 renewal_needs_dates`) and, unless a renewal is already scheduled, at least 14 days before the end (`409 opt_out_window_too_short`). Switching to `manual` cancels a scheduled auto-renewal. An expired or terminated agreement answers `409 agreement_ended`. Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `set_agreement_renewal_config_v1_tenants__tenant_slug__agreements__agreement_id__renewal_config_put`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for set an agreement's renewal settings.

- `application/json` — [`RenewalConfigBody`](#schema-renewalconfigbody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for set an agreement's renewal settings. | `application/json` [`RenewalStateOut`](#schema-renewalstateout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/renewals` {#list-agreement-renewals-v1-tenants-tenant-slug-agreements-agreement-id-renewals-get}

**List an agreement's renewals**

The agreement's renewal history, newest first: its auto-renewals (scheduled, renewed, opted out or cancelled) and manual renewals with their successor agreements, plus the renewal it is itself the successor of — so a chain of renewals can be followed both ways. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `list_agreement_renewals_v1_tenants__tenant_slug__agreements__agreement_id__renewals_get`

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
| 200 | Successful response for list an agreement's renewals. | `application/json` [`RenewalPage`](#schema-renewalpage) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/agreements/{agreement_id}/sign` {#sign-workspace-agreement-v1-tenants-tenant-slug-agreements-agreement-id-sign-post}

**Sign the current version for a party**

Record a party's signature of the agreement's current version: click-to-sign consent, not a cryptographic signature. A signed-in workspace member who may edit agreements signs on the party's behalf, with their name and title; the signature keeps who signed, when, from which address, and the acknowledgment text. `acknowledged` must be `true` (`422`). Send the `version` you read: the call is `412` when a proposal has moved the agreement on.

An agreement is signed while it is in review (`409 agreement_not_in_review`) and once every required party has approved the current version (`409 approvals_incomplete`, with the parties still `missing`). Only a provider or a consumer signs (`422 party_does_not_sign` for an observer, `422 unknown_party` for a name the agreement does not have), once per version (`409 already_signed`). Signatures are never changed or deleted.

When the last required party signs, the agreement becomes `active` in the same call and its signed PDF is stored (`signed_document`). Requires `agreements:edit`. API keys cannot sign (`403 signature_needs_user`).

Operation id: `sign_workspace_agreement_v1_tenants__tenant_slug__agreements__agreement_id__sign_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for sign the current version for a party.

- `application/json` — [`AgreementSignBody`](#schema-agreementsignbody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for sign the current version for a party. | `application/json` [`AgreementSignaturesOut`](#schema-agreementsignaturesout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/signatures` {#read-agreement-signatures-v1-tenants-tenant-slug-agreements-agreement-id-signatures-get}

**Read an agreement's signatures**

The signing checklist: one row per party saying whether it has signed the current version and who signed — and `signatures`, every signature recorded, with the signer, the time, the address and the acknowledgment text. `can_sign` is true while the agreement is in review and its current version is approved; `complete` when every required party (each provider and consumer) has signed, which is what activates the agreement. `signed_document` describes the stored PDF once there is one. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `read_agreement_signatures_v1_tenants__tenant_slug__agreements__agreement_id__signatures_get`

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
| 200 | Successful response for read an agreement's signatures. | `application/json` [`AgreementSignaturesOut`](#schema-agreementsignaturesout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/signed-document` {#download-agreement-signed-document-v1-tenants-tenant-slug-agreements-agreement-id-signed-document-get}

**Download an agreement's signed PDF**

The PDF stored when the last required party signed: the signed version's parties, dates, service levels and legal text, then one signature block per party (signer, time, address, acknowledgment). The bytes never change; `X-Content-SHA256` carries their SHA-256, the `sha256` of `GET …/signatures`. `404 signed_document_not_found` for an agreement that signatures have not activated. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `download_agreement_signed_document_v1_tenants__tenant_slug__agreements__agreement_id__signed_document_get`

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
| 200 | The signed agreement as a PDF. | `application/pdf` any |
| 404 | No such agreement, or it has no signed document. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/agreements/{agreement_id}/submit` {#submit-workspace-agreement-v1-tenants-tenant-slug-agreements-agreement-id-submit-post}

**Submit an agreement for review**

Move a draft to `in_review`, where its parties negotiate it: comment on clauses, propose changes and approve (`…/comments`, `…/propose`, `…/approve`). Any other status is `409 invalid_transition`. An optional `reason` is kept on the event. The agreement's participants are emailed an approval request when the installation sends email. Requires `agreements:edit`; API keys need `agreements:write`.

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

Move an active or partially active agreement to `terminated`. Any other status is `409 invalid_transition`. Requires `agreements:edit`; API keys need `agreements:write`.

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

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/usage` {#read-agreement-usage-v1-tenants-tenant-slug-agreements-agreement-id-usage-get}

**Read an agreement's data usage**

Daily use of each class the agreement shares, per access type (`read`, `write`, `export`), against the daily limits its data sharing sets: every day of the range with the totals, the busiest day and the worst level per type. A type the class does not permit has a limit of `0`; one without a limit is `null` and always green. Levels: `green` below 80 % of a limit, `yellow` from 80 %, `red` from 100 %. The range covers at most 366 days (`422 invalid_range`). Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `read_agreement_usage_v1_tenants__tenant_slug__agreements__agreement_id__usage_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `from` | query | string (date) or null | no | The first UTC day; 30 days before `to` by default. |
| `to` | query | string (date) or null | no | The last UTC day; today by default. |
| `class_schema_id` | query | string or null | no | Keep only this shared class. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for read an agreement's data usage. | `application/json` [`AgreementUsageSummaryOut`](#schema-agreementusagesummaryout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/usage/compliance` {#read-agreement-usage-compliance-v1-tenants-tenant-slug-agreements-agreement-id-usage-compliance-get}

**Read an agreement's usage compliance**

Whether the reported use keeps within the data sharing: `green` (within limits), `yellow` (a day reached 80 % of a limit) or `red` (a day reached 100 %, or used an access type the class does not permit) — the worst of the range, and today's. Each deviation is one day, class and access type at yellow or red, newest first (at most 500, `truncated`). `open_usage_breaches` counts the open breaches of the data-sharing clause. The range covers at most 366 days (`422 invalid_range`). Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `read_agreement_usage_compliance_v1_tenants__tenant_slug__agreements__agreement_id__usage_compliance_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `from` | query | string (date) or null | no | The first UTC day; 30 days before `to` by default. |
| `to` | query | string (date) or null | no | The last UTC day; today by default. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for read an agreement's usage compliance. | `application/json` [`AgreementUsageComplianceOut`](#schema-agreementusagecomplianceout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/tenants/{tenant_slug}/agreements/{agreement_id}/usage/events` {#report-agreement-usage-v1-tenants-tenant-slug-agreements-agreement-id-usage-events-post}

**Report data access events**

Report 1 to 500 accesses to the agreement's shared data — the integration point for a gateway or the provider's service. Each event names a `class_schema_id` the agreement's data sharing shares (`422 unknown_shared_class` with `ids`), the `access_type` (`read`, `write`, `export`), the accessing `party`, a `quantity` of records or calls (default 1), `occurred_at` (now when left out; `422 occurred_in_future`), an optional `detail` and an optional `external_id`: an event reported again with the same id counts once (`duplicates`). Only an agreement in effect takes reports (`409 agreement_not_in_effect`). The days the events touch are checked at once: the first time a day's use of a class and access type reaches 80 % of its daily limit the participants are emailed a warning; reaching 100 % — or any use of a type the class does not permit — emails them and opens a breach of the data-sharing clause (`term_id` `data-sharing/<class_schema_id>`, unless one is open for the class), which makes an active agreement `violated`. Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `report_agreement_usage_v1_tenants__tenant_slug__agreements__agreement_id__usage_events_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for report data access events.

- `application/json` — [`AgreementUsageEventsBody`](#schema-agreementusageeventsbody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 201 | Successful response for report data access events. | `application/json` [`AgreementUsageReportOut`](#schema-agreementusagereportout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/usage/logs` {#list-agreement-usage-logs-v1-tenants-tenant-slug-agreements-agreement-id-usage-logs-get}

**List an agreement's data access log**

The reported access events, newest first: class, access type, accessing party, quantity, what was called and when. `from` / `to` keep a range of UTC days, `access_type` one type, `party` one accessing party (any case) and `class_schema_id` one class. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `list_agreement_usage_logs_v1_tenants__tenant_slug__agreements__agreement_id__usage_logs_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `from` | query | string (date) or null | no | Keep events on or after this UTC day. |
| `to` | query | string (date) or null | no | Keep events on or before this UTC day. |
| `access_type` | query | enum `"read"`, `"write"`, `"export"` or null | no | Keep only this access type. |
| `party` | query | string or null | no | Keep only this accessing party. |
| `class_schema_id` | query | string or null | no | Keep only this class. |
| `limit` | query | integer | no | Page size. |
| `cursor` | query | string or null | no | The previous page's `next_cursor`. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list an agreement's data access log. | `application/json` [`AgreementUsageEventPage`](#schema-agreementusageeventpage) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/tenants/{tenant_slug}/agreements/{agreement_id}/usage/settings` {#read-agreement-usage-settings-v1-tenants-tenant-slug-agreements-agreement-id-usage-settings-get}

**Read an agreement's usage retention**

How long the agreement's access log is kept after it expires or is terminated (`archive_days`, default 365), and — once it has ended — the last day it is kept (`retained_until`). The lifecycle engine deletes the log and its alerts after that. Requires `agreements:view`; API keys need `agreements:read`.

Operation id: `read_agreement_usage_settings_v1_tenants__tenant_slug__agreements__agreement_id__usage_settings_get`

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
| 200 | Successful response for read an agreement's usage retention. | `application/json` [`AgreementUsageSettingsOut`](#schema-agreementusagesettingsout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `PUT /v1/tenants/{tenant_slug}/agreements/{agreement_id}/usage/settings` {#set-agreement-usage-settings-v1-tenants-tenant-slug-agreements-agreement-id-usage-settings-put}

**Set an agreement's usage retention**

Set how many days the agreement's access log is kept after it expires or is terminated (`archive_days`, 0 to 3650). Works at any status; shortening it on an agreement that has ended lets the next lifecycle pass delete the log. Requires `agreements:edit`; API keys need `agreements:write`.

Operation id: `set_agreement_usage_settings_v1_tenants__tenant_slug__agreements__agreement_id__usage_settings_put`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `agreement_id` | path | string | yes | The agreement's id. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for set an agreement's usage retention.

- `application/json` — [`AgreementUsageSettingsBody`](#schema-agreementusagesettingsbody)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for set an agreement's usage retention. | `application/json` [`AgreementUsageSettingsOut`](#schema-agreementusagesettingsout) |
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

### `AgreementApprovalsOut` {#schema-agreementapprovalsout}

An agreement's approval state.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `status` | enum `"draft"`, `"in_review"`, `"active"`, `"expired"`, `"terminated"`, `"violated"`, … | yes | Status. |
| `version` | integer | yes | The agreement's current version — the one the checklist is about. |
| `complete` | boolean | yes | Whether every required party has approved the current version. |
| `missing` | array of string | yes | The required parties that have not approved the current version. |
| `parties` | array of `AgreementPartyApprovalOut` | yes | The checklist, in the agreement's party order. |
| `history` | array of `AgreementApprovalOut` | yes | Every approval recorded, newest version first (the newest 1,000). |

### `AgreementApproveBody` {#schema-agreementapprovebody}

The body of ``POST …/agreements/{id}/approve``.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `party` | string | yes | The name of the party the approval is for: a provider or a consumer of the agreement. |
| `version` | integer or null | no | The version being approved. When it is no longer the current one the call is `412`, so nobody approves terms they have not read. |
| `note` | string or null | no | A note kept with the approval. |

### `AgreementBreachBody` {#schema-agreementbreachbody}

The body of ``POST …/agreements/{id}/breaches``: a breach of one clause.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `term_id` | string | yes | The `id` of the breached clause in the agreement's `terms`. |
| `observed` | number or null | no | What was measured, in the unit of the clause's target (percent, milliseconds, requests, days). |
| `note` | string or null | no | What happened, in words. |
| `occurred_at` | string (date-time) or null | no | When the breach happened; now when left out. Not in the future. |

### `AgreementBreachChangeOut` {#schema-agreementbreachchangeout}

A breach after it was reported or resolved, with what that did to the agreement.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | string | yes | Stable resource identifier. |
| `term_id` | string | yes | The `id` of the breached clause in the agreement's `terms`. |
| `observed` | number or null | no | What was measured, in the unit of the clause's target. |
| `note` | string or null | no | Note. |
| `occurred_at` | string (date-time) | yes | When the breach happened. |
| `reported_by` | string or null | no | Reported By. |
| `reported_at` | string (date-time) | yes | Reported At timestamp (ISO 8601). |
| `open` | boolean | yes | Whether the breach is still open. An open breach keeps the agreement violated. |
| `resolved_at` | string (date-time) or null | no | Resolved At timestamp (ISO 8601). |
| `resolved_by` | string or null | no | Resolved By. |
| `resolution` | string or null | no | What resolved the breach, in words. |
| `agreement_status` | enum `"draft"`, `"in_review"`, `"active"`, `"expired"`, `"terminated"`, `"violated"`, … | yes | The agreement's status after the call. |
| `moved` | enum `"violate"`, `"restore"` or null | no | The status move the call made: `violate` (`active` or `partially_active` → `violated`), `restore` (`violated` → `active`, or `partially_active` while a shared class is still suspended, CAG-2.5) or `null` when the status did not change. |

### `AgreementBreachPage` {#schema-agreementbreachpage}

One page of an agreement's breaches, newest report first.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `items` | array of `AgreementBreachOut` | yes | Items. |
| `next_cursor` | string or null | no | Send as `cursor` for the next page. |

### `AgreementBreachResolveBody` {#schema-agreementbreachresolvebody}

The optional body of ``POST …/breaches/{breach_id}/resolve``.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `note` | string or null | no | What resolved the breach, in words. |

### `AgreementCommentBody` {#schema-agreementcommentbody}

The body of ``POST …/agreements/{id}/comments``.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `body` | string | yes | The comment, as plain text. |
| `term_id` | string or null | no | The `id` of the clause the comment is on; leave out to comment on the agreement as a whole. |
| `parent_id` | string or null | no | The comment this one answers (the one that opened the thread). A reply is on its thread's clause. |

### `AgreementCommentOut` {#schema-agreementcommentout}

One negotiation comment.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | string | yes | Stable resource identifier. |
| `term_id` | string or null | no | The `id` of the clause it is on; `null` for the agreement as a whole. |
| `parent_id` | string or null | no | The comment it answers; `null` for a comment that opens a thread. |
| `version` | integer | yes | The version the agreement was at when the comment was written. |
| `body` | string | yes | Body. |
| `author` | string or null | no | Author. |
| `created_at` | string (date-time) | yes | Creation timestamp (ISO 8601). |

### `AgreementCommentPage` {#schema-agreementcommentpage}

One page of an agreement's comments, oldest first.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `items` | array of [`AgreementCommentOut`](#schema-agreementcommentout) | yes | Items. |
| `next_cursor` | string or null | no | Send as `cursor` for the next page. |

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
| `legal_text` | string or null | no | The agreement's legal text in words; paragraphs are separated by a blank line. |

### `AgreementDashboardOut` {#schema-agreementdashboardout}

The counts of the agreements dashboard.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `total` | integer | yes | Every agreement of the workspace, whatever its status. |
| `active` | integer | yes | Agreements whose status is `active`. |
| `expiring_this_month` | integer | yes | Agreements in effect whose end date is between today and the end of this calendar month. |
| `expiring_soon` | integer | yes | Agreements in effect whose end date is today or within the next 90 days (`view=expiring`). |
| `violations` | integer | yes | Agreements that are violated or have an open breach (`view=violations`). |
| `as_of` | string (date) | yes | The day (UTC) the counts are taken on. |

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

### `AgreementInstantiateBody` {#schema-agreementinstantiatebody}

The body of ``POST …/agreement-templates/{id}/instantiate``: a new draft from a template.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `variables` | map of string | no | A value for each placeholder, by name. Defaults fill the rest. |
| `title` | string or null | no | The draft's title instead of the template's. |
| `effective_start` | string (date) or null | no | The first day the agreement is in effect. |
| `effective_end` | string (date) or null | no | The last day it is in effect. |
| `renewal_date` | string (date) or null | no | When it is up for renewal. |

### `AgreementOut` {#schema-agreementout}

An agreement with its current content.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | string | yes | Stable resource identifier. |
| `title` | string | yes | Title. |
| `description` | string or null | no | Free-text description. |
| `status` | enum `"draft"`, `"in_review"`, `"active"`, `"expired"`, `"terminated"`, `"violated"`, … | yes | Status. |
| `parties` | array of `Party` | yes | Parties. |
| `terms` | array of `UptimeTerm` or `LatencyTerm` or `ErrorRateTerm` or `RateLimitTerm` or `DataRetentionTerm` | yes | Terms. |
| `effective_start` | string (date) or null | no | Effective Start. |
| `effective_end` | string (date) or null | no | Effective End. |
| `renewal_date` | string (date) or null | no | Renewal Date. |
| `legal_text` | string or null | no | The legal text in words (CAG-1.3). |
| `version` | integer | yes | The number of the current version. |
| `created_by` | string or null | no | Created By. |
| `updated_by` | string or null | no | Updated By. |
| `created_at` | string (date-time) | yes | Creation timestamp (ISO 8601). |
| `updated_at` | string (date-time) | yes | Last update timestamp (ISO 8601). |
| `open_breaches` | integer | no | How many reported breaches of its clauses are open (CAG-1.6). |
| `compliance_score` | integer or null | no | The share of the agreement's clauses without an open breach, as a whole percentage. `null` when the agreement is not in effect (`active`, `partially_active` or `violated`) or has no clause. |
| `health` | enum `"compliant"`, `"warning"`, `"violated"` or null | no | For an agreement in effect: `violated` (it has an open breach), `warning` (it ends within 90 days) or `compliant`. `null` for every other status. |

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
| `legal_text` | string or null | no | The legal text. |

### `AgreementProposeBody` {#schema-agreementproposebody}

The body of ``POST …/agreements/{id}/propose``: the fields to change, and why.

The fields are those of ``PATCH …/agreements/{id}``; only the ones sent change. ``terms`` is the
whole new list.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `title` | string or null | no | Title. |
| `description` | string or null | no | Free-text description. |
| `parties` | array of `Party` or null | no | Parties. |
| `terms` | array of `UptimeTerm` or `LatencyTerm` or `ErrorRateTerm` or `RateLimitTerm` or `DataRetentionTerm` or null | no | The whole new list. |
| `effective_start` | string (date) or null | no | Effective Start. |
| `effective_end` | string (date) or null | no | Effective End. |
| `renewal_date` | string (date) or null | no | Renewal Date. |
| `legal_text` | string or null | no | The legal text. |
| `summary` | string or null | no | What the proposal changes and why, kept on the `propose` event. |

### `AgreementSignBody` {#schema-agreementsignbody}

The body of ``POST …/agreements/{id}/sign``.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `party` | string | yes | The name of the party the signature is for: a provider or a consumer of the agreement. |
| `version` | integer | yes | The version being signed — the one the signer read. When it is no longer the current one the call is `412`, so nobody signs terms they have not read. |
| `signer_name` | string | yes | The signer's full name, as it appears in the signature block. |
| `signer_title` | string or null | no | The signer's title at the party, e.g. `VP Engineering`. |
| `acknowledged` | boolean | yes | Must be `true`: the signer ticked the legal acknowledgment (`acknowledgment_text` of `GET …/signatures`). Anything else is `422`. |

### `AgreementSignaturesOut` {#schema-agreementsignaturesout}

An agreement's signing state.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `status` | enum `"draft"`, `"in_review"`, `"active"`, `"expired"`, `"terminated"`, `"violated"`, … | yes | Status. |
| `version` | integer | yes | The agreement's current version — the one the checklist is about. |
| `can_sign` | boolean | yes | Whether a party can sign now: the agreement is in review and its current version is approved. |
| `approvals_missing` | array of string | yes | For an agreement in review, the required parties that have not approved the current version. |
| `complete` | boolean | yes | Whether every required party has signed the current version. |
| `missing` | array of string | yes | The required parties that have not signed the current version. |
| `parties` | array of `AgreementPartySignatureOut` | yes | The checklist, in the agreement's party order. |
| `signatures` | array of `AgreementSignatureOut` | yes | Every signature recorded, newest version first (the newest 1,000). |
| `acknowledgment_text` | string | yes | The legal acknowledgment a signer accepts with `acknowledged: true`. |
| `signed_document` | `AgreementSignedDocumentOut` or null | no | The stored signed PDF; `null` until the agreement is activated by its signatures. |

### `AgreementTemplateCreateBody` {#schema-agreementtemplatecreatebody}

The body of ``POST …/agreement-templates``: a custom template for this workspace.

Either ``source_agreement_id`` (**Save as template**: the agreement's content is copied) or the
content itself (``title``, ``parties``… as :class:`AgreementTemplateContent`), not both.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `name` | string | yes | The template's name, unique in the workspace. |
| `category` | enum `"api"`, `"data_sharing"`, `"data_processing"`, `"internal"`, `"partner"`, `"other"` | no | The kind of agreement it is for. |
| `summary` | string or null | no | What it is for, shown on its card. |
| `source_agreement_id` | string or null | no | Save this agreement of the workspace as a template. |
| `replace_party_names` | boolean | no | With `source_agreement_id`: turn each party's name into a placeholder (`{{provider_name}}`, `{{consumer_name}}`…) wherever it appears. |
| `content` | `AgreementTemplateContent` or null | no | The template's content, when it is not copied from an agreement. |

### `AgreementTemplateList` {#schema-agreementtemplatelist}

The templates a workspace sees: built-ins first, then its own, each by name (at most 500).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `items` | array of [`AgreementTemplateOut`](#schema-agreementtemplateout) | yes | Items. |

### `AgreementTemplateOut` {#schema-agreementtemplateout}

A template a draft agreement can be created from.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | string | yes | Stable resource identifier. |
| `builtin` | boolean | yes | A template every workspace has; it cannot be changed. |
| `name` | string | yes | Human-readable name. |
| `category` | enum `"api"`, `"data_sharing"`, `"data_processing"`, `"internal"`, `"partner"`, `"other"` | yes | Classification category for the primitive type. |
| `summary` | string or null | no | What the template is for. |
| `title` | string | yes | The title a draft starts with; may hold placeholders. |
| `description` | string or null | no | Free-text description. |
| `parties` | array of `Party` | yes | Parties. |
| `terms` | array of `UptimeTerm` or `LatencyTerm` or `ErrorRateTerm` or `RateLimitTerm` or `DataRetentionTerm` | yes | The pre-populated SLA clauses. |
| `legal_text` | string or null | no | The legal boilerplate; may hold placeholders. |
| `placeholders` | array of `AgreementTemplatePlaceholder` | yes | The variables filled when a draft is created. |
| `source_agreement_id` | string or null | no | The agreement it was saved from. |
| `created_by` | string or null | no | Created By. |
| `created_at` | string (date-time) | yes | Creation timestamp (ISO 8601). |
| `updated_at` | string (date-time) | yes | Last update timestamp (ISO 8601). |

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
| `legal_text` | string or null | no | The agreement's legal text in words; paragraphs are separated by a blank line. |

### `AgreementUsageComplianceOut` {#schema-agreementusagecomplianceout}

An agreement's usage compliance.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `agreement_id` | string | yes | Agreement ID. |
| `agreement_status` | enum `"draft"`, `"in_review"`, `"active"`, `"expired"`, `"terminated"`, `"violated"`, … | yes | Agreement Status. |
| `from` | string (date) | yes | From. |
| `to` | string (date) | yes | To. |
| `as_of` | string (date) | yes | As Of. |
| `status` | enum `"green"`, `"yellow"`, `"red"` | yes | `green` (within limits), `yellow` (approaching) or `red` (exceeded). |
| `today_status` | enum `"green"`, `"yellow"`, `"red"` | yes | Today's level. |
| `thresholds` | `AgreementUsageThresholds` | yes | Thresholds. |
| `counts` | `AgreementUsageCounts` | yes | Counts. |
| `open_usage_breaches` | integer | yes | Open breaches of the data-sharing clause. |
| `deviations` | array of `AgreementUsageDeviationOut` | yes | Newest first, at most 500. |
| `truncated` | boolean | yes | Truncated. |

### `AgreementUsageEventPage` {#schema-agreementusageeventpage}

One page of the access log, newest first.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `items` | array of `AgreementUsageEventOut` | yes | Items. |
| `next_cursor` | string or null | no | Send as `cursor` for the next page. |

### `AgreementUsageEventsBody` {#schema-agreementusageeventsbody}

The body of ``POST …/agreements/{id}/usage/events``: one batch of access events.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `events` | array of `AgreementUsageEventIn` | yes | The access events, 1 to 500. |

### `AgreementUsageReportOut` {#schema-agreementusagereportout}

What a usage report recorded.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `accepted` | integer | yes | Events recorded. |
| `duplicates` | integer | yes | Events skipped: their `external_id` was already reported. |
| `alerts` | array of `AgreementUsageAlertOut` | yes | Alerts. |
| `breaches` | array of string | yes | The ids of the breaches opened. |
| `moved` | enum `"suspend"`, `"terminate"`, `"violate"`, `"restore"`, `"reinstate"` or null | no | `violate` when the agreement became violated; another move when the report caught up with a change the engine had not applied yet (CAG-2.5); `null` when the status did not change. |
| `agreement` | [`AgreementOut`](#schema-agreementout) | yes | Agreement. |

### `AgreementUsageSettingsBody` {#schema-agreementusagesettingsbody}

The body of ``PUT …/agreements/{id}/usage/settings``.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `archive_days` | integer | yes | Days the access log is kept after the agreement expires or is terminated (0 to 3650; default 365). |

### `AgreementUsageSettingsOut` {#schema-agreementusagesettingsout}

How long an agreement's access log is kept.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `agreement_id` | string | yes | Agreement ID. |
| `archive_days` | integer | yes | Days the log is kept after the agreement ends. |
| `is_default` | boolean | yes | Whether the default (365 days) applies: nothing was set. |
| `ended_on` | string (date) or null | no | The day the agreement expired or was terminated. |
| `retained_until` | string (date) or null | no | The last day the log is kept; `null` while the agreement has not ended. |
| `updated_by` | string or null | no | Updated By. |
| `updated_at` | string (date-time) or null | no | Last update timestamp (ISO 8601). |

### `AgreementUsageSummaryOut` {#schema-agreementusagesummaryout}

An agreement's data usage against its limits.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `agreement_id` | string | yes | Agreement ID. |
| `agreement_status` | enum `"draft"`, `"in_review"`, `"active"`, `"expired"`, `"terminated"`, `"violated"`, … | yes | Agreement Status. |
| `accepts_usage` | boolean | yes | Whether usage can be reported (the agreement is in effect). |
| `from` | string (date) | yes | The first day of the range (UTC). |
| `to` | string (date) | yes | The last day of the range (UTC). |
| `as_of` | string (date) | yes | The current day (UTC). |
| `status` | enum `"green"`, `"yellow"`, `"red"` | yes | The worst level of any class in the range. |
| `thresholds` | `AgreementUsageThresholds` | yes | Thresholds. |
| `totals` | `AgreementUsageTypeCounts` | yes | Totals. |
| `classes` | array of `AgreementUsageClassOut` | yes | Classes. |
| `parties` | array of string | yes | Every accessing party in the log (at most 200), for the log's filter. |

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
| `legal_text` | string or null | no | The legal text at this version (CAG-1.3). |
| `data_sharing` | array of object or null | no | The schema classes this version shares (CAG-2.1): per class `class_schema_id`, `project_slug`, `version_label`, `class_name`, `included_properties`, `access_level` and `handling_requirements`. `null` when the version shares no schema; when set, it is part of the content hash. |
| `content_hash` | string | yes | SHA-256 (hex) of the canonical JSON of the content. |
| `author` | string or null | no | Author. |
| `created_at` | string (date-time) | yes | Creation timestamp (ISO 8601). |

### `AgreementVersionPage` {#schema-agreementversionpage}

One page of an agreement's versions, newest first.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `items` | array of [`AgreementVersionOut`](#schema-agreementversionout) | yes | Items. |
| `next_cursor` | string or null | no | Next Cursor. |

### `ConsentGrantBody` {#schema-consentgrantbody}

The body of ``POST …/agreements/{id}/consent``: one consent grant for one shared class.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `class_schema_id` | string | yes | The shared class the consent covers: an element's `class_schema_id` from `GET …/data-sharing`. |
| `granting_party` | string | yes | Who granted consent: the data subject's or the organization's name. |
| `granting_party_kind` | enum `"organization"`, `"data_subject"` | yes | `organization`, or `data_subject` for a person whose data is shared. |
| `granting_party_reference` | string or null | no | An outside reference for the party, such as a CRM or customer id. |
| `collection_method` | enum `"explicit_opt_in"`, `"implied"`, `"contractual_obligation"` | yes | How consent was collected: `explicit_opt_in`, `implied` or `contractual_obligation`. |
| `granted_at` | string (date-time) or null | no | When consent was given; now when left out. Not in the future. |
| `expires_at` | string (date-time) or null | no | When consent ends; never when left out. After `granted_at`. |
| `evidence_urls` | array of string | no | Links to the evidence — a signed form, a confirming email — `http` or `https`, up to 10. |
| `note` | string or null | no | A note on the grant. |

### `ConsentGrantDetailOut` {#schema-consentgrantdetailout}

One grant with every entry of its log, oldest first.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | string | yes | The grant's id. |
| `class_schema_id` | string | yes | The shared class the consent covers. |
| `project_slug` | string | yes | Project Slug. |
| `version_label` | string | yes | Version Label. |
| `class_name` | string | yes | Class Name. |
| `granting_party` | string | yes | Granting Party. |
| `granting_party_kind` | enum `"organization"`, `"data_subject"` | yes | Granting Party Kind. |
| `granting_party_reference` | string or null | no | Granting Party Reference. |
| `collection_method` | enum `"explicit_opt_in"`, `"implied"`, `"contractual_obligation"` | yes | Collection Method. |
| `granted_at` | string (date-time) | yes | Granted At timestamp (ISO 8601). |
| `expires_at` | string (date-time) or null | no | `null`: the consent never expires. |
| `evidence_urls` | array of string | yes | Evidence Urls. |
| `note` | string or null | no | Note. |
| `recorded_by` | string or null | no | Recorded By. |
| `recorded_at` | string (date-time) | yes | Recorded At timestamp (ISO 8601). |
| `status` | enum `"active"`, `"revoked"`, `"expired"` | yes | `active`, `revoked` or `expired` — an active grant past its expiry already reads `expired`. |
| `expiring_soon` | boolean | yes | An active grant that expires within 30 days. |
| `ended_at` | string (date-time) or null | no | When the grant was revoked or expired. |
| `ended_by` | string or null | no | Ended By. |
| `ended_reason` | string or null | no | The revocation reason, or the expiry note. |
| `entries` | array of `ConsentEntryOut` | yes | Entries. |

### `ConsentGrantPage` {#schema-consentgrantpage}

One page of an agreement's consent grants, newest first.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `items` | array of `ConsentGrantOut` | yes | Items. |
| `next_cursor` | string or null | no | Send as `cursor` for the next page. |

### `ConsentRevocationOut` {#schema-consentrevocationout}

A revoked grant with what the revocation set off (CAG-2.5).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | string | yes | The grant's id. |
| `class_schema_id` | string | yes | The shared class the consent covers. |
| `project_slug` | string | yes | Project Slug. |
| `version_label` | string | yes | Version Label. |
| `class_name` | string | yes | Class Name. |
| `granting_party` | string | yes | Granting Party. |
| `granting_party_kind` | enum `"organization"`, `"data_subject"` | yes | Granting Party Kind. |
| `granting_party_reference` | string or null | no | Granting Party Reference. |
| `collection_method` | enum `"explicit_opt_in"`, `"implied"`, `"contractual_obligation"` | yes | Collection Method. |
| `granted_at` | string (date-time) | yes | Granted At timestamp (ISO 8601). |
| `expires_at` | string (date-time) or null | no | `null`: the consent never expires. |
| `evidence_urls` | array of string | yes | Evidence Urls. |
| `note` | string or null | no | Note. |
| `recorded_by` | string or null | no | Recorded By. |
| `recorded_at` | string (date-time) | yes | Recorded At timestamp (ISO 8601). |
| `status` | enum `"active"`, `"revoked"`, `"expired"` | yes | `active`, `revoked` or `expired` — an active grant past its expiry already reads `expired`. |
| `expiring_soon` | boolean | yes | An active grant that expires within 30 days. |
| `ended_at` | string (date-time) or null | no | When the grant was revoked or expired. |
| `ended_by` | string or null | no | Ended By. |
| `ended_reason` | string or null | no | The revocation reason, or the expiry note. |
| `entries` | array of `ConsentEntryOut` | yes | Entries. |
| `recall_notice` | [`RecallNoticeOut`](#schema-recallnoticeout) | yes | The data recall notice sent to the consumer parties. |
| `agreement_status` | enum `"draft"`, `"in_review"`, `"active"`, `"expired"`, `"terminated"`, `"violated"`, … | yes | The agreement's status after the revocation. |
| `moved` | enum `"suspend"`, `"terminate"`, `"violate"`, `"restore"`, `"reinstate"` or null | no | The status move the revocation made: `suspend` (`active` → `partially_active`: a shared class lost its last consent), `terminate` (nothing valid is left: every shared class is suspended and the agreement has no clause) or `null` when the status did not change. |

### `ConsentRevokeBody` {#schema-consentrevokebody}

The body of ``POST …/consent/{grant_id}/revoke``.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `reason` | string | yes | Why consent is revoked, in words. Kept in the audit trail. |
| `recall_deadline_days` | integer | no | How many days the consumer parties have to delete or return the data shared under the grant and confirm it (CAG-2.5): the data recall notice's compliance deadline. 30 when left out. |

### `ConsentStatusOut` {#schema-consentstatusout}

An agreement's consent status.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `agreement_id` | string | yes | Agreement ID. |
| `agreement_status` | enum `"draft"`, `"in_review"`, `"active"`, `"expired"`, `"terminated"`, `"violated"`, … | yes | Agreement Status. |
| `accepts_consent` | boolean | yes | Whether new consent can be recorded (in review or in effect). |
| `status` | enum `"all_consented"`, `"partial"`, `"missing"`, `"no_data_sharing"` | yes | `all_consented`: every shared class has an active grant; `partial`: some do; `missing`: none do; `no_data_sharing`: the agreement shares no class. |
| `classes_total` | integer | yes | Classes Total. |
| `classes_consented` | integer | yes | Classes Consented. |
| `active_grants` | integer | yes | Active Grants. |
| `expiring_soon` | integer | yes | Expiring Soon. |
| `classes_suspended` | integer | no | Shared classes suspended by a revocation (CAG-2.5). |
| `classes` | array of `ConsentClassOut` | yes | Classes. |

### `DataSharingBody` {#schema-datasharingbody}

The body of ``POST`` / ``PUT …/agreements/{id}/data-sharing``: the whole definition.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `elements` | array of `DataSharingElementIn` | yes | The shared schema classes, in the order they are shown. `PUT` with an empty list removes the definition; `POST` needs at least one. |

### `DataSharingChangeOut` {#schema-datasharingchangeout}

The definition after a save.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `agreement_id` | string | yes | Agreement ID. |
| `version` | integer | yes | The agreement's current version. |
| `status` | enum `"draft"`, `"in_review"`, `"active"`, `"expired"`, `"terminated"`, `"violated"`, … | yes | Status. |
| `editable` | boolean | yes | Whether the definition can be changed (the agreement is a draft). |
| `enabled` | boolean | no | Whether the sharing is in force: only while the agreement is in effect (`active`, `partially_active` or `violated`). An expired or terminated agreement's data sharing is disabled; the definition is kept for the record (CAG-2.3). |
| `disabled_reason` | enum `"not_in_effect"`, `"expired"`, `"terminated"` or null | no | Why the sharing is not in force: `not_in_effect` (draft or in review), `expired`, `terminated`. |
| `elements` | array of `DataSharingElementOut` | yes | Elements. |
| `changed` | boolean | yes | `false` when the definition sent was already the agreement's: nothing was written. |

### `DataSharingOut` {#schema-datasharingout}

An agreement's data-sharing definition.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `agreement_id` | string | yes | Agreement ID. |
| `version` | integer | yes | The agreement's current version. |
| `status` | enum `"draft"`, `"in_review"`, `"active"`, `"expired"`, `"terminated"`, `"violated"`, … | yes | Status. |
| `editable` | boolean | yes | Whether the definition can be changed (the agreement is a draft). |
| `enabled` | boolean | no | Whether the sharing is in force: only while the agreement is in effect (`active`, `partially_active` or `violated`). An expired or terminated agreement's data sharing is disabled; the definition is kept for the record (CAG-2.3). |
| `disabled_reason` | enum `"not_in_effect"`, `"expired"`, `"terminated"` or null | no | Why the sharing is not in force: `not_in_effect` (draft or in review), `expired`, `terminated`. |
| `elements` | array of `DataSharingElementOut` | yes | Elements. |

### `HTTPValidationError` {#schema-httpvalidationerror}

Validation error response emitted when request data fails schema checks.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `detail` | array of `ValidationError` | no | Detail. |

### `RecallAcknowledgeBody` {#schema-recallacknowledgebody}

The body of ``POST …/recall-notices/{notice_id}/acknowledge``.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `party` | string | yes | The consumer party this is recorded for: the name of one of the agreement's `consumer` parties. |
| `note` | string or null | no | A note, kept with the step. |

### `RecallDeletionBody` {#schema-recalldeletionbody}

The body of ``POST …/consent/{grant_id}/confirm-deletion``.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `party` | string | yes | The consumer party this is recorded for: the name of one of the agreement's `consumer` parties. |
| `note` | string or null | no | A note, kept with the step. |
| `evidence_url` | string or null | no | A link to the evidence of the deletion (a deletion certificate, a ticket), `http` or `https`. |

### `RecallNoticeOut` {#schema-recallnoticeout}

A data recall notice: what must be deleted or returned, by when, and how far the consumer got.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | string | yes | The notice's id. |
| `grant_id` | string | yes | The revoked consent grant. |
| `revocation_id` | string | yes | The `revoked` entry of the consent log. |
| `class_schema_id` | string | yes | The shared class the grant covered. |
| `project_slug` | string | yes | Project Slug. |
| `version_label` | string | yes | Version Label. |
| `class_name` | string | yes | Class Name. |
| `granting_party` | string | yes | Who had granted the consent that was revoked. |
| `consumer_parties` | array of string | yes | The agreement's consumer parties when the notice was sent. |
| `reason` | string | yes | Why consent was revoked. |
| `deadline_days` | integer | yes | Days the consumer had from the revocation. |
| `deadline_at` | string (date-time) | yes | When the deletion must be confirmed by. |
| `sent_by` | string or null | no | Who revoked the consent. |
| `sent_at` | string (date-time) | yes | When consent was revoked and the notice sent. |
| `status` | enum `"pending"`, `"acknowledged"`, `"completed"`, `"overdue"` | yes | `pending` (sent), `acknowledged`, `completed` (deletion confirmed) or `overdue` (the deadline passed without a confirmation; the engine escalates it within the hour). |
| `late` | boolean | yes | The deletion was confirmed after the deadline. |
| `acknowledged_at` | string (date-time) or null | no | Acknowledged At timestamp (ISO 8601). |
| `acknowledged_party` | string or null | no | The consumer party that acknowledged. |
| `acknowledged_by` | string or null | no | Who recorded the acknowledgement. |
| `acknowledged_note` | string or null | no | Acknowledged Note. |
| `deletion_confirmed_at` | string (date-time) or null | no | Deletion Confirmed At timestamp (ISO 8601). |
| `deletion_party` | string or null | no | The consumer party that confirmed the deletion. |
| `deletion_confirmed_by` | string or null | no | Who recorded the confirmation. |
| `deletion_note` | string or null | no | Deletion Note. |
| `deletion_evidence_url` | string or null | no | Deletion Evidence URL. |
| `escalated_at` | string (date-time) or null | no | When the overdue notice was escalated to the workspace administrators. |
| `breach_id` | string or null | no | The breach the escalation opened (`term_id` `consent-recall/<notice id>`). |

### `RecallNoticePage` {#schema-recallnoticepage}

One page of an agreement's recall notices, newest first.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `items` | array of [`RecallNoticeOut`](#schema-recallnoticeout) | yes | Items. |
| `next_cursor` | string or null | no | Send as `cursor` for the next page. |

### `RenewalConfigBody` {#schema-renewalconfigbody}

The body of ``PUT …/agreements/{id}/renewal-config``: how the agreement renews.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `mode` | enum `"manual"`, `"auto"` | yes | `manual`: somebody renews the agreement with `POST …/renew` (a successor draft for the next period). `auto`: the lifecycle engine renews it with identical terms at the decision deadline, after a 14-day opt-out window. |
| `notice_days` | array of integer | no | Days before the end date the renewal notices are emailed: 1 to 6 distinct values of 1–365. |
| `decision_days` | integer | no | Days before the end date the renewal decision is due. For `auto`, the day the renewal is scheduled; at least 14, so the opt-out window closes before the end. |

### `RenewalOptOutBody` {#schema-renewaloptoutbody}

The body of ``POST …/agreements/{id}/opt-out-renewal``.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `party` | string | yes | The provider or consumer the opt-out is recorded for (a party of the agreement). |
| `reason` | string or null | no | Why the party does not want the agreement renewed. |

### `RenewalPage` {#schema-renewalpage}

One page of an agreement's renewal history, newest first.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `items` | array of `RenewalOut` | yes | Items. |
| `next_cursor` | string or null | no | Send as `cursor` for the next page. |

### `RenewalRequestBody` {#schema-renewalrequestbody}

The optional body of ``POST …/agreements/{id}/renew``: a manual renewal.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `reason` | string or null | no | Why the agreement is renewed, or what the renegotiation is about. |

### `RenewalStartedOut` {#schema-renewalstartedout}

A manual renewal and its successor draft.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `renewal` | `RenewalOut` | yes | Renewal. |
| `agreement` | [`AgreementOut`](#schema-agreementout) | yes | The successor draft, for the next period. |

### `RenewalStateOut` {#schema-renewalstateout}

How an agreement renews and where its renewal stands.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `agreement_id` | string | yes | Agreement ID. |
| `title` | string | yes | Title. |
| `status` | enum `"draft"`, `"in_review"`, `"active"`, `"expired"`, `"terminated"`, `"violated"`, … | yes | Status. |
| `version` | integer | yes | Version. |
| `mode` | enum `"manual"`, `"auto"` | yes | `manual` (the default) or `auto`. |
| `notice_days` | array of integer | yes | Days before the end date the renewal notices are emailed, longest first. |
| `decision_days` | integer | yes | Days before the end date the renewal decision is due. |
| `custom` | boolean | yes | `false` while the agreement uses the default settings. |
| `updated_by` | string or null | no | Updated By. |
| `updated_at` | string (date-time) or null | no | Last update timestamp (ISO 8601). |
| `effective_start` | string (date) or null | no | Effective Start. |
| `effective_end` | string (date) or null | no | Effective End. |
| `days_left` | integer or null | no | Days until the end date (negative once past). |
| `decision_deadline` | string (date) or null | no | The day the renewal decision is due; for `auto`, the day it is scheduled. |
| `next_period` | `RenewalPeriodOut` or null | no | The period a renewal covers; `null` without both dates. |
| `opt_out_window_days` | integer | yes | How long the parties have to opt out of a scheduled auto-renewal. |
| `current` | `RenewalOut` or null | no | The renewal in progress, if any. |
| `decided` | `RenewalOut` or null | no | The renewal done, or the opt-out, of the current end date. |
| `renewed_from` | `RenewalOut` or null | no | The manual renewal this agreement is the successor of. |
| `opt_out_parties` | array of string | yes | The providers and consumers, who can opt out. |
| `can_configure` | boolean | yes | Whether the settings can change (the agreement has not ended). |
| `can_renew` | boolean | yes | Whether `POST …/renew` is open: in effect or expired, nothing in progress. |
| `can_opt_out` | boolean | yes | Whether `POST …/opt-out-renewal` is open. |

### `ShareableSchemaPage` {#schema-shareableschemapage}

One page of shareable class schemas, by project, version and class.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `items` | array of `ShareableSchemaOut` | yes | Items. |
| `next_cursor` | string or null | no | Send as `cursor` for the next page. |
