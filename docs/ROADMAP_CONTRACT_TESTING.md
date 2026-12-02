# Roadmap — Contracts: check your payloads against your spec (Contract Testing)

_Drafted 2026-11-30 against `main` @ `4b663c12e` (plus branch `rename-contracts-to-pacts`). Release: **RC10** (see [`RC10_PLAN.md`](RC10_PLAN.md))._
_Status: **issues filed 2026-11-30** (numbers in the tables below). Companion roadmaps: [`ROADMAP_PACTFLOW_PARITY.md`](ROADMAP_PACTFLOW_PARITY.md) (the **Pacts** area) and [`ROADMAP_CONTRACT_AGREEMENTS.md`](ROADMAP_CONTRACT_AGREEMENTS.md)._

**Umbrella:** [#7365](https://github.com/apiome/apiome/issues/7365). **Issue ID prefix:** `SCT` (spec contract testing). Epics `SCT-EPIC-n`, issues `SCT-n.m`.
**GitHub title format:** `apiome: [SCT-<epic>.<issue>] <title>`.
**Recommended labels:** `contracts`, `roadmap-contract-testing`, `rest`, `ui`, `cli`, `openapi`, `arazzo`, `validation`, `automation`, `mvp`, `v2`, `epic`, `documentation`. **Never** `pact`.
**Naming rule:** this feature is **Contracts**. The Pact Broker area is **Pacts**. No screen, command, message or docs page of one uses the other's name; SCT-1.1 enforces it in CI.

---

## 0. Source description (request, verbatim)

> It looks like the Contract tab that was implemented only covers _Pacts_, but there should be _Contract_
> testing, in that a user's contract can be tested against an OpenAPI or Arazzo specification against a project
> in Apiome. If this is in fact the case, we need to focus on the CONTRACT testing side, allowing for users to
> check their own payloads against OpenAPI specs both through the UI and programmatically using the CLI, as it
> looks like the focus was on Pact. Since this looks like what was implemented, and it wasn't fully the
> contracts, the "Contracts" tab in the application should be "Pacts" instead. Contracts will be a separate
> feature that allows for SPECIFIC _contract_ testing, not _Pact_ testing against specs. It will be extremely
> important to distinguish the two.

**Follow-up (2026-11-30):**

> Create the roadmap and let's get the tickets in RC10.

**What this roadmap delivers:** a **Contracts** area and an `apiome contract` command family that take a request, a response, a recording or a sequence of calls a user already has and say — with evidence — whether it fits an operation of a project version (OpenAPI) or a workflow of it (Arazzo). A *contract* here is the user's own set of exchanges they expect to keep working; it can be checked once, saved and re-run against every version, kept in a repository and run in CI. It is not Pact: there are no pacticipants, no broker and no can-i-deploy.

**Sources:** OpenAPI 3.0 / 3.1 and Swagger 2.0 (parameter serialization, media-type and response selection); Arazzo 1.0 (success criteria, runtime expressions, step actions); HAR 1.2; RFC 9110 / 9457; the existing modules listed in §1; prior art for scope only — request / response validators (openapi-core, express-openapi-validator), spec-driven test tools (Schemathesis, Dredd, Specmatic) and traffic-versus-spec tools (Optic capture).

---

## 1. What already exists (do NOT rebuild)

| Capability | Where | Ticket(s) | Reuse in this roadmap |
| --- | --- | --- | --- |
| Validate a JSON or XML payload against **one schema** | `app/schema_instance_validation.py`, `schema_validation_routes.py`, `apiome schema test`, the Versions **Test bench** | IXH-5.1–5.5 | The body validator of SCT-2.2 / 2.3; the *never guessed* verdict rule |
| Examples checked against their schemas | `app/example_conformance.py` | IXH-5.4 | Site walker seeds cases from examples (SCT-3.6) |
| Pact interaction compared with an OpenAPI operation | `app/bidirectional_verification.py` | PFX-2.2 | Shared request / response rules, by extraction (SCT-2.2, 2.3) |
| Contract suite compiled from a spec, run against a live target | `contract_suite*.py`, `contract_runner*.py`, `apiome contract suite`, `apiome verify contract` | ECA-1.1, 2.1, 2.2 | Evidence records and exporters (SCT-3.3); the runner for live mode (SCT-8.4) |
| Evidence export (JUnit, JSON, Markdown) | ECA-1.3 exporters | ECA-1.3 | Every report rendering (SCT-2.5, 3.3, 4.3) |
| Verification targets (SSRF-guarded) and the mutating-request rule | `verification_target*.py`, `provider_verification*.py` | ECA-1.2, CTG-4.3 | Live mode (SCT-8.4) |
| HAR parsing, path templating | `app/har_parser.py`, `app/inferred_spec`, `apiome usage upload` | MFI-32.1, RDG-1.4 | Exchange parsers (SCT-1.3), operation resolution (SCT-2.1) |
| Stored Arazzo workflows; running one against a target | `arazzo_workflow_persistence.py`, `arazzo_workflow_run.py`, `apiome arazzo run` | COA-1.5, 1.7 | Step resolution, success-criteria and runtime-expression evaluators (SCT-4.1, 4.2) |
| Consumer registry and consumer-aware diff | `consumer_contract*.py`, `consumer_impact*.py` | CTG-4.1, 4.2 | Contract → consumer surface (SCT-7.4) |
| Publish pre-checks, check suite, deploy gate | `version_publish_prechecks.py`, GNC-3.1, `deploy_gate*.py` | PFX-7.3, GNC-3.1, CTG-4.5 | Contracts card and `contract-tests` signal (SCT-7.1, 7.2) |
| Mock capture sessions and field usage | apiome-mock capture | PFX-9.1, 9.8 | Cases from the mock (SCT-3.6) |
| Mock redaction rules, secret scanner | apiome-mock, lint | — | Redaction of stored exchanges (SCT-3.7) |
| The Pacts area, its tab row, command block and parity ledger | `components/ade/pact*`, `CommandBlock`, `docs/pact-parity-ledger.json` | PFX-EPIC-5, 8 | Patterns for SCT-EPIC-6 and SCT-6.9 — **patterns only; nothing is shared by name** |

**Gaps this roadmap closes:** there is **no operation-level check** (path, method, parameters, headers, status and body together), **no way to check a payload a user already has** (every existing runner sends its own requests), **no saved contract of a user's own exchanges**, **no check of a recorded sequence against an Arazzo workflow**, and **no Contracts screen or `apiome contract check` command**. Existing GitHub issues were searched for the same feature (`contract testing`, `validate payload`, `conformance`): the nearest are XPC-2.3 (#5737, AsyncAPI consumer-side conformance in `apiome verify`), XPC-5.3 (#5754) and ASP-EPIC-4 (#5938); none covers this, and SCT-8.1 cross-links XPC-2.3.

---

## 2. MVP Definition

A user can:

1. Open **Contracts** in the rail — a separate area from **Pacts** — and **check a payload**: paste or upload a
   request and/or response (JSON, raw HTTP, curl or a HAR), pick a project version, and read whether it fits the
   operation, with each finding showing what the spec expected beside what was sent (SCT-2.1–2.5, 6.1, 6.2).
2. Do the same from a terminal with **`apiome contract check`**, with stable JSON, JUnit and Markdown output and
   exit codes a pipeline can act on (SCT-5.1).
3. **Save a contract** — a named set of exchanges bound to a project and a version policy — edit its cases, run
   it against any version, and read the history of its runs (SCT-3.1–3.3, 3.7, 6.3–6.5).
4. Keep contracts as **files in a repository** and run them in CI with **`apiome contract test`** and the GitHub
   Action (SCT-3.5, 5.2, 5.5).
5. **Check a recorded sequence of calls against an Arazzo workflow** of the project — per step: the operation,
   the success criteria and the values passed between steps — from the page and with `apiome contract trace`
   (SCT-4.1–4.3, 5.4, 6.6).
6. Never confuse the two areas: the names are enforced in CI and one page explains which to use (SCT-1.1).

**Out of MVP (V2):** automatic re-runs on publish and draft changes, the Publish-dialog card, check-suite and
deploy-gate signals, notifications and webhooks, cases generated from examples / HAR / the mock, contract
management commands, MCP tools, offline checks against a local spec file, entry points across the app, workspace
settings, the public check on Browse, XML and binary bodies, AsyncAPI / GraphQL / gRPC, and live mode.

```mermaid
flowchart LR
  U[Your payload<br/>JSON · HAR · raw HTTP · curl] --> X[Exchange]
  X --> E[Check engine]
  V[(Project version<br/>OpenAPI · Arazzo)] --> E
  E --> R[Findings + verdict]
  R --> UI[Contracts ▸ Check]
  R --> CLI[apiome contract check<br/>exit code · JUnit]
  X --> S[(Saved contract)]
  S --> RUN[Run against a version] --> E
  RUN --> H[(Run history)]
  H --> G[Publish card · gates · owners — V2]
```

---

## 3. Epics

| Epic | Title | MVP issues | Issues |
| --- | --- | --- | --- |
| ✅ SCT-EPIC-1 ([#7366](https://github.com/apiome/apiome/issues/7366)) | Foundations and naming | 1.1, 1.2, 1.3, 1.4 | 4 |
| ✅ SCT-EPIC-2 ([#7367](https://github.com/apiome/apiome/issues/7367)) | Check engine for OpenAPI | 2.1, 2.2, 2.3, 2.4, 2.5, 2.7 | 7 |
| ✅ SCT-EPIC-3 ([#7368](https://github.com/apiome/apiome/issues/7368)) | Saved contracts, runs and evidence | 3.1, 3.2, 3.3, 3.5, 3.7 | 7 |
| ✅ SCT-EPIC-4 ([#7369](https://github.com/apiome/apiome/issues/7369)) | Arazzo workflow traces | 4.1, 4.2, 4.3 | 4 |
| ✅ SCT-EPIC-5 ([#7370](https://github.com/apiome/apiome/issues/7370)) | CLI, CI and MCP | 5.1, 5.2, 5.4, 5.5 | 7 |
| SCT-EPIC-6 ([#7371](https://github.com/apiome/apiome/issues/7371)) | Contracts workspace UI | 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.9 | 9 |
| SCT-EPIC-7 ([#7372](https://github.com/apiome/apiome/issues/7372)) | Gates, notifications and the registry | 7.6 | 6 |
| SCT-EPIC-8 ([#7373](https://github.com/apiome/apiome/issues/7373)) | Beyond OpenAPI | — | 4 |

**Size:** 48 issues in 8 epics plus the umbrella (57 tickets); **30 are MVP**.

---

## 4. Epics and detailed issue descriptions

### ✅ SCT-EPIC-1 · [#7366](https://github.com/apiome/apiome/issues/7366) — Foundations and naming

**Goal.** Make room for Contracts beside Pacts: finish the naming, design the area, define the exchange document every later issue reads, and add the permission, scopes and limits.

```mermaid
flowchart LR
  J[JSON exchange] --> X[apiome.contract.exchange/v1]
  H[HAR entry] --> X
  R[Raw HTTP message] --> X
  C[curl command] --> X
  X --> E[Check engine · SCT-EPIC-2]
  X --> S[Saved contract case · SCT-EPIC-3]
  X --> T[Workflow trace step · SCT-EPIC-4]
```

| Issue | Title | Summary | Labels | Par | MVP | Cx | Modules |
| --- | --- | --- | --- | --- | --- | --- | --- |

#### Detailed issue descriptions

**✅ SCT-1.1 · #7374 Finish the Pacts naming and add a naming gate — Complete**
- **Problem:** The 2026-11-30 rename (branch `rename-contracts-to-pacts`) changed every visible label, but left names that will collide with the new feature: the `ContractsPublishGate*` components and the `/contracts-publish-gate` proxy route, the deploy gate and check suite signal called `contracts` (it is the Pact can-i-deploy verdict), `docs/mockups/pacts/`, `scripts/demo/pacts-petstore/`, the `contracts` GitHub label on PFX issues, and lower-case copy such as **Set up contracts** and **Export a contract** on Pact pages. Nothing stops a later PR from mixing the names again.
- **Solution/Scope:** Rename the publish-gate identifiers, files and BFF route to `pacts-publish-gate` (REST path keeps a redirect or alias for one release). Rename the gate / check-suite signal `contracts` to `pacts`, accepting `contracts` as a deprecated alias in requests and reporting both keys for one release (documented in the changelog). Move `docs/mockups/pacts/` to `docs/mockups/pacts/` and `scripts/demo/pacts-petstore/` to `scripts/demo/pacts-petstore/`, fixing every reference. Relabel the PFX issues on GitHub from `contracts` to `pact` only, so the `contracts` label means this feature. Review lower-case copy on Pact pages and say *pact* wherever the thing is a pact (keep the Pact Broker terms *provider contract*, *consumer contract*, `contract_published`). Add a **naming gate** test in `apiome-ui/tests` and `apiome-docs`: files under `pact*` folders and `docs/ship/pact-broker/` may not name the area **Contracts**; files under the new `contracts*` folders and `docs/ship/contracts/` may not say *pact* except in the one explainer page and in links to the Pacts area. Write the explainer page **Contracts and Pacts: which one**.
- **Acceptance Criteria:** No user-visible string in a Pact screen, CLI message, MCP description or docs page calls the area Contracts; the gate signal reads `pacts` and a request using `contracts` still works and is marked deprecated in the response; the naming gate fails on a seeded violation in each direction and passes on the tree; old mockup and demo paths have no remaining references; `yarn docs:check` passes.
- **Parallelism/Dependencies:** Foundation. Starts from the merged rename branch. Blocks SCT-6.1 (the rail id and route `contracts` must be free) and SCT-7.2 (signal name).
- **Technical Stack:** Next.js, FastAPI, Typer, Jest, Docusaurus.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contracts-vs-pacts.mdx` (new, Ship ▸ Contracts); `ship/pact-broker/overview.mdx`, `ship/pact-broker/can-i-deploy.mdx` and `ship/contract-testing-and-ci-gates.mdx` updated for the signal name. Screenshots: Any Pact screenshot whose copy changes (ids `pact-setup`, `pact-export`, `pact-overview`); light + dark. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated; CLI reference regenerated (`apiome-cli/scripts/generate_cli_reference_docs.py`). Release notes: Release note: the signal rename and its alias.

**✅ SCT-1.2 · #7375 Mockups for the Contracts area — Complete**
- **Mockups:** [`docs/mockups/contract-testing/`](mockups/contract-testing/) — [`overview.html`](mockups/contract-testing/overview.html) (SCT-6.1), [`check.html`](mockups/contract-testing/check.html) (SCT-6.2), [`contracts.html`](mockups/contract-testing/contracts.html) (SCT-6.3), [`contract.html`](mockups/contract-testing/contract.html) (SCT-6.4), [`run.html`](mockups/contract-testing/run.html) and [`runs.html`](mockups/contract-testing/runs.html) (SCT-6.5), [`workflow-trace.html`](mockups/contract-testing/workflow-trace.html) (SCT-6.6), [`settings.html`](mockups/contract-testing/settings.html) (SCT-6.8), [`publish-card.html`](mockups/contract-testing/publish-card.html) (SCT-7.1). Each page's **Notes** list the REST routes read, the `apiome contract` command, the states and what is out of MVP.
- **Problem:** PFX epics 5 and 8 showed what happens when screens are built from partial mockups: ten commands had no screen and a second epic was needed. The Contracts area has no design at all.
- **Solution/Scope:** Create `docs/mockups/contract-testing/` in the house style of `docs/mockups/pacts/` (shared `pacts.css` / `.js` copied and renamed): `overview.html` (landing, status strip, table, Start something), `check.html` (check a payload: source tabs, operation picker, result with expected beside actual), `contracts.html` (list), `contract.html` (detail with cases and the case editor), `run.html` (one run), `runs.html` (history), `workflow-trace.html` (trace check), `settings.html`, `publish-card.html` (the Contracts card of the Publish dialog). Each mockup ends with implementation notes: REST routes read, the equivalent `apiome contract` command, empty / loading / error / read-only states, and what is out of MVP. Follow DESIGN.md (one primary action, 14-word descriptions, disabled buttons with a reason).
- **Acceptance Criteria:** Nine mockups render in light and dark; every `apiome contract` command planned in SCT-EPIC-5 is named on a screen and every screen that writes names its command; the mockups are linked from this roadmap and from each UI issue.
- **Parallelism/Dependencies:** Parallel with SCT-1.3 and SCT-2.x. Blocks SCT-EPIC-6.
- **Technical Stack:** Static HTML/CSS in `docs/mockups`.
- **Documentation (Docusaurus):** Pages: n/a (mockups are not site pages). Screenshots: n/a. Reference: n/a. Release notes: n/a.

**✅ SCT-1.3 · #7376 Exchange document format and parsers — Complete**
- **Shipped:** `app/contract_exchange*.py` (core, `_har`, `_http`, `_curl`, `_sources`), byte-for-byte the same code as `apiome_cli/contract_exchange*.py` (AST parity test); schema `app/data/contract_exchange_v1_schema.json` = `apiome_cli/contract_schemas/contract-exchange.v1.json`, served at `GET /v1/contracts/exchange-schema`; shared golden cases in `apiome-rest/tests/golden/contract_exchange/`. The HAR reader mirrors `app/har_parser.py`'s pair and `mimeType` handling but cannot import it (the CLI shares no code with REST) and keeps what that import scrubs. No CLI flags yet: `--request-body` / `--response-body` arrive with SCT-5.1 on top of `exchange_from_body`.
- **Problem:** A user's payload arrives in many shapes: a JSON body copied from a log, a HAR from browser devtools, a raw HTTP message from a proxy, a curl command from a ticket. The engine needs one shape, and the UI, CLI and saved contracts must all agree on it.
- **Solution/Scope:** A versioned JSON document, `apiome.contract.exchange/v1`: `request` (`method`, `url` or `path` + `query`, `headers` as ordered name/value pairs so repeats survive, `body` as `json`, `text` or `base64` with `contentType`) and `response` (`status`, `headers`, `body`), either side optional; `protocol` (`http` in MVP); `operation` hint (`operationId` or method + path template); `name`; `expect` (`valid` | `invalid`, default `valid`, so a negative case can assert that a bad payload is rejected by the spec). A JSON Schema for the document is published with the REST API and embedded in the CLI. Pure parsers into it: a single exchange or an array, HAR 1.2 (reusing `app/har_parser.py`, streaming, entry filters by URL / method / status), raw HTTP/1.1 request and response messages, and a curl command (request only). A body-only input is accepted when the caller names the operation and the direction (`--request-body` / `--response-body` + status). Limits: 2 MiB per body, 5,000 exchanges per document; a larger input is refused with the count.
- **Acceptance Criteria:** Round-trip tests for each parser; duplicate headers, binary bodies, chunked and compressed raw messages, HAR `postData.params` and `content.encoding: base64` are covered by fixtures; an unreadable input is refused with the line or entry index; the schema validates every fixture; the same fixtures pass in REST and CLI (shared golden files).
- **Parallelism/Dependencies:** Foundation; parallel with SCT-1.2 and SCT-1.4. Blocks SCT-2.5, 3.1, 4.1, 5.1.
- **Technical Stack:** Python (pure modules, no I/O), JSON Schema 2020-12.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/exchange-format.mdx` (new, with one example per source). Screenshots: n/a. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated. Release notes: Release note.

**✅ SCT-1.4 · #7377 Permission, API-key scopes, audit and limits — Complete**
- **Shipped:** V467 (`contracts` in `seed_builtin_roles`: Editor view / create / edit; `contracts:check|read|write` in `api_keys_scopes_vocab_ck`); `Resource.CONTRACTS`; the scope allowlist in `app.auth`; `app/contracts_audit.py` (`record_contract_audit`, closed detail keys, no payload) and `app/contracts_limits.py` (check budget `contracts_check_rate_limit_per_minute`, body limit `contracts_check_max_bytes`, check counter); UI **Contracts** row on Roles and the **CI: contract tests** key preset. Every planned route of epics 2–4 (and the SCT-6.8 settings) is a row of **`docs/contracts-permission-matrix.json`** with its permission, scope, audit action, `limits` and `listBounds`; `apiome-rest/tests/test_contracts_permission_matrix.py` fails on a mounted contracts route without a row, and checks a mounted row calls `record_contract_audit` with its action, `enforce_contract_check_budget` + `read_contract_check_body` when `limits: check`, and records its list bounds. **For the REST issues of epics 2–4:** keep the row's method and path (or change row, allowlist and test together), add the list-bounds allowlist entry when the route ships (the allowlist refuses paths not yet in `openapi.json`), and reserve the slugs `check`, `check-trace` and `settings` in SCT-3.1. Restore is audited as `contracts.contract.update` (`change: restore`).
- **Problem:** The new routes need their own permission: a CI key that checks payloads must not be able to publish pacts or versions, and reading a saved contract (which may hold real payloads) is more sensitive than reading a spec.
- **Solution/Scope:** RBAC resource `contracts` (view / create / edit / delete), seeded into the built-in roles through `seed_builtin_roles` (migration: check V### on `origin/main` first). API-key scopes `contracts:check` (stateless checks; needs read access to the project), `contracts:read`, `contracts:write`, and a key preset **CI: contract tests**. Audit events `contracts.contract.create|update|delete`, `contracts.run.create`, `contracts.settings.update` (stateless checks are counted, not audited). Rate limits and body limits for the check routes; the list-bounds allowlist and export-permission style matrices get their rows. The Pact resource `pacts` is untouched.
- **Acceptance Criteria:** Each route of epics 2–4 is classified in the scope tests; a key with only `contracts:check` can check and cannot read a saved contract; the roles screen shows the new resource; audit rows carry actor, contract and run ids and no payload.
- **Parallelism/Dependencies:** Parallel. Blocks the REST issues of epics 2–4 from merging without classification.
- **Technical Stack:** FastAPI, PostgreSQL.
- **Documentation (Docusaurus):** Pages: `workspace/api-keys.mdx` (scopes and preset), `workspace/roles.mdx`, `govern/access-audit.mdx` (new events). Screenshots: `roles` and `api-keys` ids refreshed if the lists change. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated. Release notes: Release note.

### ✅ SCT-EPIC-2 · [#7367](https://github.com/apiome/apiome/issues/7367) — Check engine for OpenAPI

**Goal.** Answer one question with evidence: does this request and this response fit this operation of this project version?

```mermaid
flowchart TD
  X[Exchange] --> O{Resolve operation<br/>server · path template · method}
  O -->|none / ambiguous| U[unchecked, with the reason]
  O --> RQ[Request: path · query · headers · cookies · security · body]
  O --> RS[Response: status · headers · content type · body]
  RQ --> F[Findings: rule code · pointer in the exchange · pointer in the spec · expected · actual]
  RS --> F
  F --> P[Strictness profile + ignore rules]
  P --> V[Verdict: passed · failed · unchecked]
```

| Issue | Title | Summary | Labels | Par | MVP | Cx | Modules |
| --- | --- | --- | --- | --- | --- | --- | --- |

#### Detailed issue descriptions

**✅ SCT-2.1 · #7378 Operation resolution — Complete**
- **Shipped:** `app/contract_check_resolve.py`: `OperationIndex.from_document` (OpenAPI 3.x / Swagger 2.0) or `.from_canonical` (prefers the model's `raw` document, which alone keeps path- and operation-level `servers`); a segment trie, so 5,000 exchanges against 2,000 operations resolve in ~0.03 s. `resolve_exchange(s)` returns a `Resolution` (`matched` · `no-path` · `no-method` · `ambiguous` · `hint-mismatch`; `to_dict()` adds `verdict: unchecked` when unresolved) and `verdict_after_checks` is the one guard that keeps an unresolved exchange from passing. **For 2.2 / 2.3 / 2.5:** `hint-mismatch` still names the hinted operation (the hint wins) and lists what the request resolves to; path-parameter values are returned *as sent* (still percent-encoded, matrix `;name=` / label `.` kept) for 2.2 to deserialize by `style`; a free-form server variable in the base path matches only its default; `base_path` replaces the servers; `match_host` opts in to host matching. `app.inferred_spec.tokenize_path` is now public and shared. Fixtures: `apiome-rest/tests/golden/contract_check_resolve/*.json`.
- **Problem:** A recorded call says `GET https://api.acme.com/v2/pets/42`; the spec says `/pets/{petId}` under a server `https://{region}.acme.com/v2`. Without a reliable match nothing else can be checked, and a wrong match produces nonsense findings.
- **Solution/Scope:** Resolve against the canonical model of a project version (or catalog revision): strip a matching server URL (server variables and defaults honoured; `--base-path` / `base_path` override; host ignored unless asked), match the path against templates with OpenAPI precedence (concrete segments before templated ones), then the method. Reuse the path tokenizer of `app/inferred_spec` so a contract check and a usage event land on the same operation. Outcomes: `matched` (operation id, template, path-parameter values), `no-path`, `no-method` (lists the methods the path has), `ambiguous` (lists candidates), `hint-mismatch` (the caller's hint names another operation). An explicit hint always wins over inference. Swagger 2.0 `basePath` and OpenAPI 3.x path-level `servers` are honoured.
- **Acceptance Criteria:** Fixtures for precedence, trailing slash, percent-encoding, matrix / label path styles, server variables, path-level servers and ambiguous templates; an unresolved exchange is reported `unchecked` with its reason and never `passed`; resolution of 5,000 exchanges against a 2,000-operation spec stays under 1 s.
- **Parallelism/Dependencies:** After SCT-1.3. Blocks 2.2 and 2.3.
- **Technical Stack:** Python, canonical model.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/check-a-payload.mdx` § How the operation is found. Screenshots: n/a. Reference: n/a. Release notes: n/a (lands with 2.5).

**✅ SCT-2.2 · #7379 Request validation — Complete**
- **Shipped:** `app/contract_check_request.py`: `RequestChecker(spec).check(exchange, resolution)` → `RequestCheck` (`findings`, `unchecked`, `checked`, `verdict`); build the checker once per spec. Parameters deserialized by `style` / `explode` in `app/contract_check_styles.py` (path simple/label/matrix, query form/space/pipe/deepObject, header simple, cookie form; values split before decoding), `content`-typed parameters parsed as JSON, `allowReserved` checked on URL queries only. Shared with the pact-versus-OpenAPI comparison by extraction: `app/openapi_request_rules.py` (`UNDECLARED_REQUEST_HEADERS`, `range_matches` / `pick_media` — now most-specific range first and `type/*+suffix` ranges, `text_readings`, `value_at`, `merged_parameters`); `pact_oas_compare` aliases them. Schemas through `ProviderSchemas` (IXH-5.1). Swagger 2.0 via the upgrade hop (`upgrade_swagger2_to_30`) with `SwaggerPointers` mapping every spec pointer back (`app/contract_check_swagger.py`). **For 2.3 / 2.4 / 2.5:** the finding model lives in `app/contract_check_findings.py` (`Finding.of`, `Unchecked`, `RULES` registry with each code's default = balanced severity, `sort_findings`, `verdict_of`, `rule_table`); 2.4 adds profiles / ignore rules on top and 2.3 registers `response.*` codes — a test requires every code on `contract-findings.mdx`. Fixtures: `apiome-rest/tests/golden/contract_check_request/*.json` (each case names `rule` + `pass`; a test requires both forms per `request.*` code, resolvable exchange / spec pointers and no credential in the output).
- **Problem:** The existing validator (IXH-5.1) answers for one schema. A request is more: parameters in four places with `style` and `explode`, a content type that selects the schema, required-ness, and `readOnly` properties that must not be sent.
- **Solution/Scope:** For a resolved operation: required and declared parameters in `path`, `query`, `header` and `cookie`, deserialized by `style` / `explode` / `allowReserved` and `content`-typed parameters, then validated through `app.schema_instance_validation`; undeclared query parameters and headers (finding severity set by the profile, SCT-2.4); request body required-ness; media-type selection including ranges (`application/*`) and `+json` suffixes; body validation with `readOnly` properties treated as not allowed in a request; `application/x-www-form-urlencoded` and `multipart/form-data` field validation with `encoding`; security: whether a credential the operation requires is *present* in the declared place (value never read, never stored). Reuse the request half of the pact-versus-OpenAPI comparison (`app/bidirectional_verification.py`) where the rule is the same, by extracting shared functions rather than copying. OpenAPI 3.0 and 3.1 dialects (`nullable`, `exclusiveMinimum` forms, `const`, `prefixItems`), Swagger 2.0 `in: body` / `formData`.
- **Acceptance Criteria:** A fixture per rule in both a passing and a failing form; every finding carries a pointer into the exchange and into the spec; a body the engine cannot parse for its content type is `unchecked` for the body, not failed; no credential value appears in any finding or log.
- **Parallelism/Dependencies:** After 2.1; parallel with 2.3. Needs 2.4's finding model (develop together).
- **Technical Stack:** Python; `jsonschema` through IXH-5.1.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contract-findings.mdx` (request rules). Screenshots: n/a. Reference: n/a. Release notes: n/a (lands with 2.5).

**✅ SCT-2.3 · #7380 Response validation — Complete**
- **Shipped:** `app/contract_check_response.py`: `ResponseChecker(spec).check(exchange, resolution, mode="provider"|"consumer")` → `ResponseCheck` (`mode`, `findings`, `unchecked`, `checked`, `responseKey`, `verdict`); `select_response` is the status precedence (exact → range in any case → `default`). Provider mode validates in `ProviderSchemas`' request view (schema as written); consumer mode in its response view (`required` lifted, objects closed, `oneOf` read as `anyOf`). `writeOnly` refused and not required in a response; `1xx` / `204` / `304` / `HEAD` never asked for a body; `Content-Length: 0` or an empty body is no body. Failed `oneOf` / `anyOf` reported by the closest branch (discriminator — explicit or implicit mapping — else fewest findings, first on a tie); in consumer mode a discriminated `oneOf` that passed as `anyOf` is re-checked by the named branch. Shared with 2.2 by extraction: `app/contract_check_common.py` (`CheckRun`: add / skip / mark, type coercion, best-reading validation) and `app/contract_check_access.py` (`AccessMarks` for `readOnly` / `writeOnly`); `ProviderSchemas.validate(..., closed=True)` closes one branch checked alone; `SwaggerPointers` now maps response schema / header / `produces` pointers. **For 2.4 / 2.5:** nine `response.*` codes registered (part `status` is new); mode is per check, so 2.5's request needs a `mode` field. Fixtures: `apiome-rest/tests/golden/contract_check_response/*.json` (cases carry `mode`; a test requires both forms per `response.*` code and a case per mode for every mode-dependent code).
- **Problem:** A consumer's stored response is the other half of its contract: if the spec no longer declares that status, that header or that body shape, the consumer breaks.
- **Solution/Scope:** Status lookup with OpenAPI precedence (exact code, range `2XX`, `default`); an undeclared status is a finding. Declared response headers: required-ness and schema. Content-type selection as in 2.2; a response with a body where none is declared, and the reverse. Body validation with `writeOnly` properties treated as not allowed in a response. Two reading modes, chosen per check: **provider** (the response must satisfy the schema — the default) and **consumer** (the stored response lists what the consumer relies on: every field present must exist in the schema with a compatible type, but missing optional fields are fine) so a partial recorded response is a usable contract. `Content-Length: 0`, `204`, `304` and `HEAD` are handled without false findings.
- **Acceptance Criteria:** Fixtures per rule and per mode; `default` is used only when no code or range matches; discriminated `oneOf` bodies report the branch that came closest instead of every branch's errors; the same body checked twice gives byte-identical findings.
- **Parallelism/Dependencies:** After 2.1; parallel with 2.2.
- **Technical Stack:** Python.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contract-findings.mdx` (response rules), `apiome-docs/docs/ship/contracts/check-a-payload.mdx` § Provider and consumer reading. Screenshots: n/a. Reference: n/a. Release notes: n/a (lands with 2.5).

**✅ SCT-2.4 · #7381 Findings, rule codes, strictness profiles and ignore rules — Complete**
- **Shipped:** `app/contract_check_findings.py`: profiles `strict` / `balanced` (default) / `lenient` in `PROFILE_SEVERITIES` (one row per code; `balanced` = the rule's default; strict fails everything, lenient demotes undeclared parameters / Content-Type to `info` and access-marked properties, multipart encoding, response headers and undeclared bodies to `warning`); `apply_profile` changes `severity` only; `Finding.ignored` (`Ignored`: reason, rule index, expires) and `verdict_of` skips ignored findings; `profile_table()` is the machine-readable codes × profiles table (`apiome.contract.rules/v1`). `app/contract_check_policy.py`: `CheckPolicy(profile, ignore)` / `parse_policy` / `parse_ignore_rules` (selectors `code` — code or glob matching a registered code —, `pointer` — `*` one segment, `**` across, `?` —, `operation` — `operationId` or `METHOD /template`; all given must match; `reason` required ≤ 500; `expires` `YYYY-MM-DD`, inclusive, UTC; first live match wins, expired rules fall through and are listed in `expiredIgnores`); `judge_exchange(exchange, resolution, checks, policy)` → `ExchangeVerdict` (`verdict`, `expect`, `profile`, `findings`, `unchecked`, `expiredIgnores`, `rejectedBy` for `expect: invalid`, `reason`). `app/contract_check_rules_doc.py` + `scripts/generate_contract_check_rules_doc.py` write the table into `contract-findings.mdx` (markers `contract-check-rules:begin/end`) and `apiome-docs/static/contracts/contract-check-rules.json`. **For 2.5:** take `profile` and `ignore` through `parse_policy` (raises `PolicyError` → problem details) and build each exchange's report with `judge_exchange`; list `CheckPolicy.expired_rules(today)` in the run summary. **For 2.7:** `tests/test_contract_check_findings.py` holds the registry and drift tests.
- **Problem:** Teams disagree on what counts: is an undeclared query parameter a failure? An extra response field? A report nobody can tune gets switched off, and a report whose codes change between releases breaks every pipeline that parses it.
- **Solution/Scope:** Finding: `code` (stable, namespaced: `request.query.undeclared`, `response.body.schema`, `response.status.undeclared`, …), `severity` (`error` | `warning` | `info`), `part` and JSON Pointer into the exchange, JSON Pointer into the spec, `expected`, `actual` (truncated and never a credential), `message`. Deterministic order. Verdict per exchange: `passed` (no error), `failed`, `unchecked` (nothing could be checked) — *never guessed*, as IXH-5.1 does. Profiles `strict`, `balanced` (default) and `lenient` map each code to a severity; a machine-readable table of codes × profiles is published and drives the docs page. Ignore rules: by code, by exchange pointer glob, by operation, each with a required reason and an optional expiry date; ignored findings stay in the report as `ignored`. A registry test fails when a code is added without a profile row or a docs entry.
- **Acceptance Criteria:** The codes table is generated into the docs and tested against the engine; changing a profile changes severities and nothing else; an expired ignore rule stops ignoring and is reported; findings for a negative case (`expect: invalid`) pass only when at least one error is found, and say which.
- **Parallelism/Dependencies:** With 2.2 and 2.3.
- **Technical Stack:** Python.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contract-findings.mdx` (new: every code, its meaning, its severity per profile, how to ignore one). Screenshots: n/a. Reference: n/a. Release notes: n/a (lands with 2.5).

**✅ SCT-2.5 · #7382 REST: check exchanges against a version — Complete**
- **Shipped:** `POST /v1/tenants/{t}/contracts/check` in `app/contract_check_routes.py` (async; body via `read_contract_check_body`, then `run_in_threadpool`: `versions:view`, `enforce_contract_check_budget`, `count_contract_check`). `app/contract_check_service.py`: `CheckRequestBody` (`spec`, exactly one of `exchanges` / `input` (+ `source`), `profile`, `mode`, `ignore`, `base_path`; `extra=forbid`), `read_exchanges` (SCT-1.3 readers; `LIMIT_EXCEEDED` → 413), `load_spec` (schema-reference grammar + `latest-published` via `db.get_latest_published_revision_id_for_project`, refused for catalog; revision verified against the artifact; checked against `rendered_document(…, KIND_OPENAPI_MEMBERS)` so drafts and `x-private` operations count; no `paths` → 422), `check_exchanges` (report `apiome.contract.check-report/v1`: `exchanges[]` = index, name, request, resolution, `ExchangeVerdict` fields, `responseKey`; `summary` byVerdict / byOperation / byCode / unresolved; `coverage` from `OperationIndex.operations()`; run-level `expiredIgnores`). Time budget `contracts_check_time_budget_seconds` (25 s) checked per exchange → `413 contracts-check-over-time-budget`, never a partial answer; 5,000 exchanges ≈ 1 s. `app/contract_check_report.py`: `negotiate_format(Accept)`; JUnit (testcase per exchange, classname = operation; ECA `xml_text`), Markdown, SARIF (`to_sarif`, rule prefix `apiome-contract-check/`, ignored findings left out, `expect.invalid.accepted` rule). Errors `detail: {code, message, …}` with `contracts-check-*` codes. Goldens: `apiome-rest/tests/golden/contract_check_report/` (`UPDATE_CONTRACT_CHECK_GOLDENS=1`). OpenAPI spliced (1.728.0). **For 3.x / 5.x / 6.x:** call `load_spec` + `check_exchanges` (+ `build_policy`) rather than re-wiring the engine; render with `render_report`; the CLI's `apiome contract check` posts this body.
- **Problem:** The engine has no door. The UI, the CLI, CI and agents all need the same answer from the same place.
- **Solution/Scope:** `POST /v1/tenants/{t}/contracts/check` with a spec reference in the existing grammar (`project/{slug}/{version}` or `catalog/{item}/{revision}`, `latest`, `latest-published` and draft allowed), up to 5,000 exchanges (SCT-1.3 document, or `source: har|http|curl` with the raw text), `profile`, `mode`, `ignore`, `base_path`. Response: per-exchange verdict, resolved operation and findings, plus a summary (counts by verdict, by operation, by code) and `coverage` (which operations of the version the exchanges touched). Nothing is persisted. `Accept: application/junit+xml`, `text/markdown` and `application/sarif+json` render the same report through the ECA-1.3 evidence exporters. Problem-details errors for an unknown reference, an unreadable input and limits. Gated on `contracts:check`.
- **Acceptance Criteria:** Golden tests for JSON, JUnit, Markdown and SARIF; a 5,000-exchange batch answers within the request timeout or is refused with the limit, never half-answered; the route is in the scope and list-bounds matrices; OpenAPI document updated by merge (not regeneration) and version bumped.
- **Parallelism/Dependencies:** After 2.1–2.4 and 1.4.
- **Technical Stack:** FastAPI.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/check-a-payload.mdx` § From the API. Screenshots: n/a. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated. Release notes: Release note + What's new line.

**✅ SCT-2.6 · #7383 More body formats: XML, text and binary — Complete**
- **Shipped:** `app/contract_check_bodies.py`: `plan_body(schemas, side=, body=, media=, media_anchor=, xml_schema=)` → `BodyPlan` (items with schema site and label, problems, skips, `xsd_text`); `CheckRun.apply_body_plan` (in `contract_check_common.py`) turns it into findings for either side, and `run_xml_schema_validation` runs IXH-5.1's `validate_xml_instance` from sync code. Kinds: XML (OpenAPI `xml` object: name / namespace / attribute / wrapped; root element = `xml.name` else the `$ref` component name; undeclared children kept, attributes not), `text/*` (string, or number via `text_readings`), binary (`format: binary|byte`, `contentMediaType`, `contentEncoding`, lengths in bytes / base64 characters; `{}` = any), line JSON (`x-ndjson`, `ndjson`, `jsonl`, `x-jsonlines`, `json-seq`) and `text/event-stream` (WHATWG parsing; `itemSchema` first, JSON `data` `contentSchema`), 1,000 items max. Messages carry the item via `CheckRun.body_noun` (`the response body (line 2)`). A WSDL / XSD revision's grammar reaches the checkers through `CheckSpec.xml_schema` (`load_spec` → `resolve_revision_model`); missing `xmllint` = body unchecked with the reason. Media entries with only `itemSchema` are accepted. Goldens: `apiome-rest/tests/golden/contract_check_bodies/*.json` (cases name their `side`). Two older goldens (a `text/csv` under `*/*`, a `text/plain` response) now pass instead of being unchecked.
- **Problem:** MVP validates JSON and form bodies. SOAP-style and XML APIs, CSV and binary uploads would all read `unchecked`, which is correct but not useful.
- **Solution/Scope:** XML bodies validated through the IXH-5.1 XML path (OpenAPI `xml` object: name, namespace, attribute, wrapped) or an XSD the revision holds; `text/*` against `type: string` constraints (`pattern`, lengths); binary bodies against `format: binary` / `contentMediaType` and size limits; `application/x-ndjson` and `text/event-stream` line by line. Each unsupported media type keeps a named `unchecked` reason.
- **Acceptance Criteria:** Fixtures per format; an XML toolchain that is missing yields `unchecked` with the reason (as `apiome schema test` does), never a pass.
- **Parallelism/Dependencies:** After 2.5.
- **Technical Stack:** Python, the existing XML toolchain.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/check-a-payload.mdx` § Body formats. Screenshots: n/a. Reference: n/a. Release notes: Release note.

**✅ SCT-2.7 · #7384 Conformance corpus for the check engine — Complete**
- **Shipped:** `apiome-rest/tests/fixtures/contract_check/{oas30,oas31,swagger20}/<feature>.json` — 12 features per dialect (the nine named plus `parameters`, `bodies`, `responses` for the rules those miss), 36 fixtures, each with passing and failing cases; goldens in `golden/<dialect>/<feature>.json` (`--update-golden`). Harness `tests/contract_check_corpus.py`, tests `tests/test_contract_check_corpus.py`: every `RULES` code produced, a fixture per feature × dialect, two runs byte-identical, corpus + generated performance fixture (`perf_spec` / `perf_exchanges`: 2,000 operations × 5,000 exchanges) under 60 s (~2 s locally). Cross-check lane: `openapi-core` (0.23.1 / openapi-schema-validator 0.8.1) when installed; 42 disagreements triaged in `crosscheck-allowlist.json` (formats are annotations, discriminator only picks the reported branch, 3.1 readOnly / writeOnly read as 3.0, validator limits on label / matrix, `+json` and type ranges); untriaged or stale ones warn, never fail. CI: `.github/workflows/contract-check-corpus.yml` (path-filtered PRs, `uv run --with openapi-core==0.23.1`, report in the job summary). Developer notes: the corpus README. `apiome-ui/examples` was not needed.
- **Problem:** A validator is only trusted when its edge cases are pinned. Without a corpus, each fix to parameter styles or `oneOf` reporting risks changing verdicts users depend on.
- **Solution/Scope:** `apiome-rest/tests/fixtures/contract_check/`: for OpenAPI 3.0, 3.1 and Swagger 2.0, small specs each exercising one feature (styles, `allOf` / `oneOf` / `anyOf`, discriminators, `nullable`, formats, `additionalProperties`, recursive `$ref`, content negotiation, security), with passing and failing exchanges and golden findings (`--update-golden`). A cross-check lane runs the same exchanges through an independent validator where one is installed and reports disagreements as a triaged allowlist, not a failure. Performance fixture: 5,000 exchanges × 2,000 operations.
- **Acceptance Criteria:** Every rule code of SCT-2.4 is produced by at least one fixture (a test enforces it); goldens are stable across two runs; the corpus runs in under 60 s in CI.
- **Parallelism/Dependencies:** Parallel with 2.2–2.4; lands with or just after 2.5.
- **Technical Stack:** pytest.
- **Documentation (Docusaurus):** Pages: `admin/contribute-to-the-docs.mdx` is not affected; developer notes in the corpus README. Screenshots: n/a. Reference: n/a. Release notes: n/a.

### ✅ SCT-EPIC-3 · [#7368](https://github.com/apiome/apiome/issues/7368) — Saved contracts, runs and evidence

**Goal.** A user's contract is a named set of exchanges they expect to keep working. Store it, run it against any version of the project, and keep what each run found.

```mermaid
erDiagram
  CONTRACT ||--o{ CONTRACT_CASE : has
  CONTRACT ||--o{ CONTRACT_RUN : "is run as"
  CONTRACT }o--|| PROJECT : "is bound to"
  CONTRACT_RUN ||--o{ CONTRACT_RUN_CASE : records
  CONTRACT_RUN }o--|| VERSION : "was checked against"
  CONTRACT_CASE { text name json exchange json expect text operation_hint }
  CONTRACT { text slug text version_policy uuid owner_team_id uuid consumer_id }
```

| Issue | Title | Summary | Labels | Par | MVP | Cx | Modules |
| --- | --- | --- | --- | --- | --- | --- | --- |

#### Detailed issue descriptions

**✅ SCT-3.1 · #7385 Contract, case and binding model — Complete**
- **Shipped:** V468: `contract` (live-unique `slug`, `check` / `check-trace` / `settings` reserved; `project_id NOT NULL` with a composite key and **no** `ON DELETE` action — a soft-deleted project reads `binding: project-deleted`, a permanent project delete is 409 `delete_blocked` on table `contract`; `version_policy` checked; `profile`, `mode`, `ignore_rules`, `owner_team_id` / `consumer_id` (`SET NULL (col)`), `labels`; PFX-1.11 soft-delete columns), `contract_case` (`position` 0–499 unique per contract, deferrable — the 500-case cap is structural; `exchange` holds `protocol` / `request` / `response` only, `name` / `expect` / `operation_hint` are columns; `redactions` JSON pointers), `contract_revision` (write-once trigger, `number` from 1, `content_hash` SHA-256 of the canonical snapshot). `teams_id_tenant_key` added. `app/contract_model.py` (pure: `check_slug`, `parse_version_policy`, `validate_fields` via `parse_ignore_rules`, `prepare_case(s)` with a **required** `redact` callable — `(exchange) -> (exchange, pointers)` — `cases_hash`) and `app/contract_store.py` (`create_contract`, `read_contract` by slug or id, `update_contract` (settings, no revision), `save_cases` (whole list; kept ids stay; identical hash adds no revision; `expected_hash` → `ContractConflictError.current_hash` for `If-Match`), `list_cases`, `list_revisions`, `read_revision`, `delete_contract`, `restore_contract`). Writes do **not** audit: routes call `record_contract_audit`. `test_pact_tenant_isolation_migration` now replays `__contracts?_` migrations. **For 3.2:** wire the SCT-3.7 redactor into every case write (no default exists on purpose); map `contracts-contract-{invalid,too-large,not-found,conflict}` to 422 / 413 / 404 / 409 (412 for a stale `If-Match`). **For 3.3:** reference `contract_revision (id, tenant_id)`.
- **Problem:** A check that stores nothing cannot be repeated when the spec changes. Users need to keep the exchanges they rely on, name them, and say which project and which versions they must hold against.
- **Solution/Scope:** Migration (check V### on `origin/main` first): `contract` (tenant, slug, name, description, project binding, `version_policy`: `pinned:<version>` | `latest-published` | `every-version`, `profile`, `mode`, ignore rules, owner team, optional `consumer_id` from the CTG-4.1 registry, labels, soft delete as PFX-1.11 does it), `contract_case` (ordered; name, exchange document, `expect`, operation hint, tags, enabled), `contract_revision` (write-once snapshot of the cases, content hash, author, message) so a run always names the exact cases it used. Composite tenant keys throughout (the `test_pact_tenant_isolation_migration` rule applies to every new table). Stored bodies pass through SCT-3.7 before they are written. Limits: 500 cases per contract, 2 MiB per body.
- **Acceptance Criteria:** Scratch-DB migration test; cross-tenant access impossible by key; editing cases creates a new revision and keeps the old one readable; deleting a project nulls nothing silently — the contract is kept and reads *project deleted*; soft-deleted contracts restore with their revisions.
- **Parallelism/Dependencies:** After SCT-1.3 and 1.4. Blocks 3.2–3.6.
- **Technical Stack:** PostgreSQL, Python.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/saved-contracts.mdx` § What a contract holds. Screenshots: n/a. Reference: n/a. Release notes: n/a (lands with 3.2).

**✅ SCT-3.2 · #7386 REST: create, read, update and delete contracts — Complete**
- **Shipped:** `app/contract_routes.py` (13 routes under `/v1/tenants/{t}/contracts`, OpenAPI 1.730.0) and `app/contract_service.py`. List: `q`, `project` / `owner` (id or slug), `label`, `verdict` (every contract `never-run` until 3.3 — wire `latest_verdict` and the filter there), `state=deleted`, keyset `cursor`, `limit` ≤ 100. Create takes `cases` or raw `input` (+`source`); case add / `PATCH` / reorder / delete rebuild the whole list for `save_cases`. Reads answer `ETag` = latest revision hash; stale `If-Match` → 412 `contracts-contract-precondition-failed` (with `current_hash`), a race without it → 409. Bound version = `project/{slug}/{pinned | latest-published | latest (every-version)}` via `load_spec`; it feeds `build_redactor` (with the version's `mock_settings` and the tenant scrub policy's entropy flag) and the `advice` (each case resolved; unresolved saved and flagged). A case saved again unchanged keeps its stored redactions; an edited one keeps pointers whose value is unchanged. Restore by id or by the handle it had. Allowlisted: contract read and revision read `single-resource`, cases `bounded-by-parent`.
- **Problem:** The model has no API.
- **Solution/Scope:** `/v1/tenants/{t}/contracts` — list (search, project, owner, verdict, label; bounded pages), create, read, update, delete, restore; `/contracts/{slug}/cases` — list, add (one or many, from any SCT-1.3 source), update, reorder, enable / disable, delete; `/contracts/{slug}/revisions` — list and read. Optimistic concurrency with `If-Match` on the revision hash. Validation on write: each case is resolved against the bound version and the result is returned as advice (a case that resolves to no operation is saved and flagged, not refused).
- **Acceptance Criteria:** Route tests including concurrency (412), limits, permissions and soft delete; list routes are in the list-bounds allowlist; OpenAPI merged and bumped.
- **Parallelism/Dependencies:** After 3.1.
- **Technical Stack:** FastAPI.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/saved-contracts.mdx` § From the API. Screenshots: n/a. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated. Release notes: Release note.

**✅ SCT-3.3 · #7387 Runs, evidence and history — Complete**
- **Shipped:** V469 `contract_run` (per-contract `number`, composite contract / revision keys, `version_id` → versions ON DELETE SET NULL + `version_label`, `spec_sha256`, trigger vocabulary, policy used, `state` running | complete | error with `cases_done`, `report_extra` (coverage, expired ignores), `gate_referenced_at`; immutable once finished by trigger), `contract_run_case` (write-once report entries) and `contract_settings` (`run_keep_count` 200 / `run_keep_days` 180 — the SCT-6.8 route reads and writes it). `app/contract_run_store.py`, `app/contract_run_service.py` (target via `policy_reference` + `load_spec`, revision snapshot cases, chunked `check_exchanges`, report rebuilt from rows for exports through `contract_check_report.render_report`), `app/contract_run_routes.py` (runs, run, run case, status). Jobs: > `contracts_run_inline_max_cases` (100) → 202 on a daemon thread (`run_jobs`, 4 per process, 503 `contracts-run-busy` beyond). Retention + stale-run close on the async-job retention tick. 3.2 `latest_verdict` / list `verdict` filter now read the newest finished run. **For SCT-3.4:** start runs with `trigger` `publish` / `schedule` / `draft-change` (the route only takes `manual` | `cli`). **For SCT-7.1 / gates:** call `contract_run_store.mark_gate_referenced` on a run a gate relied on. **For SCT-6.8:** expose `contract_settings`.
- **Problem:** A team needs to know not only that a contract fails now, but when it started failing, against which version, and to hand the evidence to someone else.
- **Solution/Scope:** `POST /contracts/{slug}/runs` (version override, profile override, `cases` filter) runs every enabled case through SCT-EPIC-2 and stores `contract_run` (contract revision, version checked, spec content stamp, trigger: `manual` | `cli` | `publish` | `schedule` | `draft-change`, actor, verdict, counts, duration) and `contract_run_case` (verdict, resolved operation, findings). `GET …/runs`, `…/runs/{id}`, `…/runs/{id}/cases/{n}`; exports as JUnit, JSON, Markdown and SARIF through the ECA-1.3 exporters; `GET /contracts/{slug}/status` — the latest verdict per version policy target, for badges and gates. Runs are immutable. Retention: last N runs and D days per contract (workspace setting, defaults 200 / 180), pruned by the existing sweep in bounded windows. A run over a large contract is executed as a job with progress when it exceeds the request budget.
- **Acceptance Criteria:** The same contract revision against the same spec stamp gives the same verdict and findings; a run names the exact revision and stamp; exports match goldens; retention never deletes the latest run per version or a run a gate referenced; history query is index-backed at 100,000 runs.
- **Parallelism/Dependencies:** After 3.2 and 2.5.
- **Technical Stack:** FastAPI, PostgreSQL, the evidence exporters of ECA-1.3.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contract-runs.mdx` (new). Screenshots: n/a. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated. Release notes: Release note + What's new line.

**✅ SCT-3.4 · #7388 Version policy: re-run when the spec changes — Complete**
- **Shipped:** V470 `contract_run_queue` (one open row per (contract, version, `content_stamp`) via a partial unique index; `trigger` publish | schedule | draft-change; `state` queued | running | done | skipped | error with `reason`; `run_id` / `schedule_id` composite SET NULL), `contract_event` outbox (`contract.verdict.changed` only; `delivered_at` for the consumer), `contract_run.policy_target` (`latest-published` | `pinned:<v>` | `version:<id>`) + index on `contract_run (revision_id, spec_sha256)`, and `verification_schedule.contract_id` (composite FK, `target_id` / `target_slug` now nullable, CHECK exactly one subject; provider-verification reads filter `contract_id IS NULL`). `app/contract_automation.py`: `enqueue_on_publish` (one `INSERT … SELECT`, publish-route background task `run_on_publish`), `enqueue_draft_changes` (first sighting = `baseline` row, then ≤ 1 per `contracts_draft_debounce_seconds` = 300), `enqueue_due_schedules` (`FOR UPDATE SKIP LOCKED`, latest published version), `claim_queued` / `process_queue_item` (current revision; `duplicate` when the (revision, spec stamp) pair has a non-error run; skips `contract-deleted` / `project-deleted` / `policy-changed` / `no-cases`), the `_contract_automation_sweep` loop in `main.py` (10 s, batch 20, kill switch `APIOME_CONTRACTS_AUTOMATION_ENABLED`), `fail_stale_queue` / `prune_contract_automation` on the retention tick. `contract_run_store.record_verdict_change` runs from `execute_run` for every run (manual ones record `policy_target` too). `app/contract_schedule.py` + `GET/PUT/DELETE /contracts/{slug}/schedule` (OpenAPI 1.732.0; V253 cadence presets and bounds; pinned contracts refused). **For SCT-7.1:** the draft's newest `draft-change` run is the Publish dialog's answer (`policy_target = version:<draft id>`). **For SCT-7.3:** read `contract_event WHERE delivered_at IS NULL` (index `idx_contract_event_pending`), set `delivered_at`; payload carries both verdicts, both run numbers, version label(s), trigger and counts.
- **Problem:** A contract that is only run by hand finds the break after the consumer does.
- **Solution/Scope:** For `latest-published` and `every-version` contracts: on `version.published`, queue a run against the new version; on a draft revision's content-stamp change, queue a debounced run (at most one per contract per draft per 5 minutes) so the Publish dialog (SCT-7.1) has a fresh answer; optional schedule per contract reusing `verification_schedule` (V253). Queue is idempotent on (contract revision, spec stamp): the same pair is never run twice. A new verdict that differs from the previous one for the same policy target raises `contract.verdict.changed` (consumed by SCT-7.3).
- **Acceptance Criteria:** Publishing a version that breaks a bound contract produces a failed run within a minute without anyone asking; identical pairs are deduplicated; a tenant with 1,000 bound contracts does not delay the publish itself (runs are after-commit jobs).
- **Parallelism/Dependencies:** After 3.3. Feeds SCT-7.1–7.3.
- **Technical Stack:** FastAPI background jobs, PostgreSQL.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/saved-contracts.mdx` § When a contract runs. Screenshots: n/a. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated. Release notes: Release note.

**✅ SCT-3.5 · #7389 Contract files: keep contracts in a repository — Complete**
- **Shipped:** `app/contract_file.py` (pure, identical to `apiome_cli/contract_file.py` — parity test): `read_document` (every key checked, unknown key → `ContractFileError` with RFC 6901 `pointer`; defaults `versionPolicy` / `profile` / `mode`), `resolve_cases` (inline exchange, or `$file` → every exchange of a `.json` / `.har` / `.http` file; `expect` / `operation` / `tags` / `enabled` apply to each, `name` only to a one-exchange file; `origins` maps resolved cases to file cases), `check_suite_path` (relative POSIX only, no `..` past the root, no backslash / drive / URL), `build_document` (canonical: fixed key order, defaults left out), `externalize_cases` (zip layout `cases/NNN-<name>.json`). `app/contract_file_service.py`: YAML read as YAML 1.2 core scalars with duplicate keys refused, canonical YAML dump behind `# yaml-language-server: $schema=https://api.apiome.dev/v1/contracts/file-schema`, deterministic zip (fixed timestamps), zip reading in memory (1,000 files, 64 MiB unpacked, member paths checked), `settings_changes` (the file states every setting), `match_previous` (case ids kept by name). `contract_store.import_contract` saves settings + cases in one transaction (`_apply_settings` / `_replace_cases` extracted from `update_contract` / `save_cases`). `app/contract_file_routes.py`: `GET …/{slug}/file?format=yaml|json|zip`, `PUT …/{slug}/file` (`commit`, `message`, `If-Match`; 32 MiB; `contracts-file-invalid` with `pointer` / `file`, `contracts-file-too-large`; audit `change: file-import` only when something changed), public `GET /v1/contracts/file-schema` (`data/contract_file_v1_schema.json`, exchange `$defs` copied and checked against the exchange schema). OpenAPI 1.733.0. CLI: `apiome_cli/contract_file_local.py` (`discover_contract_files`, `load_contract_file` — symbolic links out of the suite refused), `contract_file_schema.py`, `contract_schemas/contract.v1.json`. **For SCT-5.2:** `load_contract_file(path, suite_root=…)` gives `cases` ready for a check. **For SCT-5.3 `push`:** `PUT …/file` imports into an existing contract only — create it first with `POST /contracts`.
- **Problem:** Consumer teams want their contract next to their code, reviewed in pull requests, and checked in CI without clicking anything.
- **Solution/Scope:** `apiome.contract/v1`: `name`, `project`, `versionPolicy`, `profile`, `mode`, `ignore`, `owner`, and `cases` — each inline (SCT-1.3 exchange) or a `$file` reference to a `.json`, `.har` or `.http` file beside it, with `expect`, `operation` and `tags`. A directory of such files is a suite. JSON Schema published for editors (YAML language-server comment documented). `GET /contracts/{slug}/file` exports a contract in the format (bodies inline or as a zip with `$file` references); `PUT /contracts/{slug}/file` imports one, creating a revision whose message names the commit when given. Round-trip is lossless. Canonical formatting so diffs are small.
- **Acceptance Criteria:** Import → export → import is byte-stable; a file with an unknown key is refused with the pointer; `$file` paths cannot leave the suite directory; the schema validates the examples in the docs.
- **Parallelism/Dependencies:** After 3.2. Blocks SCT-5.2 and 5.3.
- **Technical Stack:** Python, JSON Schema.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contract-files.mdx` (new). Screenshots: n/a. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated. Release notes: Release note.

**✅ SCT-3.6 · #7390 Create a contract from what you already have — Complete**
- **Shipped:** `POST /v1/tenants/{t}/contracts/{slug}/cases/from?source=examples|har|capture|tryit` (OpenAPI 1.734.0; `app/contract_seed_routes.py`): the source in the query, its material in the body (a HAR file as it is, or exchange JSON for `tryit`; `url` / `method` / `status` filter a HAR, `session` names a capture session). It answers a review (`apiome.contract.cases-from/v1`) and **stores nothing**: saving is `POST …/cases` with each kept candidate's `case` and the review's `revision_hash` as `If-Match`. `contracts:edit` / `contracts:write`; `capture` also enforces `pacts:view` (what reading a capture session needs); budgeted and counted as kind `cases-from`, not audited; 409 `contracts-cases-from-version-unavailable` when the bound version cannot be read. `app/contract_seed.py` (pure): `candidates_from_examples` (walker via `harvest_declared_examples`, plus a media type's own `example(s)` and a schema's own example behind `$ref`; one case per operation × response example with the request built from parameter and request-body examples; required parameters / headers / body without an example built with `example_value`, the security requirement's credential as the SCT-3.7 placeholder, all listed in `origin.synthesized`; Swagger 2.0 through `upgrade_for_check`), `candidates_from_har` (new `contract_exchange_har.iter_har_entries`, mirrored in apiome-cli: every entry with its exchange or `filtered` / `too-large` / `unreadable`, never ending the walk), `candidates_from_capture` (chaos / rejected / off-spec / non-HTTP calls counted; a credential the mock dropped restored as its placeholder from the call's `redactions`; PFX-9.8 field usage → `reading.mode: consumer` and JSON responses trimmed by `keep_read_fields`), `candidates_from_tryit`, and `review_candidates` (`prepare_case` with the bound version's redactor first, then `check_exchanges`; `in_contract`, `calls`, `summary.skipped` by reason). `har` and `capture` keep one call per operation + status; a call on no operation is `no-operation`; at most 500 candidates, the rest `over-limit`. Limits: `read_contract_cases_body` — `contracts_cases_from_max_bytes` (64 MiB) for `source=har`, the check limit otherwise. `BoundVersion.spec` carries the `CheckSpec`. UI: `components/ade/contracts/ContractFromSourceDialog.tsx` (two steps: source → review; ticks passed cases not yet in the contract; offers the consumer reading), `lib/contracts-from-source.ts`, BFF `lib/contracts-proxy.ts` / `lib/contracts-rest.ts` and `/api/contracts/[slug]/cases/from`, `/api/contracts/[slug]/cases`, `/api/contracts/capture-sessions` (`lib/mock-capture-sessions.ts` is the neutral module that names the capture route). **For SCT-6.3 / 6.4:** mount `ContractFromSourceDialog` on **New contract** and the contract's **Add cases** (`contractSlug`, `projectSlug`; fresh `key` per open). **For SCT-6.7:** pass `tryItCall={tryItExchange(call)}` from Try-it and the mock try-out. A candidate saved through `POST …/cases` is redacted a second time, so a redaction pointer whose value was restored from the spec in the review is not listed again on the stored case.
- **Problem:** Writing exchanges by hand is the barrier to a first contract. The data usually exists already: examples in the spec, a browser recording, calls the consumer made to the hosted mock.
- **Solution/Scope:** `POST /contracts/{slug}/cases/from` with a source: `examples` (one case per operation × example via `app/example_conformance` site walker — seeds a contract that passes by construction and then guards against regressions), `har` (filters; duplicate calls collapsed per operation + status), `capture` (a PFX-9.1 mock capture session of a consumer: its real calls and the mock's answers), `tryit` (the request and response of a Try-it or mock try-out call). Each candidate case is returned with its resolution and verdict for review before saving; redaction (SCT-3.7) applies first. Field-usage reports from PFX-9.8, when present, switch the cases to consumer reading and trim the stored response to the fields read.
- **Acceptance Criteria:** Each source has a fixture and a review response; nothing is saved without an explicit commit call; a 50 MB HAR is streamed and capped with a clear count of what was skipped.
- **Parallelism/Dependencies:** After 3.2; capture source needs PFX-9.1 (done).
- **Technical Stack:** FastAPI.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/saved-contracts.mdx` § Start from examples, a recording or the mock. Screenshots: `contract-from-source` (the review dialog). Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated. Release notes: Release note + What's new line.

**✅ SCT-3.7 · #7391 Redaction of stored exchanges — Complete**
- **Shipped:** `app/contract_redaction.py` (pure): `build_redactor(document=, mock_settings=, entropy_detection=True)` → the SCT-3.1 `Redactor` (`(exchange) -> (exchange, pointers)`); `redact_case_exchange(...)` → `RedactionResult` (`exchange`, `redactions` = `Redaction(pointer, rule, reason)`, `pointers`). Detection reuses `app.mock_capture.redact_exchange` per header / query pair / JSON body (always-on lists, credential-shaped names and values, JWTs, the version's `proxyCapture.redaction` from raw `versions.mock_settings`) plus the spec's `apiKey` carriers (`security-scheme`) and the mock `creditCard` pattern always on (Luhn-filtered unless the version chose it); `app.intake_secret_scrub.scrub_document_text` on query values, JSON string leaves (only when the whole body scans dirty) and text bodies (scrubbed in place to `«redacted»`); base64 bodies stored as sent. Placeholders: `Authorization` keeps its scheme word (`Bearer redacted-token`, `Basic` + base64 `redacted:redacted`), cookie names / `Set-Cookie` attributes kept with `redacted` values, other credentials `redacted-credential`; a declared parameter schema the placeholder fails → its example. Body fields and personal-data query values restored via `pact_generate_scenarios.example_value` over `SpecView.schema_at` (else a value of the original's JSON type). Pointers: `/request/headers/{i}/value`, `/request/query/{i}/value`, `/request/url` (query / userinfo inside a URL), `/<side>/body/json/...`, `/<side>/body/text`. A re-scan that finds anything outside a replaced pointer raises `ContractRedactionError` (`contracts-redaction-incomplete`, a `ContractInvalidError`). Swagger 2.0 read via `upgrade_for_check`. `app/contract_credentials.py` (shared, no import cycle): `is_credential_header`, `is_credential_query` (the mock's always-on lists), `mask_target`. Stateless checks: credential header / query parameter values and **every** cookie value are `secret` (no `actual`, no validator message), credential response headers (`Set-Cookie`) likewise, report `request.target` masked; SCT-2.7 `parameters` goldens regenerated. **For 3.2:** build the redactor from the bound version's rendered document + `mock_settings` (and the workspace's intake entropy setting) and map `contracts-redaction-incomplete` to 422.
- **Problem:** Recorded traffic carries tokens, cookies and personal data. A saved contract must not become a place where secrets are kept and shown to every member with view permission.
- **Solution/Scope:** Before any case is persisted: credential headers and cookies (`Authorization`, `Cookie`, `Set-Cookie`, `X-API-Key`, the operation's declared security parameters) are replaced with a typed placeholder that still satisfies presence checks; the workspace's mock redaction rules (reused, not re-implemented) and the secret scanner are applied to bodies and query values; a field replaced by redaction is restored from the schema's example or a synthesized value of the right type so the case still validates, and the case records which pointers were redacted. Stateless checks (SCT-2.5) redact nothing because they store nothing, but never echo credential values in findings.
- **Acceptance Criteria:** A fixture with a bearer token, a session cookie, an API key in the query and a card number stores none of them; the redacted case passes where the original passed; the redaction list is visible on the case.
- **Parallelism/Dependencies:** With 3.1.
- **Technical Stack:** Python.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/saved-contracts.mdx` § What is stored, and what never is. Screenshots: n/a. Reference: n/a. Release notes: Release note (with 3.2).

### ✅ SCT-EPIC-4 · [#7369](https://github.com/apiome/apiome/issues/7369) — Arazzo workflow traces

**Goal.** Check a recorded sequence of calls against a stored Arazzo workflow: each call fits its step's operation, each step's success criteria hold, and the values passed between steps are the ones the workflow says.

```
 trace (ordered exchanges)             stored workflow (COA-1.5)
 ┌───────────────────────┐            ┌──────────────────────────┐
 │ 1 POST /carts         │──step──────▶ createCart  (operationId) │
 │ 2 POST /carts/{id}/…  │──step──────▶ addItem     inputs: $steps.createCart.outputs.cartId
 │ 3 POST /checkout      │──step──────▶ checkout    successCriteria: $statusCode == 201
 └───────────────────────┘            └──────────────────────────┘
   per step:  operation check (SCT-EPIC-2) + success criteria + data flow + order
```

| Issue | Title | Summary | Labels | Par | MVP | Cx | Modules |
| --- | --- | --- | --- | --- | --- | --- | --- |

#### Detailed issue descriptions

**✅ SCT-4.1 · #7392 Trace document and step mapping — Complete**
- **Shipped:** `app/contract_trace.py` (pure, no database): `parse_trace` / `parse_trace_input` read `apiome.contract.trace/v1` (`workflow` as an id or `{id, revision}`, `inputs`, ≤ 5,000 `steps` that are SCT-1.3 exchanges with an optional `stepId`; unknown keys refused with the location) and a HAR with `HarFilters` as a trace (the workflow is named by the caller). `map_trace(trace, workflow_row, operation_index)` resolves each exchange with SCT-2.1 and matches it to the steps the walk expects next — the next step in order unless an unconditional `onSuccess` action leaves, every `goto` target of the step's `onSuccess` / `onFailure` (or the workflow's `successActions` / `failureActions`), and the step again for a `retry` (default `retryLimit` 1, as the runner) — never evaluating criteria (4.2). Result: `steps` (with `attempt`, `explicit`, `operationMatch`), `unmapped` (`out-of-order`, `no-step`, `after-end`, `unresolved-operation`, `unknown-step`, `ambiguous` with the tied steps, `no-steps`), `missing` (a step a `goto` jumped over is not), `unsupported` (`workflowId` steps and steps naming no operation, passed through). Docs: `workflow-traces.mdx`. **For 4.2:** the mapping keeps each exchange's `Resolution`; the criteria / expression evaluators still need extracting from `arazzo_workflow_run`.
- **Problem:** A workflow is a chain. Checking it needs the calls in order and a way to say which call was which step — a HAR alone does not say.
- **Solution/Scope:** `apiome.contract.trace/v1`: `workflow` (id of a stored COA-1.5 workflow, with the revision reference), `inputs`, and ordered `steps`, each an SCT-1.3 exchange with an optional `stepId`. Mapping when `stepId` is absent: walk the workflow from its first step, match each exchange to the next expected step by resolved operation (SCT-2.1), following `onSuccess` / `onFailure` `goto` and `retry` actions; report `unmapped` exchanges and `missing` steps. HAR input is accepted as a trace (entries in order, with filters). Steps that call another workflow (`workflowId`) are `unsupported` in MVP, as in COA-1.7.
- **Acceptance Criteria:** Fixtures: linear workflow, a retry, a `goto` branch, an out-of-order trace, an extra call, a missing step; mapping is deterministic; ambiguous mappings are reported, never guessed.
- **Parallelism/Dependencies:** After SCT-1.3 and 2.1; parallel with epic 3.
- **Technical Stack:** Python; `app/arazzo_workflow_persistence`, `app/arazzo_workflow_view`.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/workflow-traces.mdx` § The trace file. Screenshots: n/a. Reference: n/a. Release notes: n/a (lands with 4.3).

**✅ SCT-4.2 · #7393 Trace check engine — Complete**
- **Shipped:** `app/contract_trace_check.py` (pure): `check_trace(trace, workflow_row, openapi_document, components=, policy=, mode=, base_path=, today=, xml_schema=)` → report `apiome.contract.trace-report/v1` (`verdict`, `summary`, `steps[]` with `checks` per part, `criteria`, `outputs` names, `findings`, `unchecked`; `order`; `expiredIgnores`). Per mapped step: the SCT-EPIC-2 request / response check through `judge_exchange` (skipped with `workflow.step.operation` when a `stepId` names another operation); `successCriteria` through the runner's `evaluate_criterion` on the recorded response (implicit 2XX when none; an `error` outcome — `xpath`, a missing header, no response — is `unchecked` with the reason); data flow of every parameter, payload leaf and replacement that holds a runtime expression against what was sent (credential headers / query parameters, cookies and secret-named body fields compared but never rendered); declared `outputs` must resolve and feed later steps. Order from SCT-4.1: `out-of-order`, `no-step` / `after-end` → `workflow.order.extra-call` (warning when balanced), `unknown-step`, missing steps; ambiguous / unresolved / unsupported are unchecked. Eight `workflow.*` codes registered in `RULES` with profile rows; `Finding.step`. A retried step is judged by its last attempt (earlier ones `superseded`); a failure a `goto` moved past still fails. `app/arazzo_step_values.py` holds the step-value helpers the runner used privately (parameters, inputs schema, wire form, pointer set, implicit criterion) — the runner imports them. **For 4.3:** load the workflow with `load_arazzo_workflows`, the components with `db.get_arazzo_components`, and the spec with `load_spec`; exporters (JUnit / Markdown / SARIF) do not read the trace report yet.
- **Problem:** `apiome arazzo run` executes a workflow against a live target. Nothing checks a sequence a user *already has* — from a test run, a production trace or a partner — against the workflow the project documents.
- **Solution/Scope:** For each mapped step: (1) the SCT-EPIC-2 check of its exchange against the step's operation; (2) the step's `successCriteria` evaluated against the *recorded* response with the evaluator of `app/arazzo_workflow_run` (simple, regex, JSONPath, XPath) — a step without criteria gets the implicit 2XX check; (3) data flow: every request value the step declares as a runtime expression (`$inputs.*`, `$steps.<id>.outputs.*`, `$response.*`) is evaluated from the trace so far and compared with what was actually sent, finding code `workflow.dataflow.mismatch`; declared `outputs` are evaluated and must resolve; (4) order and completeness from SCT-4.1. Findings reuse the SCT-2.4 model with a `step` pointer. Verdict per step and for the trace. The criteria / expression evaluators are shared with the runner by extraction, not copied.
- **Acceptance Criteria:** Fixtures for each of the four checks, passing and failing; a criterion that cannot be evaluated is `unchecked` with the reason; a trace whose step 2 sends a different id than step 1 returned fails with both values shown.
- **Parallelism/Dependencies:** After 4.1 and 2.2–2.4.
- **Technical Stack:** Python; Arazzo 1.0 runtime expressions.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/workflow-traces.mdx` § What is checked. Screenshots: n/a. Reference: n/a. Release notes: n/a (lands with 4.3).

**✅ SCT-4.3 · #7394 REST: check a trace, and workflow cases in contracts — Complete**
- **Shipped:** `POST /v1/tenants/{t}/contracts/check-trace` (OpenAPI 1.735.0; `app/contract_trace_routes.py`, `app/contract_trace_service.py`): `workflow` (a `project/…` / `catalog/…` version reference — `contract_check_service.resolve_reference_revision`, split out of `load_spec`) + `workflow_id`, the COA-1.5 reads (`load_arazzo_workflows`, `get_arazzo_components`, `get_arazzo_step_operations`); `trace` or `input` (trace JSON or a HAR with `inputs` and `har_*` filters); `spec`, or the one version the steps resolved to (`spec_for_revision`; 422 `contracts-trace-spec-required` for none or several); `versions:view` / `contracts:check`, check budget and body limit, counted as `check-trace`. Report `apiome.contract.trace-report/v1` + `spec` and `workflow`; `app/contract_trace_report.py` renders JUnit (a testcase per checked call + one for order), Markdown (step table) and SARIF (`workflow.*` into the Arazzo ref); goldens in `tests/golden/contract_trace_report`. **Trace cases:** V471 `contract_case.kind` (`exchange` | `trace`, CHECK trace ⇒ `valid` and no hint); a trace case stores its canonical trace in `exchange`, redacted step by step (`contract_model.redact_trace`, pointers `/steps/n/…`), ≤ 500 calls; the revision snapshot carries `kind` only for traces (old hashes unchanged); reads answer `kind` + `trace`; PATCH edits `name`/`trace`/`tags`/`enabled`; advice counts calls that land. Runs: `check_cases` checks trace cases with `check_trace` against the run's version and the workflow at `trace.workflow.revision` (else the run's version; `database_workflow_loader`, cached); the entry keeps `steps`, `order` and flattened `findings`; `summary_of` / `coverage_entries` / the run exports read it; an unreadable workflow ⇒ `unchecked` with the reason. Contract files: inline `kind: trace` cases (`TRACE_CASE_KEYS`; schema `traceCase` / `trace` / `traceStep`), REST and CLI copies identical.
- **Problem:** The trace engine needs its door, and a saved contract should be able to hold a workflow as one of its cases.
- **Solution/Scope:** `POST /v1/tenants/{t}/contracts/check-trace` (workflow reference by project version or catalog revision + workflow id; a trace or a HAR; profile, mode, ignore) — stateless, same report renderings as SCT-2.5 with a step table. `contract_case.kind`: `exchange` | `trace`; trace cases are stored, revisioned, redacted and run exactly like exchange cases, and run records carry per-step results. The workflow reads of COA-1.5 are reused for resolution.
- **Acceptance Criteria:** Goldens for JSON, JUnit and Markdown; a contract mixing exchange and trace cases runs and reports both; scope and list-bounds matrices updated; OpenAPI merged and bumped.
- **Parallelism/Dependencies:** After 4.2 and 3.3.
- **Technical Stack:** FastAPI.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/workflow-traces.mdx` (new). Screenshots: n/a. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated. Release notes: Release note + What's new line.

**✅ SCT-4.4 · #7395 Traces from workflow runs and from the mock — Complete**
- **Shipped:** (OpenAPI 1.736.0, apiome-rest 1.915.0, apiome-cli 0.185.0.) The ECA-1.3 evidence keeps no request/response bytes (only method, path, status and criteria per step), so — agreed with the user — a workflow-run trace is **thin**: `app/workflow_run_trace.py` (pure; byte-identical `apiome_cli/workflow_run_trace.py`, parity test) builds `apiome.contract.trace/v1` from the evidence record — each step with a response, in execution order, `stepId` known, empty `inputs`, `recorded: "status"`; steps with no response are listed as skipped. The trace document (and contract files, both schema copies) accept `recorded: "status"`; `check_trace` then keeps only `request.path.schema` / `response.status.undeclared` from the operation check, leaves criteria / outputs that read `$response.…` or a request header / query / body and all data flow but path parameters **unchecked** ("Not recorded"), and the report carries `recorded`. `POST …/cases/from`: `source=workflow-run&run=<evidence id>` (also `verification_evidence:view`; the run's version must be in the contract's project; `workflow.revision` = `project/{slug}/{version id}`; `404 contracts-cases-from-run-not-found`) and `source=capture&session=…&workflow=<workflowId>` (the session's calls in order, uncollapsed, ≤ 500, no `stepId`) each propose one trace case, redacted and checked with the trace engine (`app/contract_seed_trace.py`). CLI: `apiome arazzo run … --save-trace FILE` (stderr note; refused run writes nothing; unwritable file exits 2). Acceptance tests in `tests/test_workflow_run_trace.py` run the real runner against a mock. No apiome-mock change was needed (capture sessions are read through REST); no UI (the Contracts screens come with SCT-6.x).
- **Problem:** The fastest way to get a correct trace is to run the workflow once and keep what happened.
- **Solution/Scope:** `POST /contracts/{slug}/cases/from` gains sources `workflow-run` (the ECA-1.3 evidence of a COA-1.7 run: each executed step's request and response become the trace, step ids known) and `capture` for a session whose calls map onto a workflow. `apiome arazzo run … --save-trace FILE` writes the trace file locally.
- **Acceptance Criteria:** A run saved as a trace and checked against the same workflow passes; against a workflow whose criteria changed it fails on the changed step.
- **Parallelism/Dependencies:** After 4.3 and 3.6.
- **Technical Stack:** FastAPI, Typer.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/workflow-traces.mdx` § Record a trace. Screenshots: n/a. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated; CLI reference regenerated (`apiome-cli/scripts/generate_cli_reference_docs.py`). Release notes: Release note.

### ✅ SCT-EPIC-5 · [#7370](https://github.com/apiome/apiome/issues/7370) — CLI, CI and MCP

**Goal.** Everything the engine does, from a terminal and a pipeline, with exit codes and reports a build can act on.

```
 apiome contract check   exchange.json | *.har | -      one-off, stores nothing
 apiome contract test    ./contracts | --contract slug  a suite, JUnit / JSON / Markdown
 apiome contract trace   trace.json --workflow id       an Arazzo trace
 apiome contract list | show | push | pull | runs | delete
 apiome contract suite   (ECA-1.1, unchanged)

 exit 0 passed · 9 contract failed · 8 unchecked (with --fail-on-unchecked) · 1 could not run · 2 usage / auth
```

| Issue | Title | Summary | Labels | Par | MVP | Cx | Modules |
| --- | --- | --- | --- | --- | --- | --- | --- |

#### Detailed issue descriptions

**✅ SCT-5.1 · #7396 `apiome contract check` — Complete**
- **Shipped:** (apiome-cli 0.186.0; no REST change.) `apiome contract check [FILE…|-]` in `commands/contract.py`; pure logic in `apiome_cli/contract_check.py`. Each input is read **locally** with the shared SCT-1.3 readers (`parse_exchange_input`, `detect_source` per file, `HarFilters` for HAR inputs only, `exchange_from_body` for `--request-body` / `--response-body --status`) and all inputs are sent as one `exchanges` document — `--har-filter` (`url=` / `method=` / `status=`) and body-only input exist only in those readers, and a refusal names the file, line / entry and reason before anything is sent. `--operation` (operationId or `METHOD /path`) fills the hint of exchanges that name none. `--ignore CODE[:reason]` sends a default reason when none is given (the route requires one). `--json` (local or global) prints the route's report verbatim; `--format junit|md|sarif` is a second request with that `Accept` (to `--out`, or stdout instead of the table; `--json` with `--format` needs `--out`). Exit codes: `EXIT_CONTRACT_FAILED = 9`, `EXIT_CONTRACT_UNCHECKED = 8` (with `--fail-on-unchecked`; failed wins), `1` for 413 / 429 / 5xx / transport, `2` for other 4xx and local usage / input errors. Nothing from an input is printed (the server masks credential targets, SCT-3.7). Tests: `tests/test_contract_check_command.py` (recorded answers = the REST `contract_check_report` goldens + `tests/fixtures/contract_check/*-report.json`; CLI goldens `golden/report.{txt,json}`, `UPDATE_CONTRACT_CHECK_GOLDENS=1`), `tests/test_contract_check_logic.py`.
- **Problem:** The fastest path to an answer for a developer holding a payload is one command. Today `apiome contract` only compiles a suite and `apiome schema test` only knows single schemas.
- **Solution/Scope:** `apiome contract check [FILE…|-] --project P --version V` (or `--catalog`), with `--from json|har|http|curl` (detected by default), `--operation`, `--request-body` / `--response-body --status`, `--profile`, `--mode provider|consumer`, `--ignore CODE[:reason]`, `--base-path`, `--har-filter`. Output: a table per exchange with findings as *expected … but got … at …*, `--json` (stable), `--format junit|md|sarif --out FILE`. Exit codes: `0` passed, new `EXIT_CONTRACT_FAILED = 9` for a failed contract, `8` when something was `unchecked` and `--fail-on-unchecked` is set, `1` could not run, `2` usage / auth — added to `exit_codes.py` and the exit-code reference. The CLI implements no validation: it parses nothing beyond choosing the source and calls SCT-2.5. `apiome contract suite` is unchanged.
- **Acceptance Criteria:** Command tests with recorded REST answers for each source and format; exit codes covered; `--json` shape pinned by a golden; credentials in a HAR are never printed.
- **Parallelism/Dependencies:** After SCT-2.5.
- **Technical Stack:** Typer, Python.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contracts-cli.mdx` (new), `apiome-docs/docs/ship/contracts/check-a-payload.mdx` § From the CLI. Screenshots: n/a. Reference: CLI reference regenerated (`apiome-cli/scripts/generate_cli_reference_docs.py`). Release notes: Release note + What's new line.

**✅ SCT-5.2 · #7397 `apiome contract test` for suites and saved contracts — Complete**
- **Shipped:** (apiome-cli 0.187.0; no REST change.) `apiome contract test [PATH…]` in `commands/contract.py`; pure model, selection and renderings in `apiome_cli/contract_test.py`, REST calls in `apiome_cli/contract_test_run.py`. **Files:** `load_suite` reads every contract file up front (a directory argument is the suite root of its files; an unreadable file exits `2` naming file and pointer before anything is sent); per file, the exchange cases go as **one** `POST …/contracts/check` (named, `tags` / `enabled` stripped; the file's profile, mode and ignore rules) and each trace case as one `POST …/contracts/check-trace` (`workflow` = `trace.workflow.revision` or the checked version, as a stored run does). Version = `--version`, else the policy as `contract_service.policy_reference` reads it (`pinned:<v>` → `<v>`, `every-version` → `latest`, else `latest-published`). `--tag` (any) and `--case` (exact name) select; disabled cases are listed `disabled`, not sent; a `--case` that matches nothing exits `2`. **Saved:** `--contract SLUG…` / `--all --project P` (list paged by `next_cursor`) `POST …/{slug}/runs` with trigger `cli` (+ `version`, `cases` ids from `GET …/cases` when filtered) and poll `GET …/runs/{n}` until not `running` (`--timeout`, 900 s; a run still running is a could-not-run error, the run goes on). **`--record`** — agreed with the user: the REST API cannot ingest results checked elsewhere and runs have no commit / build fields, so it starts a `cli` run of the saved contract with the file's project + exact name (`GET /contracts?project=&q=`), carrying `apiome contract test · <file> · commit <sha> · build <url>` in `message` (commit: `--commit`, the CI variables of `pact_record.detect_commit`, else `git rev-parse HEAD`; build: `--build-url` or `detect_build_url` for GitHub / GitLab / Jenkins / Buildkite / CircleCI / Bitbucket / Azure); the server checks the **saved** cases, so the CLI compares them (and `versionPolicy` / `profile` / `mode`) with the file via `GET …/file?format=json` and warns when they differ; no match is a warning. Output: one block per contract, a **Failures** list (`file › #n case › code: finding`), one summary; `--junit FILE` (a `testsuite` per contract, `testcase` `#<position> <name>` under `classname` = file or handle, no timings — byte-identical across runs; unchecked / disabled = `skipped`, a contract that could not run = one `error` case); `--format md`; `--json` = `apiome.contract.test-report/v1`. Exit: `9` any failed case, else `2` / `1` for a contract that could not run (refused / could not run), else `8` with `--fail-on-unchecked`; 401 / 403 stop the suite; a refused `--record` turns an otherwise passing suite into its refusal's code. Progress lines go to stderr only on a TTY. `refusal_message` / `exit_code_for_refusal` moved into `contract_check.py` for both commands. Tests: `tests/test_contract_test_command.py` (3 × 20 suite with byte-identical JUnit, callbacks shaped as the check report), `tests/test_contract_test_logic.py`. **For SCT-5.5:** run `apiome contract test <path> --junit … --format md` and pass `--record` through.
- **Problem:** CI needs one command that runs everything the repository promises and fails the build with a report the pipeline can show.
- **Solution/Scope:** `apiome contract test [PATH…]` discovers `apiome.contract/v1` files (SCT-3.5), resolves `$file` references locally and checks each contract through SCT-2.5 / 4.3 without saving anything; `--contract SLUG…` / `--all --project P` instead start a stored run (SCT-3.3) and wait for it. `--version` overrides the policy (for example the draft of the pull request's branch); `--tag`, `--case`; `--junit FILE`, `--json`, `--format md` (ready for a pull-request comment); `--record` stores the local run as a run of the matching saved contract (trigger `cli`, with commit and build URL). Exit codes as SCT-5.1. Progress on a TTY, quiet in CI.
- **Acceptance Criteria:** A suite of 3 contracts × 20 cases runs with one summary and a JUnit file whose test names are stable across runs; a failing case names file, case and finding; `--record` creates a run visible in the API.
- **Parallelism/Dependencies:** After 5.1, 3.5 and 3.3.
- **Technical Stack:** Typer.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contracts-cli.mdx`, `apiome-docs/docs/ship/contracts/contracts-ci.mdx` (new). Screenshots: n/a. Reference: CLI reference regenerated (`apiome-cli/scripts/generate_cli_reference_docs.py`). Release notes: Release note + What's new line.

**✅ SCT-5.3 · #7398 `apiome contract list | show | push | pull | runs | delete` — Complete**
- **Shipped:** (apiome-cli 0.188.0; no REST route change.) Commands in `commands/contract_saved.py`, registered on the `contract` group; shared logic in `apiome_cli/contract_manage.py`. `list` (REST filters + `--search/-q`, `--deleted`, `--limit` following `next_cursor`), `show SLUG` (contract, cases, `…/status`), `push [PATH…]` (**the file name is the handle**: `checkout.contract.yaml` → `checkout`; diff against `GET …/file?format=json` read like a local file — settings + cases matched by name, `+` / `~` / `-`, reorder; 404 → `POST /contracts` (settings only) then `PUT …/file` with every case inline, `$file` cases resolved locally; nothing changed → no write; `--dry-run`, `--message`; a refused file does not stop the others), `pull SLUG… --out DIR` (`--format yaml|json` → `<slug>.contract.<ext>`, server bytes; `files` → the export zip unpacked into `DIR/<slug>/`, member paths checked, stale `cases/*.json` removed; asks before replacing a changed file unless `--yes`), `runs [list] SLUG` (`--verdict`, `--trigger`, `--version`, `--limit`), `runs show SLUG NUMBER` (`--format junit|md|sarif [--out]` via `Accept`; a run is addressed by contract + number — the mockup's `runs show ID` has no REST route), `delete SLUG… [--reason]` (asks unless `--yes`), `restore ID|SLUG`. **Recorded answers:** `apiome-rest/tests/test_contract_cli_answers_db.py` records the real routes' answers (ids / times normalized) into `apiome-cli/tests/fixtures/contract_saved/` with `RECORD_CONTRACT_CLI_ANSWERS=1` and otherwise fails when they drift; `apiome-cli/tests/test_contract_saved_command.py` replays them (pull → `push --dry-run` = no change for yaml, json and files). **For SCT-6.9:** add `list`, `show`, `push`, `pull`, `runs`, `runs show`, `delete`, `restore` to the parity ledger when it exists (no Contracts ledger on `main` yet).
- **Problem:** Everything the Contracts area does must be scriptable, and contract files in a repository need a way to and from the workspace.
- **Solution/Scope:** `list` (filters as the REST list), `show SLUG` (cases, policy, latest verdicts), `push PATH…` (create or update from files; `--message`, `--dry-run` shows the case diff), `pull SLUG… --out DIR` (files, bodies inline or as `$file`), `runs SLUG` / `runs show ID` (with `--format junit|md`), `delete` / `restore`. Every command is added to the UI ↔ CLI parity ledger (SCT-6.9).
- **Acceptance Criteria:** Each command has tests with recorded answers; `pull` then `push --dry-run` reports no change; destructive commands ask unless `--yes`.
- **Parallelism/Dependencies:** After 3.5 and 3.3.
- **Technical Stack:** Typer.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contracts-cli.mdx`. Screenshots: n/a. Reference: CLI reference regenerated (`apiome-cli/scripts/generate_cli_reference_docs.py`). Release notes: Release note.

**✅ SCT-5.4 · #7399 `apiome contract trace` — Complete**
- **Shipped:** (apiome-cli 0.189.0; no REST change.) `apiome contract trace FILE|-` in `commands/contract.py`; pure logic in `apiome_cli/contract_trace.py`. `--project|--catalog` + `--version` name the version that stores the workflow (`workflow` reference); `--spec` names the OpenAPI version when the steps call several. `--from trace|har` (detected: a top-level `log` member is a HAR): a trace document is sent as `trace`; a HAR as raw `input` with `workflow_id` (required), `--inputs FILE` and `--har-filter` → `har_urls` / `har_methods` / `har_statuses`. Profile / mode / `--ignore` / `--base-path` / `--format junit|md|sarif --out` / `--json` / `--fail-on-unchecked` and the exit codes (9 / 8 / 1 / 2) are those of `contract check` (same `_post_check` / `exit_code_for_report`). Output: step table (call, step + attempt, operation, criteria `passed 1/2`, data flow, verdict; retried calls `superseded`), findings (the server's messages, order findings included), summary. JUnit / Markdown / SARIF are the server's renderings (a testcase per call + one for the order). Help text cross-links `apiome arazzo run`. Tests: `tests/test_contract_trace_command.py` (server's trace golden + `tests/fixtures/contract_trace`).
- **Problem:** The Arazzo half needs the same one-command path as the OpenAPI half.
- **Solution/Scope:** `apiome contract trace FILE --project P --version V --workflow ID` (or `--catalog`), `--from trace|har`, the profile / mode / ignore / format options of SCT-5.1, and a step table: step, operation, criteria passed, data-flow verdict. Exit codes as SCT-5.1. Help text cross-links `apiome arazzo run` (which *executes* a workflow) so the two are not confused.
- **Acceptance Criteria:** Command tests for a passing and a failing trace; JUnit has one test per step.
- **Parallelism/Dependencies:** After SCT-4.3 and 5.1.
- **Technical Stack:** Typer.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contracts-cli.mdx`, `apiome-docs/docs/ship/contracts/workflow-traces.mdx` § From the CLI. Screenshots: n/a. Reference: CLI reference regenerated (`apiome-cli/scripts/generate_cli_reference_docs.py`). Release notes: Release note.

**✅ SCT-5.5 · #7400 GitHub Action and CI recipes — Complete**
- **Shipped:** (contract-action 0.1.0, apiome-cli 0.190.0; no REST change.) `contract-action/` (composite action like `pact-action/`): `action.yml` → `install_cli.sh` (get.apiome.dev unless `apiome` is on PATH) → `entrypoint.sh` → `actions/upload-artifact@v7` of the JUnit file (`if: always()`). Inputs `path` (lines, default `contracts`) **or** `contracts` (handles → `--contract`) **or** `project` (`--all --project`), `version`, `profile`, `fail-on-unchecked`, `record` (files only), `api-key` / `tenant` / `base-url` (diff-action's names; fall back to `APIOME_API_KEY` / `APIOME_TENANT_ID` / `APIOME_BASE_URL`, else `https://api.apiome.dev`), `junit`, `upload-junit`, `artifact-name`, `comment`, `comment-id`, `github-token`, `install`, `cli-version`. Runs `apiome contract test … --junit <ws>/<junit> --format md` in the workspace with credentials in the env (`APIOME_LOAD_DOTENV=0`); a stored run (`record` / saved) gets `--commit` = PR head SHA and `--build-url` = the run. Body (`apiome-contract-comment.md`) = the CLI's Markdown (heading, table, **Failures** `file › #n case › finding`) + context line (suite, commit, version, profile) + exit meaning + stderr `<details>` (the CLI's "Wrote the JUnit report" line dropped); appended to the job summary and upserted as a sticky comment via `diff-action/sticky_comment.sh` (marker `<!-- apiome-contract-action:contract-test[:id] -->`). Exits with the CLI's code (0/9/8/1/2); input refusals exit `2` before anything is sent. Outputs `exit-code`, `verdict`, `report-path`, `comment-path`, `junit-path`. `lib.sh` sources `pact-action/lib.sh` for `set_output` / `bool_input` / `input_lines`. **`--profile`** — agreed with the user: the issue's `profile` input had no CLI flag, so `apiome contract test --profile strict|balanced|lenient` was added (overrides each file's profile in the check bodies, sent as the run body's `profile` for `--record` / `--contract` / `--all`; a profile difference is then not drift). Recipes (`recipes/.gitlab-ci.yml`, `bitbucket-pipelines.yml`, `Jenkinsfile` (docker agent), `azure-pipelines.yml` (container job + PublishTestResults)) run in `ghcr.io/apiome/diff-action` and are embedded byte for byte in `contracts-ci.mdx` (`{/* recipe:contract-<ci> */}`). Tests: `contract-action/tests/` (`test_entrypoint.sh`, `test_lib.sh`, `test_install_cli.sh`, `test_ci_recipes.sh` — each recipe job against a stub CLI). Workflow `.github/workflows/contract-action.yml`: shell tests, recipe matrix, and `fixture-stack` — `tests/stack/stack.sh up` (compose `rest` on free ports under its own project; the image carries the import worker REST-from-source lacks), `apiome import openapi tests/stack/openapi.yaml` as draft `contract-action-fixture` 1.0.0 with the dev seed key, then `uses: ./contract-action` on `tests/stack/passing` (must pass) and `tests/stack/failing` (`continue-on-error`; `check_outcomes.sh` asserts exit 9 and the failing case in `comment-path`). Docs page `reference/ci/contract-action.md` generated from the README (`ACTION_PAGES` + `repo-links.mjs`).
- **Problem:** A check only protects a team when it runs on every pull request.
- **Solution/Scope:** A `contract-action/` directory built like `diff-action/` and `pact-action/`: inputs `path` or `contracts`, `project`, `version`, `profile`, `fail-on-unchecked`, `record`; installs the CLI, runs `apiome contract test`, uploads the JUnit file, writes a job summary and keeps one sticky pull-request comment (reusing `diff-action/sticky_comment.sh`). Recipes for GitLab CI, Bitbucket Pipelines, Jenkins and Azure Pipelines using the container image. The docs action page is generated from the README (`sync:action-pages`). Example repository layout: `contracts/*.contract.yaml` beside the consumer's code.
- **Acceptance Criteria:** The action's own tests (as `pact-action/tests`) pass; a sample workflow in this repository runs it against a fixture stack in CI; a failing contract fails the job and the comment lists the failing cases.
- **Parallelism/Dependencies:** After 5.2.
- **Technical Stack:** Bash, GitHub Actions, Docker.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contracts-ci.mdx`, `reference/ci/contract-action.md` (generated). Screenshots: n/a. Reference: Action page regenerated (`yarn workspace apiome-docs sync:action-pages`). Release notes: Release note + What's new line.

**✅ SCT-5.6 · #7401 MCP tools for contract checks — Complete**
- **Shipped:** (apiome-mcp 0.21.0, apiome-rest 1.916.0, OpenAPI 1.737.0, apiome-db V472.) `apiome-mcp/src/apiome_mcp/contract_tools.py` registers `contract_check`, `contract_trace_check`, `contract_list`, `contract_get`, `contract_run_get` and `contract_run_start` (toolset `contract` in `app/mcp_tool_registry.py`) over `app/mcp_contract_routes.py` (`POST /v1/internal/mcp/contracts/{check,check-trace,list,get,run-get,run-start}`, internal token). Each route acts as the key's owner (`mcp-contract-key-unknown` / `-has-no-owner`) and calls the REST handler, so permissions (`versions:view` checks, `contracts:view` reads, `contracts:create` run), codes, the check budget and body limit are the public routes'. Reports are bounded (`max_entries` 25 / 100, failures first, `entriesTotal` / `entriesTruncated`; coverage lists unreached operations only); `contract_get` summarises cases without payloads. **The switch:** V472 `contract_settings.agent_run_start` (default off, also with no row); `contract_run_start` is refused `403 mcp-contract-agent-action-off` and audited as the new `contracts.agent.refused` (target `contracts/agent`); a started run is a `manual` run audited `contracts.run.create` with a message saying an agent started it (no `agent` trigger: the vocabulary is unchanged). `docs/contracts-permission-matrix.json` `mcpTools` rows + `tests/test_contracts_mcp_matrix.py` (every tool mirrors a REST row, is registered, never says *pact*). **For SCT-6.8 (#7410):** `GET|PUT …/contracts/settings` must read and write `agent_run_start` (the Agents switch, audited as `contracts.settings.update` with `fields`); until it ships the switch can only be set in the database.
- **Problem:** Agents write client code against Apiome specs; they should be able to prove a request they built fits the operation before suggesting it.
- **Solution/Scope:** Tools `contract_check` (exchange + spec reference → verdict and findings), `contract_trace_check`, `contract_list`, `contract_get`, `contract_run_get`; `contract_run_start` only when the workspace allows agents to start runs (a switch on Contracts ▸ Settings, off by default, modelled on the Pacts agent switches). Read tools need `contracts:read`, checks `contracts:check`. Tool descriptions never say *pact*.
- **Acceptance Criteria:** Tool tests and regenerated MCP reference; governance matrix rows; the switch is honoured and audited.
- **Parallelism/Dependencies:** After 2.5 and 3.3.
- **Technical Stack:** Python (apiome-mcp).
- **Documentation (Docusaurus):** Pages: `reference/mcp/tools.md` (generated); `bring-in/agent-access.mdx` mentions the switch. Screenshots: n/a. Reference: MCP reference regenerated. Release notes: Release note.

**✅ SCT-5.7 · #7402 Offline checks against a local spec file — Complete**
- **Shipped:** (apiome-rest 1.917.0, OpenAPI 1.738.0, apiome-cli 0.191.0.) No new route: `POST …/contracts/check` takes `spec_document` instead of `spec`, and `…/check-trace` takes `workflow_document` / `spec_document` instead of `workflow` / `spec` (`app/contract_local_document.py`: `{name, content}` or `{name, archive (base64 zip/tar), root?}`). `app/contract_local_spec.py` reads them in memory — **agreed with the user:** OpenAPI imports really run on the apiome-ui tsx worker (DB rows), so the local path is the Python import adapter `OpenApiImportSource` (overlays, split-file bundling, normalize) → `OpenApiEmitter` 3.2; Swagger 2.0 goes through `contract_check_swagger.upgrade_for_check` first (the Python Swagger normalizer drops body params, security, `x-nullable`, `collectionFormat`). Archives use `archive_intake.unpack_archive`. Arazzo: `ArazzoImportSource` → `build_workflow_rows`, components from the model extras; a `workflow_document` needs `spec` / `spec_document` (`contracts-trace-spec-required`). Report `spec.ref` `local/{name}`, `kind: local`, `sha256`; trace `workflow.revisionId: null`. Limits: `contracts_check_spec_max_bytes` 5 MiB (`413 contracts-check-spec-too-large`), `422 contracts-check-spec-document-invalid`, the check budget as before. **Same findings:** `tests/test_contract_local_spec.py` runs the SCT-2.7 corpus through it — OAS 3.x entries equal their goldens in full, Swagger 2.0 in verdicts and codes (pointers name the 3.0 rewrite); the trace fixture equals the stored workflow's report; a route test asserts no database call. CLI: `apiome_cli/contract_local_spec.py` (`read_local_document`: one file as text; a file with relative `$ref`s → its folder zipped (json/yaml only, no VCS / node_modules) with the file as root; a folder zipped; an archive as is). `contract check --spec` (instead of `--project/--catalog/--version`), `contract trace --arazzo` (needs `--spec`) and `--spec` read as a file when the path exists (**agreed with the user**), `contract test --spec/--arazzo` (not with `--version`, `--record`, `--contract`, `--all`). MCP `contract_check` still takes a reference only.
- **Problem:** During development the spec that matters is the one in the working tree, not yet imported.
- **Solution/Scope:** `--spec FILE` uploads the document with the request to a variant of SCT-2.5 that normalizes it in memory (the existing import normalizer, nothing persisted) and checks against it; the same for `contract test` and `contract trace` (with `--arazzo FILE`). Size and rate limits; multi-file specs through the archive-intake path.
- **Acceptance Criteria:** A local file and the same file imported as a version give identical findings; nothing is written to the workspace.
- **Parallelism/Dependencies:** After 5.1.
- **Technical Stack:** FastAPI, Typer.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contracts-cli.mdx` § Check against a local file. Screenshots: n/a. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated; CLI reference regenerated (`apiome-cli/scripts/generate_cli_reference_docs.py`). Release notes: Release note.

### SCT-EPIC-6 · [#7371](https://github.com/apiome/apiome/issues/7371) — Contracts workspace UI

**Goal.** A Contracts area in the rail, beside Pacts, where a user checks a payload, keeps contracts, reads runs and checks workflow traces. Every screen shows its command. **Mockups:** [`docs/mockups/contract-testing/`](mockups/contract-testing/) (SCT-1.2).

```
 Ship ▸ Contracts                                   Ship ▸ Pacts  (unchanged)
 ┌───────────────────────────────────────────────────────────────────────────┐
 │ Contracts                                   [Check a payload] [New contract]│
 │ Overview · Check · Contracts · Runs · Workflows · Settings                 │
 ├───────────────────────────────────────────────────────────────────────────┤
 │ NEEDS YOU  2 failing on 3.1.0-draft   1 never run                          │
 │ Contract        Project      Policy            Last run     Verdict        │
 │ Mobile checkout payments-api latest published  2 min ago    ● Failed 2/14  │
 └───────────────────────────────────────────────────────────────────────────┘
```

| Issue | Title | Summary | Labels | Par | MVP | Cx | Modules |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SCT-6.3 · [#7405](https://github.com/apiome/apiome/issues/7405) | Contracts list and new contract | List, search and create contracts; import contract files. | contracts, ui, mvp | Y | Y | M | apiome-ui (`/ade/dashboard/contracts/contracts`, `/new`) |
| SCT-6.4 · [#7406](https://github.com/apiome/apiome/issues/7406) | Contract detail and case editor | One contract: its cases, their verdicts, the editor for a case, revisions and settings. | contracts, ui, mvp | Y | Y | L | apiome-ui (`/ade/dashboard/contracts/contracts/[slug]`) |
| SCT-6.5 · [#7407](https://github.com/apiome/apiome/issues/7407) | Run result and run history | Read one run case by case, and every run of the workspace. | contracts, ui, mvp | Y | Y | M | apiome-ui (`/ade/dashboard/contracts/runs`, `/runs/[id]`) |
| SCT-6.6 · [#7408](https://github.com/apiome/apiome/issues/7408) | Workflow trace check page | Upload a trace or HAR, pick a workflow, read the step-by-step verdict. | contracts, ui, arazzo, mvp | Y | Y | M | apiome-ui (`/ade/dashboard/contracts/workflows`) |
| SCT-6.7 · [#7409](https://github.com/apiome/apiome/issues/7409) | Entry points from the rest of the app | Open a check from an operation, the Test bench, Try-it, the mock and a catalog item. | contracts, ui, v2 | Y | N | M | apiome-ui (versions spec viewer, Test bench, Try-it, mock try-out, catalog detail, project page) |
| SCT-6.8 · [#7410](https://github.com/apiome/apiome/issues/7410) | Contracts settings | Workspace defaults: profile, reading mode, retention, ignore rules, agents. | contracts, ui, rest, v2 | Y | N | S | apiome-ui (`/ade/dashboard/contracts/settings`), apiome-rest |
| SCT-6.9 · [#7411](https://github.com/apiome/apiome/issues/7411) | UI ↔ CLI parity ledger for Contracts | Every `apiome contract` command has a screen and every screen that writes has a command, enforced in CI. | contracts, ui, cli, testing, mvp | Y | Y | S | docs/contract-parity-ledger.json, apiome-ui/tests, apiome-cli |

#### Detailed issue descriptions

**✅ SCT-6.1 · #7403 Rail item, landing page and tab row — Complete**
- **Shipped:** rail item `contracts` (`clipboard-check`) above Pacts; `/ade/dashboard/contracts` (`components/ade/contractsOverview/`, `lib/contracts-overview.ts`) reads `GET /api/contracts` (validated list pass-through) and `GET /api/contracts?summary=1` (the list paged into counts, at most 1,000). `CONTRACT_TESTING_TABS` holds all six tabs with a `shipped` flag; only shipped ones are drawn, so SCT-6.2–6.8 each set their tab's flag. Until those screens land, every way in and row action opens its `apiome contract` command. The explainer's link label lives in `src/app/utils/docsLinks.ts` (`AREA_EXPLAINER_DOC`) because the naming gate refuses it in a Contracts file.
- **Problem:** The feature needs a home that is visibly not Pacts.
- **Solution/Scope:** Rail item **Contracts** (id `contracts`, route `/ade/dashboard/contracts`, its own icon — not the Pacts handshake) directly above **Pacts** in Ship. Landing per `docs/mockups/contract-testing/overview.html`: status strip (failing, never run, cases that resolve to no operation), facts line, table of contracts (project, policy, last run, verdict, owner) with search and filter chips kept in the address, **Start something** (check a payload, new contract, import contract files, the CLI command), first-run state that explains Contracts in two sentences and links **Contracts and Pacts: which one**. Tab row `ContractTestingTabs`: Overview · Check · Contracts · Runs · Workflows · Settings. BFF proxy routes validate parameters before REST, as the Pacts ones do. Not feature-flagged (see Open questions).
- **Acceptance Criteria:** Unit and component tests; a11y fixture dump; the Pacts area is unchanged and both rail items highlight only on their own routes; the naming gate (SCT-1.1) passes; first-row and page-header gates pass.
- **Parallelism/Dependencies:** After SCT-1.1, 1.2 and 3.2 (the table reads saved contracts; until 3.3 the verdict column is empty).
- **Technical Stack:** Next.js, React, Tailwind, Jest.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contracts-overview.mdx` (new, hub of the section) and a `_category_.json` for Ship ▸ Contracts. Screenshots: `contracts-overview`, `contracts-overview-empty`. Reference: n/a. Release notes: Release note + What's new line.

**✅ SCT-6.2 · #7404 Check a payload page — Complete**
- **Shipped:** (apiome-ui 0.760.0; no REST change.) `/ade/dashboard/contracts/check` (`components/ade/contractsCheck/`, `lib/contracts-check.ts`, `lib/contracts-check-payload.ts`); the **Check** tab is on (`shipped: true`) and the landing's **Check a payload** (header, empty state, Start something) links the page. BFF `POST /api/contracts/check` streams the body to SCT-2.5 (`forwardSeedRequest`), so REST validates it. **Against:** projects (`/api/projects`), versions with drafts (`/api/versions?projectId=`), operations read from the revision document (`loadRevisionDocument`), picked in a searchable box (`<datalist>`; operationId, or `METHOD /path`). **Payload:** *Request and response* → one `apiome.contract.exchange/v1` exchange (`buildExchange`; Monaco body editors, JSON linted, body findings as markers under owner `contracts-check`); *Paste* → detected with REST's rules (`detectPaste`), exchange JSON sent as `exchanges`, curl / raw HTTP / HAR sent as `input` + `source`; *Upload* → one HAR (entries listed in a windowed table, filtered, ticked; the capture is rebuilt with only the chosen entries) or exchange files; 5,000-exchange cap client-side. **Result:** verdict, resolved operation, tiles, findings grouped by part with the spec fragment (`specFragment`) beside `actual`, a windowed batch list, ambiguous → candidate buttons (re-check with the hint), no-method → the path's methods, REST refusal as one banner. **Ignore with a reason** adds a rule to this check's `ignore` and re-runs. **Save as a contract case** (needs `contracts:edit`): picker over `GET /api/contracts?project=`, `POST /api/contracts/{slug}/cases`. Address keeps `project`, `version`, `operation`, `profile`, `mode`, `source`; payloads live in component state only. **Limits, for SCT-6.3 / 6.4 / 6.7:** the operation picked by hand is applied to exchanges the page holds (form, exchange JSON, exchange files) — REST's check body has no `operation` field, so curl / raw HTTP / HAR input resolves from its own request; saving a case is offered for the same held exchanges only; the picker has no *New contract…* (it shows `apiome contract push` when the project has none) — add it with SCT-6.3; **Open in the spec** opens the project's versions (no operation deep link exists; SCT-6.7). The case editor of SCT-6.4 can reuse `FormSource` / `BodyEditor`. Screenshots `contracts-check`, `contracts-check-result`, `contracts-check-har` are fixture-backed.
- **Problem:** This is the feature's headline: a user with a payload gets an answer in the browser in under a minute, without saving anything.
- **Solution/Scope:** Per `check.html`: (1) **Against** — project, version (drafts included) and, optionally, the operation (searchable; *Detect from the request* is the default); (2) **Your payload** — tabs *Request and response* (structured form: method, URL, headers, body editors with JSON linting), *Paste* (raw HTTP, curl or JSON, detected), *Upload* (HAR or exchange files; a HAR lists its entries with filters and checks up to 5,000); (3) options — profile, provider / consumer reading; (4) **Result** — verdict, the resolved operation, findings grouped by part, each showing expected beside actual with the spec fragment and a link to the operation in the spec viewer; body findings are marked inline in the body editor. **Save as a contract case** opens the contract picker (SCT-6.3). The command block shows the same check as `apiome contract check`, a curl of the REST call and the GitHub Action step. State is kept in the address where it is not a payload; payloads never leave the page except to the check call.
- **Acceptance Criteria:** Component tests for each source and for the passed / failed / unchecked / could-not-resolve states; a 5,000-entry HAR stays responsive (virtualised list); fixture dump and screenshots; disabled actions carry their reason.
- **Parallelism/Dependencies:** After SCT-2.5 and 6.1.
- **Technical Stack:** Next.js, React, the existing code editor component.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/check-a-payload.mdx` (new). Screenshots: `contracts-check`, `contracts-check-result`, `contracts-check-har`. Reference: n/a. Release notes: Release note + What's new line.

**SCT-6.3 · #7405 Contracts list and new contract**
- **Problem:** Saved contracts need a place to be found and made.
- **Solution/Scope:** List per `contracts.html` (the landing's table with every filter, bulk run, labels, deleted view with restore). **New contract**: name, project, version policy (as sentences: *the version I pick*, *the latest published version*, *every version, drafts included*), profile and reading mode, owner team, optional consumer; then the first cases — from the Check page, pasted, uploaded, or (after SCT-3.6) from examples, a HAR or the mock. **Import contract files** takes `.contract.yaml` files or a zip and shows what will be created or changed before saving. Command block: `apiome contract push`.
- **Acceptance Criteria:** Component tests incl. read-only role; create and import flows covered against recorded BFF answers; fixture dumps and screenshots.
- **Parallelism/Dependencies:** After SCT-3.2, 3.5 and 6.1.
- **Technical Stack:** Next.js, React.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/saved-contracts.mdx` (new). Screenshots: `contracts-list`, `contracts-new`. Reference: n/a. Release notes: Release note.

**SCT-6.4 · #7406 Contract detail and case editor**
- **Problem:** A contract is edited more often than it is created: a case is added, an expected status changes, a finding is ignored with a reason.
- **Solution/Scope:** Per `contract.html`: header with the policy, the latest verdict per target version and **Run now**; tabs **Cases** (ordered list with operation, expectation, last verdict; add, duplicate, reorder, enable / disable, delete; the editor is the Check page's form with *expect valid / invalid*, tags and the redaction list), **Runs** (SCT-6.5), **Revisions** (who changed what, with a case diff), **Settings** (name, policy, profile, ignore rules with reason and expiry, owner, consumer, delete). A case that resolves to no operation in the bound version is flagged with the reason and a *Pick the operation* fix. Saving shows the conflict when someone else saved first (412). Command block: `apiome contract show | push | test --contract`.
- **Acceptance Criteria:** Component tests for editing, reordering, conflict, ignore-rule expiry and read-only; fixture dumps and screenshots.
- **Parallelism/Dependencies:** After SCT-6.3.
- **Technical Stack:** Next.js, React.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/saved-contracts.mdx`. Screenshots: `contract-detail`, `contract-case-editor`, `contract-revisions`. Reference: n/a. Release notes: Release note.

**SCT-6.5 · #7407 Run result and run history**
- **Problem:** A failed run must explain itself to someone who did not write the contract.
- **Solution/Scope:** Run page per `run.html`: verdict, version and spec stamp checked, contract revision, trigger, duration; cases worst first; a case opens the Check page's result view (expected beside actual, spec fragment); **Compare with the previous run** lists cases whose verdict changed; **Download** JUnit / JSON / Markdown; **Run again** against the same or another version. History per `runs.html`: every run with filters (contract, project, version, verdict, trigger, date), kept in the address. Live progress while a run is a job.
- **Acceptance Criteria:** Component tests for passed, failed, partly unchecked and running states; compare view covered; fixture dumps and screenshots.
- **Parallelism/Dependencies:** After SCT-3.3 and 6.4.
- **Technical Stack:** Next.js, React.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contract-runs.mdx`. Screenshots: `contract-run`, `contract-runs`. Reference: n/a. Release notes: Release note.

**SCT-6.6 · #7408 Workflow trace check page**
- **Problem:** The Arazzo half needs its screen; a step table is a different shape from a single exchange.
- **Solution/Scope:** Per `workflow-trace.html`: pick project, version and workflow (from the stored workflows, COA-1.5), upload or paste a trace or a HAR; the page shows the mapping (which call is which step; fix a mapping by hand) and then the result: a step rail with verdicts, and per step the operation findings, each success criterion with expected and actual, and the data-flow table (expression, value expected from earlier steps, value sent). **Save as a contract case**. Command block: `apiome contract trace`. A workflow with unsupported steps says which and why.
- **Acceptance Criteria:** Component tests for mapped, unmapped, failed-criterion and data-flow-mismatch traces; fixture dump and screenshots.
- **Parallelism/Dependencies:** After SCT-4.3 and 6.2.
- **Technical Stack:** Next.js, React.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/workflow-traces.mdx`. Screenshots: `contracts-workflow-trace`, `contracts-workflow-trace-result`. Reference: n/a. Release notes: Release note + What's new line.

**SCT-6.7 · #7409 Entry points from the rest of the app**
- **Problem:** Users meet their payload problem while looking at an operation or a mock response, not while browsing the rail.
- **Solution/Scope:** **Check a payload** on an operation in the Versions spec viewer (opens the Check page with project, version and operation set); **Check against the spec** on a Try-it and a mock try-out response (the exchange pre-filled); a link from the Test bench (*a whole request or response? Use Contracts*); **Contracts** count and latest verdict on a project's page and a version's row; the same on a catalog item's detail for catalog revisions. Each is a link with query parameters — no duplicated logic.
- **Acceptance Criteria:** Each entry point has a test asserting the link and its parameters; the Check page reads them; help catalog entries updated.
- **Parallelism/Dependencies:** After SCT-6.2.
- **Technical Stack:** Next.js.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/check-a-payload.mdx` § Where to start from; `build/versions.mdx`, `ship/mock-try-out.mdx`. Screenshots: `versions-spec-viewer` refreshed if it changes. Reference: n/a. Release notes: Release note.

**SCT-6.8 · #7410 Contracts settings**
- **Problem:** Defaults repeated on every contract drift apart.
- **Solution/Scope:** REST `GET|PUT /v1/tenants/{t}/contracts/settings` and the page per `settings.html`: default profile and reading mode for new contracts and for the Check page, run retention (count and days), workspace-wide ignore rules (reason and expiry required), the agents switch of SCT-5.6, and the publish-gate policy of SCT-7.1 (off / warn / block). Read-only without `contracts:delete` (the Contracts admin permission), with the reason shown.
- **Acceptance Criteria:** Route and component tests; audit event on change; read-only state.
- **Parallelism/Dependencies:** After SCT-6.1 and 3.3.
- **Technical Stack:** FastAPI, Next.js.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contracts-settings.mdx` (new). Screenshots: `contracts-settings`. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated. Release notes: Release note.

**SCT-6.9 · #7411 UI ↔ CLI parity ledger for Contracts**
- **Problem:** The rule PFX-8.2 introduced for Pacts stopped screens and commands drifting apart. Contracts starts with it instead of discovering the gap later.
- **Solution/Scope:** `docs/contract-parity-ledger.json` listing each `apiome contract` command with its screen and each Contracts BFF write route with its command (or a written reason), read by a Jest test and by a CLI test that walks the command tree (the pattern of `tests/pact-parity-ledger.test.ts` and `apiome_cli/pact_command_list.py`, generalised rather than copied). `apiome contract suite` (ECA-1.1) is listed with its screen or its reason.
- **Acceptance Criteria:** The test fails when a command is added without a ledger row or a write route without a command; passes on the tree.
- **Parallelism/Dependencies:** After SCT-5.1 and 6.1; kept current by every later UI and CLI issue.
- **Technical Stack:** Jest, pytest.
- **Documentation (Docusaurus):** Pages: `admin/contribute-to-the-docs.mdx` § parity rules gains the Contracts ledger. Screenshots: n/a. Reference: n/a. Release notes: n/a.

### SCT-EPIC-7 · [#7372](https://github.com/apiome/apiome/issues/7372) — Gates, notifications and the registry

**Goal.** Make a saved contract count: it warns before a version that breaks it is published, it is a signal of the check suite and the deploy gate, and its owner hears when it fails.

```mermaid
flowchart LR
  P[Draft or candidate version] --> R[Re-run bound contracts · SCT-3.4]
  R --> G1[Publish dialog: Contracts card · SCT-7.1]
  R --> G2[Check suite + deploy gate signal · SCT-7.2]
  R --> N[Owner notifications + webhooks · SCT-7.3]
  C[(Consumer registry CTG-4.1)] <--> K[Contract owner · SCT-7.4]
```

| Issue | Title | Summary | Labels | Par | MVP | Cx | Modules |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SCT-7.1 · [#7412](https://github.com/apiome/apiome/issues/7412) | Publish dialog: contracts this version would break | A **Contracts** card in Publish, with an off / warn / block policy. | contracts, ui, rest, governance, v2 | Y | N | M | apiome-rest (`app/version_publish_prechecks.py`), apiome-ui (PublishVersionDialog) |
| SCT-7.2 · [#7413](https://github.com/apiome/apiome/issues/7413) | Check suite and deploy gate signal | A `contract-tests` signal in the API change check suite and the deploy gate. | contracts, rest, automation, governance, v2 | Y | N | M | apiome-rest (`app/deploy_gate*.py`, check suite GNC-3.1), apiome-cli (`checks`) |
| SCT-7.3 · [#7414](https://github.com/apiome/apiome/issues/7414) | Notifications, owners and webhooks | Tell a contract's owner when its verdict changes, and fire a webhook. | contracts, rest, ui, webhook, collaboration, v2 | Y | N | M | apiome-rest (notifications, push webhooks CTG-3.3), apiome-ui |
| SCT-7.4 · [#7415](https://github.com/apiome/apiome/issues/7415) | Contracts in the consumer registry | A contract owned by a consumer feeds consumer-aware breaking analysis. | contracts, rest, registry, v2 | Y | N | M | apiome-rest (`app/consumer_contract*.py`, `app/consumer_impact*.py`) |
| SCT-7.5 · [#7416](https://github.com/apiome/apiome/issues/7416) | Check a payload on published API pages | A public, rate-limited check on Browse and the portal for published versions. | contracts, browser, portal, ui, rest, v2 | Y | N | M | apiome-browse, apiome-rest (public routes) |
| SCT-7.6 · [#7417](https://github.com/apiome/apiome/issues/7417) | Demo data, section hub and release post | Seed script, the Contracts docs hub brought together, and the release-notes post. | contracts, documentation, devex, mvp | Y | Y | S | scripts/demo, apiome-docs |

#### Detailed issue descriptions

**SCT-7.1 · #7412 Publish dialog: contracts this version would break**
- **Problem:** The best moment to learn that a version breaks a consumer's saved contract is before it is published.
- **Solution/Scope:** A publish pre-check reading the latest run of every contract bound to the project with a policy that includes the candidate (SCT-3.4 keeps them fresh; a missing run is started and shown as *checking*). Policy off / warn (default) / block, per workspace (SCT-6.8); a blocked publish can be forced with a reason, which is audited — the same model as the Pacts card (PFX-7.3), sharing its component frame. The card lists failing contracts with their owner and the first finding, and links to the run. It sits beside the **Pacts** card and never merges with it.
- **Acceptance Criteria:** Tests for each policy and for pending, failing and passing states; force-publish is audited with the reason; no contracts bound → no card.
- **Parallelism/Dependencies:** After SCT-3.4 and 6.5.
- **Technical Stack:** FastAPI, Next.js.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contracts-gates.mdx` (new); `ship/publish-a-version.md`. Screenshots: `publish-contracts-card`. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated. Release notes: Release note + What's new line.

**SCT-7.2 · #7413 Check suite and deploy gate signal**
- **Problem:** Pipelines already ask Apiome for one verdict (`apiome checks run`, `/gate`). Saved contracts must be part of it.
- **Solution/Scope:** New signal `contract-tests` (distinct from `pacts`, renamed in SCT-1.1, and from the ECA `contract` runner signal — the three are documented side by side): pass when every bound contract's latest run for the version passed, fail on any failure, pending while runs are queued, skipped when none is bound. Reported on the pull request through the existing check-suite reporter. `apiome checks run` prints it; exit codes unchanged.
- **Acceptance Criteria:** Signal tests for each state; the gate response lists the failing contracts; documented in the gate reference.
- **Parallelism/Dependencies:** After SCT-3.4 and 1.1.
- **Technical Stack:** FastAPI.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contracts-gates.mdx`; `ship/contract-testing-and-ci-gates.mdx`. Screenshots: n/a. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated; CLI reference regenerated (`apiome-cli/scripts/generate_cli_reference_docs.py`). Release notes: Release note.

**SCT-7.3 · #7414 Notifications, owners and webhooks**
- **Problem:** A failed run nobody hears about protects nobody.
- **Solution/Scope:** On `contract.verdict.changed` (SCT-3.4): an in-app notification and email to the owner team (falling back to the consumer's owner, then the project's, then **Unowned findings**, as pacticipant ownership does), with the version, the failing cases and the link. Push-webhook events `contract.run.completed` and `contract.verdict.changed` on the existing subscription system (signing, retries, dead-letter). A contract badge (SVG, like Pact badges) for READMEs: latest verdict against the latest published version.
- **Acceptance Criteria:** Routing tests for each fallback; webhook payload goldens; no notification when the verdict did not change; badge cached and never leaking a private contract's name without a token.
- **Parallelism/Dependencies:** After SCT-3.4.
- **Technical Stack:** FastAPI.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contracts-gates.mdx` § Who is told; `reference/rest/webhooks.md` (generated). Screenshots: n/a. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated. Release notes: Release note.

**SCT-7.4 · #7415 Contracts in the consumer registry**
- **Problem:** Apiome already knows consumers and what they use (CTG-4.1) and names them in `apiome diff --consumers` (CTG-4.2). A saved contract is precise evidence of what a consumer uses, and it should count.
- **Solution/Scope:** When a contract names a `consumer_id`, each run's coverage (operations, parameters and — in consumer reading — response fields its cases touch) is declared as that consumer's surface, as a published pact is by PFX-7.1, with source `contract`. Consumer-aware diff and the breaking-publish guardrail then name the consumer and the contract for a change that touches what it uses. The consumer's page lists its contracts.
- **Acceptance Criteria:** A breaking change to a field a contract's case reads names the consumer and the contract in `apiome diff --consumers`; removing the contract removes the declared surface; pact-sourced and contract-sourced surfaces coexist.
- **Parallelism/Dependencies:** After SCT-3.3; reuses PFX-7.1's path.
- **Technical Stack:** FastAPI, PostgreSQL.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contracts-gates.mdx` § Consumers; `ship/contract-testing-and-ci-gates.mdx`. Screenshots: n/a. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated. Release notes: Release note.

**SCT-7.5 · #7416 Check a payload on published API pages**
- **Problem:** API consumers outside the workspace have the same question and no account.
- **Solution/Scope:** On a published version's page in Browse and the portal: **Check a payload** on each operation, calling a public variant of SCT-2.5 restricted to published, publicly visible versions, with strict rate limits, smaller size limits, no batch and nothing stored. Disabled per project by its owner. Shows the same findings view.
- **Acceptance Criteria:** Private or unpublished versions are never reachable; abuse limits tested; the switch is honoured.
- **Parallelism/Dependencies:** After SCT-6.2.
- **Technical Stack:** Next.js (apiome-browse), FastAPI.
- **Documentation (Docusaurus):** Pages: `ship/browse-published-specs.md`, `ship/portal-readers.mdx`. Screenshots: `browse-check-a-payload`. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated. Release notes: Release note.

**SCT-7.6 · #7417 Demo data, section hub and release post**
- **Problem:** A feature this easy to confuse with its neighbour needs a clear front door and something to show.
- **Solution/Scope:** `scripts/demo/contracts-payments/`: a seed that creates a project with two versions, three contracts (one passing, one failing on the newer version, one with a workflow trace) and their runs, so every Contracts screen has content; used for the docs screenshots' live path. Bring `contracts-overview.mdx` to its final shape: what Contracts is, when to use it and when to use Pacts (linking SCT-1.1's explainer), the three ways in (page, CLI, CI), a map of the section. A release-notes post for the MVP. The demo video script goes in a GitHub issue (label `documentation`), not a repository file.
- **Acceptance Criteria:** The seed runs against a fresh stack and is idempotent; the hub links every page of the section (no orphans); `yarn docs:check` passes.
- **Parallelism/Dependencies:** Last MVP issue; after epics 2–6 MVP.
- **Technical Stack:** Python, Docusaurus.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contracts-overview.mdx` (final), every page of the section reviewed. Screenshots: All `contracts-*` and `contract-*` ids recaptured from the seed. Reference: n/a. Release notes: Release-notes post **Contracts: check your payloads against your spec** + What's new line.

### SCT-EPIC-8 · [#7373](https://github.com/apiome/apiome/issues/7373) — Beyond OpenAPI

**Goal.** The same check for event messages, GraphQL and gRPC, and a live mode that sends the request for you.

```
 exchange.protocol   checked against                      reuses
 http    (MVP)       OpenAPI operation                    SCT-EPIC-2
 message             AsyncAPI channel + message payload   asyncapi_payload_compatibility, XPC
 graphql             GraphQL schema: operation + data     contract_suite_graphql
 grpc                protobuf method: request + reply     contract_suite_rpc
```

| Issue | Title | Summary | Labels | Par | MVP | Cx | Modules |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SCT-8.1 · [#7418](https://github.com/apiome/apiome/issues/7418) | AsyncAPI message payloads | Check an event message against an AsyncAPI channel and message. | contracts, rest, cli, ui, asyncapi, multi-protocol, v2 | Y | N | L | apiome-rest, apiome-cli, apiome-ui |
| SCT-8.2 · [#7419](https://github.com/apiome/apiome/issues/7419) | GraphQL operations and responses | Check a GraphQL request and its `data` against the schema. | contracts, rest, cli, multi-protocol, v2 | Y | N | M | apiome-rest (`contract_suite_graphql`), apiome-cli |
| SCT-8.3 · [#7420](https://github.com/apiome/apiome/issues/7420) | gRPC and Protobuf messages | Check a gRPC request and reply against the service's descriptors. | contracts, rest, cli, multi-protocol, v2 | Y | N | M | apiome-rest (`contract_suite_rpc`), apiome-cli |
| SCT-8.4 · [#7421](https://github.com/apiome/apiome/issues/7421) | Live mode: send the request and check the answer | Send a contract's requests to a verification target or the hosted mock and check what comes back. | contracts, rest, cli, ui, mock-server, v2 | Y | N | L | apiome-rest (`contract_runner*`, `verification_target*`), apiome-cli, apiome-ui |

#### Detailed issue descriptions

**SCT-8.1 · #7418 AsyncAPI message payloads**
- **Problem:** Event consumers have the same question as HTTP consumers: does this message I rely on still fit the spec?
- **Solution/Scope:** Exchange `protocol: message` (channel / topic, key, headers, payload, content type). Resolution to a channel and message (by channel address templates, `messageId`, correlation or `oneOf` discrimination); validation of headers and payload, including Avro and Protobuf payload schemas through the existing format validators and `app/asyncapi_payload_compatibility`. Check page, CLI (`--from message`) and contract cases accept it.
- **Acceptance Criteria:** Fixtures for JSON-Schema, Avro and Protobuf payloads on Kafka, AMQP and WebSocket bindings; unresolved messages are `unchecked`.
- **Parallelism/Dependencies:** After the MVP of epics 2, 3, 5 and 6.
- **Technical Stack:** Python.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contracts-other-protocols.mdx` (new). Screenshots: `contracts-check-message`. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated; CLI reference regenerated (`apiome-cli/scripts/generate_cli_reference_docs.py`). Release notes: Release note.

**SCT-8.2 · #7419 GraphQL operations and responses**
- **Problem:** A GraphQL call is one HTTP operation in OpenAPI terms and says nothing useful there; its contract is the schema.
- **Solution/Scope:** Exchange `protocol: graphql`: the document, variables and operation name are validated against the stored GraphQL schema (unknown fields, argument and variable types, deprecated fields as warnings), and the response `data` against the selection set's types (`errors` shape included). Reuses the GraphQL adapter of the contract suite.
- **Acceptance Criteria:** Fixtures for queries, mutations, fragments, variables and partial `data` with `errors`.
- **Parallelism/Dependencies:** After the MVP.
- **Technical Stack:** Python.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contracts-other-protocols.mdx`. Screenshots: n/a. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated; CLI reference regenerated (`apiome-cli/scripts/generate_cli_reference_docs.py`). Release notes: Release note.

**SCT-8.3 · #7420 gRPC and Protobuf messages**
- **Problem:** Protobuf is forgiving on the wire; a consumer relying on a field that was renumbered or retyped finds out in production.
- **Solution/Scope:** Exchange `protocol: grpc`: service / method, request and reply as JSON (proto3 JSON mapping) or base64 binary, status and metadata; validated against the version's descriptors (unknown fields, wrong types, reserved numbers, required-by-convention fields under a profile). Streaming methods are `unsupported` with the reason.
- **Acceptance Criteria:** Fixtures for unary methods in both encodings; descriptors that cannot be built give `unchecked`.
- **Parallelism/Dependencies:** After the MVP.
- **Technical Stack:** Python, protobuf.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contracts-other-protocols.mdx`. Screenshots: n/a. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated; CLI reference regenerated (`apiome-cli/scripts/generate_cli_reference_docs.py`). Release notes: Release note.

**SCT-8.4 · #7421 Live mode: send the request and check the answer**
- **Problem:** A stored response shows what the consumer expected yesterday. Sending the stored request shows what the provider answers today — against the same spec, in the same report.
- **Solution/Scope:** A run option `live: <target>`: each case's request is sent through the ECA-1.2 target's guarded client (SSRF guard, auth by reference, the CTG-4.3 rule that mutating requests need an opt-in and are never sent to production) or to the hosted mock; the live response is checked against the spec *and* compared with the stored response in consumer reading (fields the case relies on must still be there). `apiome contract test --live TARGET`; **Run live** on the contract page. This is where Contracts meets `apiome verify contract`: the suite is the user's cases instead of one generated from the spec, and the runner is shared.
- **Acceptance Criteria:** Mutating cases are refused without the opt-in; a target that never answers ends the run *could not connect*, not failed; evidence records carry both responses.
- **Parallelism/Dependencies:** After the MVP; reuses ECA-2.1.
- **Technical Stack:** FastAPI, Typer, Next.js.
- **Documentation (Docusaurus):** Pages: `apiome-docs/docs/ship/contracts/contract-runs.mdx` § Run live. Screenshots: `contract-run-live`. Reference: OpenAPI version bump in `apiome-rest`; REST reference regenerated; CLI reference regenerated (`apiome-cli/scripts/generate_cli_reference_docs.py`). Release notes: Release note + What's new line.

---

## 5. Work to be done, in order

1. **Foundations:** SCT-1.1 ∥ SCT-1.2 ∥ SCT-1.3 ∥ SCT-1.4.
2. **The engine:** SCT-2.1 → (SCT-2.2 ∥ SCT-2.3 ∥ SCT-2.4 ∥ SCT-2.7) → SCT-2.5.
3. **First way in (CLI):** SCT-5.1 — the feature is usable from a terminal here.
4. **Saved contracts:** SCT-3.1 (with SCT-3.7) → SCT-3.2 → SCT-3.3 ∥ SCT-3.5.
5. **Workflows:** SCT-4.1 → SCT-4.2 → SCT-4.3 → SCT-5.4 (parallel with step 4).
6. **The area:** SCT-6.1 → SCT-6.2 ∥ SCT-6.3 → SCT-6.4 → SCT-6.5; SCT-6.6 after SCT-4.3; SCT-6.9 as soon as SCT-5.1 and SCT-6.1 exist.
7. **CI:** SCT-5.2 → SCT-5.5.
8. **MVP close:** SCT-7.6 (demo data, hub, release post).
9. **Depth (V2):** SCT-3.4 → SCT-7.1 ∥ SCT-7.2 ∥ SCT-7.3; SCT-3.6, SCT-4.4, SCT-5.3, SCT-5.6, SCT-5.7, SCT-6.7, SCT-6.8, SCT-7.4, SCT-7.5, SCT-2.6.
10. **Beyond OpenAPI (V2):** SCT-8.1 ∥ SCT-8.2 ∥ SCT-8.3; SCT-8.4.

Each issue follows the AGENTS.md contract: OpenAPI version bump in `apiome-rest` when REST changes, package version bumps, roadmap tick, docs in the same PR with regenerated screenshots / reference and a release-note entry, `yarn docs:check` green.

## 6. Open questions for validation

1. **The word "Contracts" and contract agreements.** `ROADMAP_CONTRACT_AGREEMENTS.md` (`CAG`: SLAs, data sharing) also says *contract*. Recommended: the rail item is **Contracts** for this feature, and CAG screens are called **Agreements**. Confirm before CAG UI work starts.
2. **Feature flag.** PFX ships unflagged by decision. Recommended: the same here, so the area can be watched on the beta build as it lands (SCT-6.1 assumes it).
3. **Default reading of a response** — *provider* (the response must satisfy the schema) or *consumer* (the response lists what the consumer relies on). Recommended: provider on the Check page, consumer for saved contracts created from recordings.
4. **Exit code for a failed contract.** Proposed `9` (`EXIT_CONTRACT_FAILED`), a new code rather than a reuse of `6` or `7`, which already carry several meanings.
5. **Signal rename (`contracts` → `pacts`) in the deploy gate and check suite** (SCT-1.1): keep the alias for one release (recommended) or longer?
6. **Stored payloads.** Saved cases are redacted (SCT-3.7) and kept until deleted. Is a retention limit for case bodies wanted as well as for runs?
7. **`apiome verify contract` and `apiome contract suite`** keep their names (they are spec-derived contract tests, on the Contracts side of the line). Should they get a screen in the Contracts area in MVP (SCT-6.9 lists them with a reason until then)?
