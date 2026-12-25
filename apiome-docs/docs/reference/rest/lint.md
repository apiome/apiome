---
title: "Lint"
description: "REST endpoints tagged lint: 18 operations."
sidebar_position: 55
tags: [rest, reference]
generated: apiome-rest/scripts/generate_rest_reference_docs.py
---

<!-- GENERATED FILE — do not edit by hand.
     Regenerate with: cd apiome-rest && uv run python scripts/generate_rest_reference_docs.py -->

Generated from `apiome-rest/openapi.yaml` (API version **1.796.10**) — do not edit by hand. How to authenticate is on the [REST API reference](./index.mdx#authentication).

Tag: `lint` · 18 operations

## `POST /v1/lint/custom-rules/import` {#import-spectral-ruleset-document-v1-lint-custom-rules-import-post}

**Import Spectral Ruleset Document**

Import a Spectral ruleset (GOV-1.5, #4431).

Accepts a `.spectral.yaml` document (`content` — a paste or an uploaded file's text) or a
`url` to fetch one from, and translates it into Apiome governance state: `extends:
spectral:oas` resolves onto the built-in rule list (GOV-1.2), custom rule definitions are
translated into the custom-rule DSL (GOV-1.3), and everything the subset cannot express is
listed in `entries` with a machine-readable `reason`. Lossy-but-successful translations
carry `notes`, so coverage is transparent rather than silently partial.

Nothing is persisted: `yaml` is ready for
`PUT /v1/style-guides/{tenantSlug}/{guideId}/custom-rules` and `builtinRules` for
`PUT /v1/style-guides/{tenantSlug}/{guideId}/rules`.

Operation id: `import_spectral_ruleset_document_v1_lint_custom_rules_import_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for import spectral ruleset document.

- `application/json` — [`SpectralImportRequest`](#schema-spectralimportrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for import spectral ruleset document. | `application/json` [`SpectralImportResponse`](#schema-spectralimportresponse) |
| 400 | The ruleset could not be read: empty, invalid YAML, not a mapping, oversized, or (for `url`) unfetchable / blocked by the SSRF guard. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/lint/custom-rules/validate` {#validate-custom-rules-v1-lint-custom-rules-validate-post}

**Validate Custom Rules**

Strictly validate a custom-rule style guide (GOV-1.3, #4429).

Accepts the Spectral-compatible subset DSL: a YAML document with `rules.<id>:
{description, severity, given, then}` where `then` uses the core functions `pattern`,
`casing`, `enumeration`, `truthy`, `defined`, `undefined`, and `length`. On success the
parsed rules are echoed back (the shape stored in `style_guide_rules.custom_def`).
A malformed guide returns HTTP 422 whose `detail` carries a `message` and a `pointer`
to the offending definition. Custom rule ids may not shadow built-in rule ids.

Operation id: `validate_custom_rules_v1_lint_custom_rules_validate_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for validate custom rules.

- `application/json` — [`CustomRulesValidateRequest`](#schema-customrulesvalidaterequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for validate custom rules. | `application/json` [`CustomRulesValidateResponse`](#schema-customrulesvalidateresponse) |
| 422 | Malformed guide: `detail.message` explains the problem and `detail.pointer` points at the offending YAML node (e.g. `rules.my-rule.then.functionOptions.match`). | — |

## `GET /v1/lint/external-adapters` {#list-external-lint-adapters-v1-lint-external-adapters-get}

**List External Lint Adapters**

Discover Spectral / Vacuum / Redocly OpenAPI validation packs (CLX-2.2 / #4852).

Operation id: `list_external_lint_adapters_v1_lint_external_adapters_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list external lint adapters. | `application/json` [`ExternalLintAdaptersResponse`](#schema-externallintadaptersresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/lint/fixes/plan` {#plan-lint-fixes-for-document-v1-lint-fixes-plan-post}

**Plan Lint Fixes For Document**

Plan the deterministic lint fixes of a posted document (file mode).

Stateless: nothing is stored. The tenant's style guide decides which rules are on, as it does
for a stored revision of a project without its own guide.

Raises:
    HTTPException: 413 over the size limit; 422 not YAML/JSON, not OpenAPI 3.x, or invalid options.

Operation id: `plan_lint_fixes_for_document_v1_lint_fixes_plan_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | query | string | yes | URL-safe tenant slug that scopes the request. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for plan lint fixes for document.

- `application/json` — [`LintFixPlanRequest`](#schema-lintfixplanrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | The plan; `format=patch` returns an RFC 6902 document, `format=overlay` an Overlay 1.0 document and `format=diff` a unified diff. | `application/json` [`LintFixPlanOut`](#schema-lintfixplanout); `application/json-patch+json` array of object; `text/x-diff` string |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/lint/format-capabilities` {#list-format-lint-capabilities-v1-lint-format-capabilities-get}

**List Format Lint Capabilities**

Publish the per-format lint capability matrix (CLX-2.4 / #4854).

Every sniffed / importable format reports ``native``, ``adapted``, or
``unsupported``. Unsupported planned packs link their existing MFI issues
rather than duplicating parser/normalizer work.

Operation id: `list_format_lint_capabilities_v1_lint_format_capabilities_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list format lint capabilities. | `application/json` [`FormatLintCapabilitiesResponse`](#schema-formatlintcapabilitiesresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/lint/overlay` {#lint-overlay-v1-lint-overlay-post}

**Lint Overlay**

Lint an OpenAPI Overlay on its own, without a base document (GVM-4.1).

The version and structural rules run; `overlay.unmatched-target` and
`overlay.extends-unresolved` are reported `skipped` (`no-base`) because only a base can decide
them.

Raises:
    HTTPException: 413 when the document is over the size limit; 422 when it is not YAML or
        JSON, or not a mapping.

Operation id: `lint_overlay_v1_lint_overlay_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for lint overlay.

- `application/json` — [`OverlayLintRequest`](#schema-overlaylintrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for lint overlay. | `application/json` [`OverlayLintResponse`](#schema-overlaylintresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/lint/rules` {#list-lint-rules-v1-lint-rules-get}

**List Lint Rules**

List every registered built-in lint rule (GOV-1.2, #4428).

Returns the full rule-catalog registry: each rule's stable id (the exact string lint
findings carry in their ``rule`` field), its pack, category, default severity, one-line
rationale, and a docs anchor into the rule reference page. Sorted by rule id, so the
payload is deterministic. The API Library is the same for every tenant — style guides
(GOV-1.1/GOV-1.4) layer per-tenant enable/disable and severity overrides on top of it.

Every rule also publishes the OWASP API Security Top 10 categories it cites (``owasp``)
and, for ``security``-category rules, the ``weight`` the security score applies to its
severity penalty (ASP-1.3, #5921) — the weights are public, not a server secret.

Every rule also publishes its fix capability (GVM-3.1, #5869): ``fixable``, and for a
fixable rule ``fixClass`` (structural / removal / fill-in / rename), ``wireVisible``,
``fixScope``, ``fixDefault`` and a one-line ``fixSummary``. ``fixOwner`` says who repairs
the rule's findings: the deterministic ``engine``, the ``agent`` or a ``human``.

A renamed rule lists its earlier ids in ``aliases`` (GVM-4.4, #5879): the Arazzo
``arazzo.unresolvable-operation-ref`` still answers to ``arzzo.unresolvable-operation-ref``.

Operation id: `list_lint_rules_v1_lint_rules_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list lint rules. | `application/json` [`LintRuleCatalogResponse`](#schema-lintrulecatalogresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/lint/schematron/import` {#import-schematron-document-v1-lint-schematron-import-post}

**Import Schematron Document**

Import a Schematron rule set as a style guide (FMT-4.3, #5436).

Schematron is a rule language, not a schema language, so it lands on the governance engine
rather than the canonical schema model: every `assert`/`report` becomes one rule, its `@id`
the rule id, its `@role` the severity, its text the message, and its `@context` the target.

Assertions about *shape* — a child or attribute must (or must not) be declared, a value must
come from a fixed set — are imported as evaluable rules scored against the canonical model,
so an imported Peppol-shaped profile re-scores any XSD- or UBL-derived library item.
Assertions that need a document in hand (arithmetic, computed variables, string lengths, an
instance-selecting context predicate) are imported as **declared-but-unevaluable** rules
carrying a machine-readable `reason` — they are never dropped, and `entries` says exactly
what happened to each one.

Nothing is persisted: `yaml` is ready for
`PUT /v1/style-guides/{tenantSlug}/{guideId}/custom-rules`.

Operation id: `import_schematron_document_v1_lint_schematron_import_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for import schematron document.

- `application/json` — [`SchematronImportRequest`](#schema-schematronimportrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for import schematron document. | `application/json` [`SchematronImportResponse`](#schema-schematronimportresponse) |
| 400 | The rule set could not be read: not XML, not Schematron, truncated, not UTF-8, an unresolvable `include`/`is-a`, or no assertion at all. `detail.code` carries the intake taxonomy code. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/lint` {#lint-revision-v1-versions-tenant-slug-project-id-version-record-id-lint-get}

**Lint Revision**

Score the quality of a schema revision and return itemized, deterministic lint findings.

The score (0-100) and A-F grade are computed by the server from the reconstructed
OpenAPI/JSON-Schema — no client-side scoring. When ``baseRevisionId`` is supplied, breaking
and unknown compatibility findings relative to that revision are folded into the report.

The report stored on the revision is served when it is current. Otherwise the revision is
linted by a worker (job kind ``lint.revision``, JOB-1.15): the request waits briefly
(``Prefer: wait=N``) and answers ``200`` with the report, or ``202`` with the run's ``job_id``
and ``status_path`` to poll.

Operation id: `lint_revision_v1_versions__tenant_slug___project_id___version_record_id__lint_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `baseRevisionId` | query | string or null | no | Optional base revision (versions.id) to flag breaking changes against. |
| `Prefer` | header | string or null | no | RFC 7240 preferences. `wait=N` waits up to N seconds (at most `APIOME_JOB_SUBMIT_MAX_WAIT_SECONDS`, 10 by default) for the job to finish; `respond-async` alone answers 202 at once. Without it the server waits `APIOME_JOB_SUBMIT_WAIT_SECONDS` (2 by default). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | The job finished within the wait (`Prefer: wait=N`, or the server's default): the operation's normal result. | `application/json` [`LintReportResponse`](#schema-lintreportresponse) |
| 202 | The job is still queued or running. Poll `Location` (the job resource) or the operation's own status path, waiting `Retry-After` seconds between reads. | `application/json` [`LintRunAccepted`](#schema-lintrunaccepted) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/lint/axes` {#lint-revision-axes-v1-versions-tenant-slug-project-id-version-record-id-lint-axes-get}

**Lint Revision Axes**

Return the multi-axis score and coverage evaluation for a schema revision (CLX-1.2, #4849).

Prefers the latest stored ``lint_axis_evaluations`` row for algorithm ``clx-axis-v1``.
When no evaluation has been persisted yet, computes one from the revision's captured
quality report (and optionally records it). Legacy ``qualityScore`` / ``qualityGrade``
list fields are unchanged — quality remains the backwards-compatible axis.

Operation id: `lint_revision_axes_v1_versions__tenant_slug___project_id___version_record_id__lint_axes_get`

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
| 200 | Successful response for lint revision axes. | `application/json` [`LintAxesResponse`](#schema-lintaxesresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/lint/evidence` {#lint-revision-evidence-v1-versions-tenant-slug-project-id-version-record-id-lint-evidence-get}

**Lint Revision Evidence**

Return the immutable lint evidence recorded for a schema revision (CLX-1.1, #4848).

Lists the newest ``limit`` evidence runs captured for the revision (200 at most, #7196) —
provenance (scanner, adapter, profile, fingerprints), outcome, normalized findings, and
coverage — plus a per-scanner coverage summary, computed over those runs, in which a
scanner that never ran reads as ``not_run`` (never as clean).
Raw output artifacts are access-controlled: responses expose only their availability,
never the storage reference or command metadata. Evidence is read-only by design; rows
are written at score-capture time and are immutable.

Operation id: `lint_revision_evidence_v1_versions__tenant_slug___project_id___version_record_id__lint_evidence_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `limit` | query | integer | no | Page size. At most 200. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for lint revision evidence. | `application/json` [`LintEvidenceResponse`](#schema-lintevidenceresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/lint/fixes` {#get-lint-fix-plan-v1-versions-tenant-slug-project-id-version-record-id-lint-fixes-get}

**Get Lint Fix Plan**

Plan the deterministic lint fixes of a stored revision.

The plan is computed over the revision's OpenAPI document — the reconstruction its stored
lint report was computed from — under the project's style guide. The stored report's
fingerprint is echoed with whether it still matches the document, so a reader can tell the
plan and the report describe the same content.

Raises:
    HTTPException: 404 unknown revision; 422 non-OpenAPI revision or invalid options.

Operation id: `get_lint_fix_plan_v1_versions__tenant_slug___project_id___version_record_id__lint_fixes_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `format` | query | enum `"json"`, `"patch"`, `"overlay"`, `"diff"` | no | json \| patch \| overlay \| diff. |
| `rules` | query | string or null | no | Comma-separated rule ids to plan. |
| `includeRenames` | query | boolean | no | Plan rename fixes. |
| `operationIdTemplate` | query | string | no | Template of generated operationIds: {method} {Method} {path} {Path}. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | The plan; `format=patch` returns an RFC 6902 document, `format=overlay` an Overlay 1.0 document and `format=diff` a unified diff. | `application/json` [`LintFixPlanOut`](#schema-lintfixplanout); `application/json-patch+json` array of object; `text/x-diff` string |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `POST /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/lint/fixes/apply` {#apply-lint-fixes-v1-versions-tenant-slug-project-id-version-record-id-lint-fixes-apply-post}

**Apply Lint Fixes**

Apply lint fixes to an unpublished revision by creating a new ``lint-fix`` revision.

The revision itself is never changed. The plan is rebuilt with the request's options, the
named fixes are composed onto the document, and the result is imported as a new revision of
the same project (through the import quality gate and pipeline). The new revision is
re-linted and its report stored; its ``source: lint-fix`` provenance and the
``version.lint_fix_applied`` audit row are written in one transaction.

Raises:
    HTTPException: 404 unknown revision; 409 published revision, ``version-exists`` or
        ``QUALITY_POLICY_BLOCKED``; 422 for a breaking, conflicting, excluded or unknown fix,
        nothing to apply, invalid options, or a failed import; 500 when the record cannot be
        written (the new revision is withdrawn).

Operation id: `apply_lint_fixes_v1_versions__tenant_slug___project_id___version_record_id__lint_fixes_apply_post`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Request body** (required)

Request body for apply lint fixes.

- `application/json` — [`LintFixApplyRequest`](#schema-lintfixapplyrequest)

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 201 | Successful response for apply lint fixes. | `application/json` [`LintFixApplyOut`](#schema-lintfixapplyout) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/lint/gate` {#lint-revision-gate-v1-versions-tenant-slug-project-id-version-record-id-lint-gate-get}

**Lint Revision Gate**

Evaluate the lint CI gate for a revision and emit a machine-readable artifact (CLX-4.2).

Runs the pinned policy pack over the revision's current evidence (persisting a
reproducible ``lint_policy_evaluations`` row), optionally compares against a baseline
revision for regressions, and serializes the verdict as JSON, SARIF 2.1.0, JUnit XML,
Markdown, or a signed in-toto attestation. The HTTP status is always 200 — the pass/fail
verdict lives in the body (``gate.passed``), so CI exit codes stay under the CLI's
control and reflect only configured policy failures.

Operation id: `lint_revision_gate_v1_versions__tenant_slug___project_id___version_record_id__lint_gate_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `format` | query | string or null | no | Artifact format: json (default) \| sarif \| junit \| markdown \| attestation. The Accept header is honored when the query parameter is absent. |
| `baselineRevisionId` | query | string or null | no | Optional baseline revision (versions.id) to diff regressions against; must belong to the same project. Without it, regressions compare each scanner's latest run to its own previous run. |
| `newOnly` | query | boolean | no | Scope the CI verdict's unwaived-errors gate to newly introduced findings, so pre-existing debt does not block. Coverage and axis gates always evaluate the full head revision. |
| `policyVersionId` | query | string or null | no | Optional historical policy pack id; defaults to the latest for the assigned guide. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for lint revision gate. | `application/json` any |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/lint/level` {#lint-revision-level-v1-versions-tenant-slug-project-id-version-record-id-lint-level-get}

**Lint Revision Level**

The revision's maturity level under its style guide's ladder (GVM-1.2, #5855).

Returns the highest level satisfied, the next level and what blocks it. The result is the
revision's policy evaluation (``gate_results.maturity``): unchanged inputs return the stored
evaluation and its id, a changed input records a new one. A guide without a ladder answers
``level: null, reason: no-ladder``.

Operation id: `lint_revision_level_v1_versions__tenant_slug___project_id___version_record_id__lint_level_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `policyVersionId` | query | string or null | no | Optional historical policy pack id; defaults to the latest for the assigned guide. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for lint revision level. | `application/json` [`LintLevelResponse`](#schema-lintlevelresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/lint/policy` {#lint-revision-policy-v1-versions-tenant-slug-project-id-version-record-id-lint-policy-get}

**Lint Revision Policy**

Evaluate the assigned style-guide policy pack against revision evidence (CLX-1.3, #4850).

Separates raw findings from policy decisions. Waivers require rationale + expiry and reopen
when expired. Persists an append-only ``lint_policy_evaluations`` row for reproducibility.

Operation id: `lint_revision_policy_v1_versions__tenant_slug___project_id___version_record_id__lint_policy_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `policyVersionId` | query | string or null | no | Optional historical policy pack id; defaults to the latest for the assigned guide. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for lint revision policy. | `application/json` [`LintPolicyResponse`](#schema-lintpolicyresponse) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/lint/runs/{job_id}` {#get-lint-run-v1-versions-tenant-slug-project-id-version-record-id-lint-runs-job-id-get}

**Get Lint Run**

Read one lint run (JOB-1.15): its state and, once it succeeded, the report.

Carries ``ETag`` (send it back in ``If-None-Match`` for ``304``) and, while the run is
unfinished, ``Retry-After``.

Operation id: `get_lint_run_v1_versions__tenant_slug___project_id___version_record_id__lint_runs__job_id__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `job_id` | path | string | yes | Asynchronous job identifier. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for get lint run. | `application/json` [`LintRunStatus`](#schema-lintrunstatus) |
| 304 | Not modified: the `If-None-Match` tag still matches. No body. | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `DELETE /v1/versions/{tenant_slug}/{project_id}/{version_record_id}/lint/runs/{job_id}` {#cancel-lint-run-v1-versions-tenant-slug-project-id-version-record-id-lint-runs-job-id-delete}

**Cancel Lint Run**

Cancel a lint run (JOB-1.15): a queued run at once, a running one when its worker stops it.

A finished run is returned unchanged. A run is shared by everyone who opened the same report
(it is keyed on the content), so a cancel ends it for every waiter: each then gets ``409`` and
opens the report again. That is why a cancel needs the permission cancelling a ``lint.*`` job
through ``/v1/jobs`` needs (``projects:edit``), not only access to the tenant.

Operation id: `cancel_lint_run_v1_versions__tenant_slug___project_id___version_record_id__lint_runs__job_id__delete`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `tenant_slug` | path | string | yes | URL-safe tenant slug that scopes the request. |
| `project_id` | path | string | yes | Project identifier that scopes the request. |
| `version_record_id` | path | string | yes | Version row identifier (``versions.id`` UUID). |
| `job_id` | path | string | yes | Asynchronous job identifier. |
| `authorization` | header | string or null | no | JWT bearer token for authenticated access (``Authorization: Bearer <token>``). |
| `X-API-Key` | header | string or null | no | Tenant-scoped API key used as an alternative to JWT bearer authentication. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for cancel lint run. | `application/json` [`LintRunStatus`](#schema-lintrunstatus) |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## Schemas used {#schemas-used}

### `CustomRulesValidateRequest` {#schema-customrulesvalidaterequest}

Request body for custom-rule DSL validation (GOV-1.3, #4429): the guide YAML source.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `yaml` | string | yes | The style-guide YAML document (`rules.<id>: {description, severity, given, then}`). |

### `CustomRulesValidateResponse` {#schema-customrulesvalidateresponse}

Successful validation of a custom-rule guide (GOV-1.3, #4429): the parsed rules.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `valid` | boolean | yes | Always true on a 200 (malformed guides return HTTP 422). |
| `count` | integer | yes | Number of validated rules (== len(rules)). |
| `rules` | array of `CustomRuleOut` | yes | Every validated rule, in author order. |

### `ExternalLintAdaptersResponse` {#schema-externallintadaptersresponse}

Discovery for Spectral / Vacuum / Redocly validation packs (CLX-2.2).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `adapters` | array of `ExternalLintAdapterOut` | yes | Adapters. |
| `count` | integer | yes | Number of count. |
| `defaultBulkRunner` | string | yes | Default Bulk Runner. |
| `profiles` | array of string | yes | Profiles. |
| `rationale` | string | yes | Why the default bulk runner was selected (parity, not speed). |

### `FormatLintCapabilitiesResponse` {#schema-formatlintcapabilitiesresponse}

Published per-format lint capability matrix (CLX-2.4 / #4854).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `formats` | array of `FormatLintCapabilityOut` | yes | Formats. |
| `count` | integer | yes | Number of count. |
| `docsPage` | string | yes | Repository-relative path of the capability matrix documentation. |

### `HTTPValidationError` {#schema-httpvalidationerror}

Validation error response emitted when request data fails schema checks.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `detail` | array of `ValidationError` | no | Detail. |

### `LintAxesResponse` {#schema-lintaxesresponse}

Response envelope for GET …/lint/axes (CLX-1.2, #4849).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `evaluation` | `LintAxisEvaluationOut` | yes | Evaluation. |

### `LintEvidenceResponse` {#schema-lintevidenceresponse}

All lint evidence for one API Library revision or MCP endpoint version (CLX-1.1, #4848).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `subjectType` | string | yes | Subject kind: catalog_revision or mcp_endpoint_version. |
| `subjectId` | string | yes | The revision (versions.id) or snapshot (mcp_endpoint_versions.id). |
| `runs` | array of `LintEvidenceRunOut` | no | Immutable evidence runs, most recent first. |
| `coverage` | array of `LintEvidenceCoverageOut` | no | Per-scanner coverage: expected scanners first, then any additional scanners with historical runs. Never-run scanners appear as not_run — never as clean. |
| `count` | integer | yes | Number of evidence runs (== len(runs)). |

### `LintFixApplyOut` {#schema-lintfixapplyout}

The revision an apply created.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `projectId` | string | yes | Project ID. |
| `sourceVersionRecordId` | string | yes | Source Version Record ID. |
| `versionRecordId` | string | yes | Version Record ID. |
| `versionLabel` | string | yes | Version Label. |
| `appliedFixIds` | array of string | yes | Applied Fix IDs. |
| `skipped` | array of `LintFixSkippedOut` | no | Skipped. |
| `score` | integer or null | no | Score. |
| `grade` | string or null | no | Grade. |
| `reportFingerprint` | string or null | no | Report Fingerprint. |

### `LintFixApplyRequest` {#schema-lintfixapplyrequest}

``POST …/lint/fixes/apply``: name the fixes (``fixIds``) or rules (``rules``) to apply.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `fixIds` | array of string or null | no | Fix IDs. |
| `rules` | array of string or null | no | Rules. |
| `reason` | string | yes | Why the fixes are applied (audited). |
| `includeRenames` | boolean | no | Include Renames. |
| `operationIdTemplate` | string | no | Operation ID Template. |
| `versionLabel` | string or null | no | Version Label. |

### `LintFixPlanOut` {#schema-lintfixplanout}

A lint-fix plan (``format=json``).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `documentFingerprint` | string | yes | Document Fingerprint. |
| `fixedDocumentFingerprint` | string | yes | Fixed Document Fingerprint. |
| `includeRenames` | boolean | yes | Include Renames. |
| `rules` | array of string or null | no | Rules. |
| `operationIdTemplate` | string | yes | Operation ID Template. |
| `counts` | map of integer | yes | Counts. |
| `appliedOrder` | array of string | yes | Applied Order. |
| `entries` | array of `LintFixEntryOut` | yes | Entries. |
| `guideId` | string or null | no | Guide ID. |
| `guideName` | string or null | no | Guide Name. |
| `projectId` | string or null | no | Project ID. |
| `versionRecordId` | string or null | no | Version Record ID. |
| `reportFingerprint` | string or null | no | Fingerprint of the revision's stored lint report (revision plans only). |
| `reportCurrent` | boolean or null | no | Whether the stored report still matches the planned document (revision plans only). |

### `LintFixPlanRequest` {#schema-lintfixplanrequest}

``POST /v1/lint/fixes/plan``: plan the fixes of a posted document.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `document` | string | yes | The OpenAPI document, as YAML or JSON text. |
| `filename` | string or null | no | The file name, for messages. |
| `format` | enum `"json"`, `"patch"`, `"overlay"`, `"diff"` | no | Format. |
| `rules` | array of string or null | no | Plan only these rule ids. |
| `includeRenames` | boolean | no | Include Renames. |
| `operationIdTemplate` | string | no | Operation ID Template. |

### `LintLevelResponse` {#schema-lintlevelresponse}

``GET …/lint/level``: a subject's maturity level under its policy pack (GVM-1.2, #5855).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `subjectType` | string | yes | Subject Type. |
| `subjectId` | string | yes | Subject ID. |
| `evaluationId` | string or null | no | The persisted `lint_policy_evaluations` row; unchanged inputs return the same id. |
| `evaluatedAt` | string or null | no | Evaluated At. |
| `policyVersionId` | string | yes | Policy Version ID. |
| `policyContentFingerprint` | string | yes | Policy Content Fingerprint. |
| `ladderName` | string or null | no | Ladder Name. |
| `level` | string or null | no | Key of the highest level satisfied; null when none is or there is no ladder. |
| `levelLabel` | string or null | no | Level Label. |
| `levelIndex` | integer or null | no | Position of `level` in the ladder (0 = lowest). |
| `nextLevel` | string or null | no | The level above `level`; null at the top or without a ladder. |
| `nextLevelLabel` | string or null | no | Next Level Label. |
| `blockers` | array of `LintLevelBlockerOut` | no | What keeps the subject from `nextLevel`. |
| `waiversCounted` | integer | no | Waived findings the satisfied levels excused. |
| `unassessedAxes` | array of string | no | Axes the ladder names that were never assessed for this subject. |
| `reason` | string or null | no | `no-ladder` or `below-first-level` when `level` is null; null otherwise. |

### `LintPolicyResponse` {#schema-lintpolicyresponse}

GET …/lint/policy response: pack pin, evaluation, findings with decisions.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `policyVersion` | `StyleGuidePolicyVersionOut` | yes | Policy Version. |
| `evaluation` | `LintPolicyEvaluationOut` | yes | Evaluation. |
| `findings` | array of `LintPolicyAnnotatedFindingOut` | no | Findings. |

### `LintReportResponse` {#schema-lintreportresponse}

Server-computed quality score + itemized findings for one project version (#3609).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `projectId` | string | yes | Project ID. |
| `versionRecordId` | string | yes | Version Record ID. |
| `versionId` | string | yes | Human-readable version label (e.g. 1.0.0). |
| `score` | integer | yes | Deterministic 0-100 quality score. |
| `grade` | string | yes | A-F letter grade derived from the score. |
| `findings` | array of `LintFindingOut` | yes | Findings. |
| `ruleHits` | map of integer | no | Count of findings per rule id (deterministic). |
| `severityCounts` | map of integer | no | Count of findings per severity (error/warning/info). |
| `categories` | array of `LintCategoryScoreOut` | no | Per-category 0-100 rollup scores (MFI-25.6), sorted by name — drives the UI's category bars with real values. Empty when no categories apply. |
| `reportFingerprint` | string | yes | Stable hash over score, grade, and findings for a fixed input. |
| `baseRevisionId` | string or null | no | Base revision used for breaking-change comparison, when provided. |
| `compatibilityOverall` | string or null | no | Compatibility verdict vs base revision (safe/breaking/unknown), when compared. |
| `capturedScore` | integer or null | no | Score persisted on the version at import time (MFI-4.2), if any. |
| `capturedGrade` | string or null | no | A-F grade persisted on the version at import time, if any. |
| `capturedReportFingerprint` | string or null | no | Report fingerprint persisted on the version at import time, if any. |
| `scoreIsStale` | boolean | no | True when a captured fingerprint exists and differs from this live report's fingerprint, signalling the persisted score is out of date. Always False when a base revision is compared (the live report folds in extra findings) or when no score has been captured. |
| `guideId` | string or null | no | The style guide this report was scored under (GOV-1.4). Null when the in-code default guide applied (no guide assigned or resolvable). |
| `guideName` | string or null | no | Display name of the applied style guide (e.g. 'Apiome Recommended'). |
| `guideSource` | string or null | no | Origin of the applied guide: builtin \| custom \| fallback (in-code defaults). |
| `guideRevisionId` | string or null | no | Immutable revision of the applied style guide (GOV-1.6) — the exact ruleset this report was scored against, queryable at `GET /v1/style-guides/{tenantSlug}/{guideId}/revisions/{revisionId}`. Null when the in-code default guide applied or no revision could be resolved. |
| `algorithmId` | string or null | no | Multi-axis scoring algorithm id (CLX-1.2), e.g. clx-axis-v1. |
| `axes` | array of `LintAxisOut` or null | no | Per-axis scores and coverage (CLX-1.2). Null when not evaluated. |
| `compositeScore` | integer or null | no | Weighted composite when required coverage is met; null otherwise. |
| `compositeGrade` | string or null | no | A-F grade of the composite; null when compositeScore is null. |
| `requiredCoverageMet` | boolean or null | no | True when required axes (v1: quality) are assessed. |
| `securityScore` | integer or null | no | 0-100 security score of this revision (ASP-1.3): the `security` axis of the clx-axis-v1 evaluation, scored from the report's security findings under the published per-rule weights. Null when the axis is not assessed — no security rule pack evaluated the revision, or its style guide disables the pack. |
| `securityGrade` | string or null | no | A-F grade of securityScore; null when securityScore is null. |

### `LintRuleCatalogResponse` {#schema-lintrulecatalogresponse}

The full built-in lint-rule list (GOV-1.2, #4428), sorted by rule id.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `rules` | array of `LintRuleOut` | yes | Every registered built-in rule, sorted by ruleId (deterministic). |
| `count` | integer | yes | Number of registered rules (== len(rules)). |
| `docsPage` | string | yes | Repository-relative path of the rule reference page docsAnchor points into. |

### `LintRunAccepted` {#schema-lintrunaccepted}

A lint run that is still queued or running (the ``202`` body).

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `job_id` | string | yes | The lint run's id; the job resource is `/v1/jobs/{job_id}`. |
| `state` | `JobState` | yes | The run's state when the answer was made, usually `queued` or `running`. |
| `status_path` | string | yes | `GET` this path for the run's state and, once done, its report. |

### `LintRunStatus` {#schema-lintrunstatus}

One lint run: its state and, once it succeeded, the report.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `job_id` | string | yes | The lint run's id. |
| `state` | `JobState` | yes | `queued`, `running`, `succeeded`, `failed` or `cancelled`; the last three are final. |
| `done` | boolean | yes | True once the state is final: stop polling. |
| `version_record_id` | string | yes | The linted revision. |
| `base_revision_id` | string or null | no | The base revision compared against, if any. |
| `error` | string or null | no | Why the run failed, or why its report cannot be read. |
| `report` | [`LintReportResponse`](#schema-lintreportresponse) or null | no | The lint report, once the run succeeded. |

### `OverlayLintRequest` {#schema-overlaylintrequest}

``POST /v1/lint/overlay``: the overlay to lint.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `document` | string | yes | The Overlay document, as YAML or JSON text. |
| `filename` | string or null | no | Its file name, used to label the findings. |

### `OverlayLintResponse` {#schema-overlaylintresponse}

The lint of one bare overlay.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `version` | string or null | no | The overlay's `overlay` marker, as written. |
| `revision` | string or null | no | The supported revision it selects (`1.0`, `1.1`, `1.2`), or null. |
| `findings` | array of `OverlayLintFindingOut` | no | Findings. |
| `rules` | array of `OverlayLintRuleStatus` | no | Rules. |

### `SchematronImportRequest` {#schema-schematronimportrequest}

Import a Schematron rule set as a style guide (FMT-4.3, #5436).

``content`` is the rule set's text — the root document of the set. A rule set assembled from
modules by ``include`` additionally supplies ``members``: the other files of the upload,
keyed by their path relative to the set root. Nothing is fetched, so an ``include`` naming a
file that is not a member fails with an unresolved-reference error.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `content` | string | yes | The Schematron document text (paste or uploaded `.sch` file). |
| `sourceLabel` | string or null | no | Path of `content` within the uploaded set (e.g. `main.sch`), echoed back and used to resolve a relative `include` href. |
| `members` | map of string or null | no | Other files of a multi-file rule set, keyed by path relative to the set root. Only consulted by `include`. |

### `SchematronImportResponse` {#schema-schematronimportresponse}

A Schematron rule set translated into style-guide state (FMT-4.3, #5436).

`yaml` is the ready-to-store custom-rules document — the exact body
`PUT /v1/style-guides/{tenantSlug}/{guideId}/custom-rules` accepts. Nothing is persisted by
the import call itself. Every assertion appears in `entries` *and* in `yaml`: one that could
not be projected is stored as a declared rule carrying its reason, never dropped.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `sourceLabel` | string or null | no | Label of the imported source. |
| `guideName` | string | yes | Suggested guide name: the rule set's `title`, else the source label. |
| `description` | string or null | no | The rule set's prose, for the guide's description. |
| `assertionCount` | integer | yes | Assertions the rule set declared. |
| `projectedCount` | integer | yes | Assertions that became evaluable canonical-model rules. |
| `declaredCount` | integer | yes | Assertions recorded as declared-but-unevaluable, each with a reason. |
| `coverage` | number | yes | projectedCount / assertionCount, 0.0-1.0. Reported, never gated on. |
| `yaml` | string | yes | The imported rules as a style-guide YAML document. |
| `resolvedPhase` | string | yes | The phase whose patterns are active (`#ALL` when none was selected). |
| `phases` | array of string | no | Every phase the rule set declares, in document order. |
| `namespaces` | map of string | no | The `ns` prefix bindings the rule set declares. |
| `modules` | array of string | no | Modules spliced in by `include`, in resolution order. |
| `entries` | array of `SchematronImportEntryOut` | yes | One entry per assertion, in document order. |
| `notes` | array of string | no | Document-level notes (rule ceiling reached, assembled modules, ...). |

### `SpectralImportRequest` {#schema-spectralimportrequest}

Import a Spectral ruleset (GOV-1.5, #4431): the document, or a URL to fetch it from.

Exactly one of ``content`` (a pasted document or an uploaded ``.spectral.yaml`` file's
text) and ``url`` must be supplied.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `content` | string or null | no | The `.spectral.yaml` document text (paste or uploaded file). |
| `url` | string or null | no | http/https URL of a `.spectral.yaml` to fetch (SSRF-guarded). |
| `sourceLabel` | string or null | no | Human label for the source (e.g. the uploaded filename), echoed back. |

### `SpectralImportResponse` {#schema-spectralimportresponse}

A translated Spectral ruleset (GOV-1.5, #4431): what mapped, and what did not.

``yaml`` is the ready-to-store custom-rules document — the exact body
``PUT /v1/style-guides/{tenantSlug}/{guideId}/custom-rules`` accepts — and ``builtinRules``
is the matching built-in rule state for ``PUT .../rules``. Nothing is persisted by the
import call itself.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `sourceLabel` | string or null | no | Label of the imported source. |
| `ruleCount` | integer | yes | Rules declared by the source ruleset. |
| `mappedCount` | integer | yes | Rules the importer translated (custom + builtin). |
| `unsupportedCount` | integer | yes | Rules the importer could not translate; each entry carries a reason. |
| `coverage` | number | yes | mappedCount / ruleCount, 0.0-1.0 (1.0 for a ruleset with no rules). |
| `customRuleCount` | integer | yes | Custom rules in `yaml` (disabled imports are reported but not serialized). |
| `yaml` | string | yes | The imported custom rules as a style-guide YAML document. |
| `builtinRules` | array of `SpectralImportBuiltinRuleOut` | no | Built-in rule rows the ruleset resolves to, sorted by ruleId. |
| `entries` | array of `SpectralImportEntryOut` | yes | One entry per source rule, in document order. |
| `extends` | array of `SpectralImportExtendsOut` | no | One entry per `extends` target, in document order. |
| `notes` | array of string | no | Document-level notes (ignored top-level keys, dropped `overrides`, ...). |
