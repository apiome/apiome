# MVP Launch — Order of Execution

_Drafted 2026-12-06; progress updated 2026-12-11; section 2a added 2026-12-13; restructured for 1.0 on 2026-12-16 (sections 2b, 5 and 6). A checklist, top to bottom. Status lives in the projects: [Apiome: MVP Launch](https://github.com/orgs/apiome/projects/132) and [Apiome: MVP Launch Hardening](https://github.com/orgs/apiome/projects/134). This release was planned as RC10 ([`RC10_PLAN.md`](RC10_PLAN.md)); Contract Agreements were removed from it on 2026-12-06. Work scheduled straight after launch — runtime drift, agent readiness for APIs, fixes as pull requests and the public trust page — is in [Apiome: Immediately After MVP Launch](https://github.com/orgs/apiome/projects/135)._

> Every company runs on APIs. Apiome is the map. Your APIs reflect your company's image — Apiome helps you improve them and keep them that way.

Rules: work in order; tick the box when the ticket is closed; if a ticket is deferred, strike the row and say where it went.

**Effort** (estimated 2026-12-06, one developer working with an agent, including tests, docs and review): **XS** under half a day · **S** about a day · **M** two to three days · **L** about a week · **XL** more than two weeks — split it before starting. The JOB and QOT sizes are the ones written on those tickets. An epic row shows **(~N)**, the number of its open tickets not listed elsewhere here; at about a day each, that is roughly N working days.

| Section | Open | XS | S | M | L | XL | About (working days) |
|---|---|---|---|---|---|---|---|
| 1. Fix now | 0 | — | — | — | — | — | done |
| 2. Safety net and clean-up | 0 | — | — | — | — | — | done |
| 2a. Scope boundary and format maturity | 0 | — | — | — | — | — | done |
| 2b. Contract Agreements off for the MVP | 3 | 0 | 1 | 2 | 0 | 0 | ~6 — next |
| 3. Job handling | 3 | 0 | 2 | 1 | 0 | 0 | ~4 |
| 5. Release 1.0 | 44 | 0 | 1 | 1 | 0 | 0 | 34 high-severity fixes (not yet sized; ~34 at a day each), the triage of 272 medium/low tickets, and the gate |
| 6. After 1.0 | 32 | — | — | — | — | — | moved out of the release on 2026-12-16 |

## 1. Fix now

Exploitable or data-losing today. Small and independent — do these before anything else.

| # | Ticket | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- |
| 1 | ✅ [#7822](https://github.com/apiome/apiome/issues/7822) | — | ? | Account takeover: the `oauth_link_intent` cookie is unsigned and never compared with the…; Key: RCU-18; Effort: —; Notes: Follow-up: check existing linked identities for ones added without a session. |
| 2 | ✅ [#7823](https://github.com/apiome/apiome/issues/7823) | — | ? | Account takeover through link-first providers: Better Auth re-resolves the user by provider…; Key: RCU-19; Effort: —; Notes: Follow-up: check which unverified-e-mail providers are enabled in production. |
| 3 | ✅ [#7833](https://github.com/apiome/apiome/issues/7833) | — | ? | Import accepts an `existingProjectId` from another tenant; Key: RCU-29; Effort: — |
| 4 | ✅ [#7832](https://github.com/apiome/apiome/issues/7832) | — | ? | "Undo import" permanently deletes a pre-existing project; Key: RCU-28; Effort: — |
| 5 | ✅ [#7835](https://github.com/apiome/apiome/issues/7835) | — | ? | `/api/ollama/chat` and `/api/ollama/models` have no authentication, and the chat cache is…; Key: RCU-31; Effort: — |
| 6 | ✅ [#7805](https://github.com/apiome/apiome/issues/7805) | — | ? | Disabling a user does not end their sessions; Key: RCU-1; Effort: — |
| 7 | ✅ [#7806](https://github.com/apiome/apiome/issues/7806) | — | ? | The server-action membership guard ignores suspended members and disabled or soft-deleted…; Key: RCU-2; Effort: — |
| 8 | ✅ [#7807](https://github.com/apiome/apiome/issues/7807) | — | ? | The Tenants page writes members and administrators by direct SQL, bypassing the seat limit,…; Key: RCU-3; Effort: — |
| 9 | ✅ [#7524](https://github.com/apiome/apiome/issues/7524) | — | ? | Path link, content-type and copy-from-class routes act on other tenants' rows; Key: RCH-1; Effort: M |
| 10 | ✅ [#7526](https://github.com/apiome/apiome/issues/7526) | — | ? | MCP catalog and mock write routes have no RBAC check — a Viewer can set credentials,…; Key: RCH-3; Effort: L; Notes: Viewers are read-only; the MCP and mock rows are in the role matrix. |
| 11 | ✅ [#7527](https://github.com/apiome/apiome/issues/7527) | — | ? | Restricted-scope API keys bypass the scope allowlist on Browse optional-auth routes and the…; Key: RCH-4; Effort: S |
| 12 | ✅ [#7528](https://github.com/apiome/apiome/issues/7528) | — | ? | Global rate limiter is bypassed by any made-up `X-API-Key`, lets one client throttle a…; Key: RCH-5; Effort: M |
| 13 | ✅ [#7529](https://github.com/apiome/apiome/issues/7529) | — | ? | MCP outbound client can be pointed at loopback and at hostnames that resolve to private…; Key: RCH-6; Effort: S |
| 14 | ✅ [#7580](https://github.com/apiome/apiome/issues/7580) | — | ? | Public changelogs can expose a private baseline version; Key: RCB-1; Effort: M |
| 15 | ✅ [#7581](https://github.com/apiome/apiome/issues/7581) | — | ? | A disabled workspace's public content stays visible in Browse; Key: RCB-2; Effort: M |
| 16 | ✅ [#7582](https://github.com/apiome/apiome/issues/7582) | — | ? | The Try It relay is an anonymous, unthrottled HTTP proxy to any public host; Key: RCB-3; Effort: M |
| 17 | ✅ [#7583](https://github.com/apiome/apiome/issues/7583) | — | ? | `POST /api/try-it/sample` can be hung or OOM-killed by one small anonymous request;…; Key: RCB-4; Effort: S |
| 18 | ✅ [#7632](https://github.com/apiome/apiome/issues/7632) | — | ? | Agent proxy: the response size cap is applied after httpx decompresses each chunk…; Key: RCM-1; Effort: S |
| 19 | ✅ [#7633](https://github.com/apiome/apiome/issues/7633) | — | ? | Agent proxy: a spec-supplied `pattern` is evaluated on the event loop for every call (ReDoS); Key: RCM-2; Effort: S |
| 20 | ✅ [#7634](https://github.com/apiome/apiome/issues/7634) | — | ? | `spec.describe_operation` / `spec.describe_component`: `$ref` expansion is exponential and…; Key: RCM-3; Effort: S |
| 21 | ✅ [#7635](https://github.com/apiome/apiome/issues/7635) | — | ? | A `tools/call` without `Authorization` authenticates as the key that opened the session; Key: RCM-4; Effort: S |
| 22 | ✅ [#7637](https://github.com/apiome/apiome/issues/7637) | — | ? | Catalog MCP keys of a deleted or disabled workspace keep working, and its specs stay in listings; Key: RCM-6; Effort: S |
| 23 | ✅ [#7638](https://github.com/apiome/apiome/issues/7638) | — | ? | `spec.search`, `spec.search_semantic` and `spec.list_tags` ignore the key's scope; the scope…; Key: RCM-7; Effort: S |
| 24 | ✅ [#7666](https://github.com/apiome/apiome/issues/7666) | — | ? | `--spec FILE` with a relative `$ref` zips and uploads every JSON / YAML file under the…; Key: RCC-1; Effort: S |
| 25 | ✅ [#7667](https://github.com/apiome/apiome/issues/7667) | — | ? | The credentials file is written world-readable and non-atomically, and every rewrite drops…; Key: RCC-2; Effort: S |
| 26 | ✅ [#7668](https://github.com/apiome/apiome/issues/7668) | — | ? | A `.env` in the current directory can redirect the saved API key to another host; Key: RCC-3; Effort: S |
| 27 | ✅ [#7725](https://github.com/apiome/apiome/issues/7725) | — | ? | The callback delivery log is process-wide: any mock's `__mock__/callbacks/deliveries`…; Key: RMK-1; Effort: S |
| 28 | ✅ [#7726](https://github.com/apiome/apiome/issues/7726) | — | ? | A published spec can hang or OOM the single-worker event loop through example synthesis and…; Key: RMK-2; Effort: M |
| 29 | ✅ [#7727](https://github.com/apiome/apiome/issues/7727) | — | ? | A scenario rule's `matches` regex can freeze the whole event loop for every tenant; Key: RMK-3; Effort: S |
| 30 | ✅ [#7728](https://github.com/apiome/apiome/issues/7728) | — | ? | Anyone can exhaust a tenant's monthly mock quota and write junk rows to its usage and audit…; Key: RMK-4; Effort: S |
| 31 | ✅ [#7729](https://github.com/apiome/apiome/issues/7729) | — | ? | No request body size limit on the hosted data plane; the internal routes parse the body…; Key: RMK-5; Effort: S |
| 32 | ✅ [#7770](https://github.com/apiome/apiome/issues/7770) | — | ? | `migrate` drops the whole `apiome` schema when it cannot find its history table; Key: RDB-1; Effort: M |
| 33 | ✅ [#7771](https://github.com/apiome/apiome/issues/7771) | — | ? | The production backup wrapper points at a CLI path that does not exist, so no scheduled…; Key: RDB-2; Effort: S; Notes: Follow-up: confirm a backup file exists after the next scheduled run. |
| 34 | ✅ [#7772](https://github.com/apiome/apiome/issues/7772) | — | ? | Encrypted full backups cannot be decrypted by any command, are never restore-tested, and the…; Key: RDB-3; Effort: M; Notes: `drill --full` shipped (PR #7970). Follow-up: run a real restore drill. |
| 35 | ✅ [#7773](https://github.com/apiome/apiome/issues/7773) | — | ? | Backups stop working at about 512 MB / 1 GiB, a failed same-day dump deletes the existing…; Key: RDB-4; Effort: L |
| 36 | ✅ [#7774](https://github.com/apiome/apiome/issues/7774) | — | ? | `seed` can be pointed at a real database: it installs published credentials, or rewrites…; Key: RDB-5; Effort: S |

## 2. Safety net and clean-up

Tests that actually run, then delete dead code so later steps have less to fix.

| # | Ticket | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- |
| 37 | ✅ [#7871](https://github.com/apiome/apiome/issues/7871) | — | ? | CI for apiome-ui: the sign-in journey gate is a no-op that reports success, ESLint never…; Key: RCU-67; Effort: L |
| 38 | ✅ [#7795](https://github.com/apiome/apiome/issues/7795) | — | ? | Four of the five database-backed tests never run in CI, and the rest of the suite asserts on…; Key: RDB-26; Effort: M |
| 39 | ✅ [#7662](https://github.com/apiome/apiome/issues/7662) | — | ? | CI never executes the catalog SQL, tests a different Python than it ships, builds the image…; Key: RCM-31; Effort: M |
| 40 | ✅ [#7766](https://github.com/apiome/apiome/issues/7766) | — | ? | CI tests a different Python than it ships, never builds the image on PRs, pushes mutable…; Key: RMK-42; Effort: S |
| 41 | ✅ [#7812](https://github.com/apiome/apiome/issues/7812) | — | ? | Admin console sign-in: rate limit bypass with a spoofed X-Forwarded-For, one shared…; Key: RCU-8; Effort: M; Notes: Short-term fix shipped (global budget, right-most hop, bounded limiter, revocable `jti`). Named operator accounts + 2FA are #8004 (section 3). |
| 42 | ✅ [#7887](https://github.com/apiome/apiome/issues/7887) | — | ? | apiome-rest: remove 51 definitions and one file that nothing references (about 855 lines); Key: RDC-10; Effort: XS |
| 43 | ✅ [#7891](https://github.com/apiome/apiome/issues/7891) | — | ? | apiome-ui: remove 38 files that nothing imports (9,415 lines); Key: RDC-14; Effort: S; Notes: `template-loader.ts` kept (the suite uses it). |
| 44 | ✅ [#7878](https://github.com/apiome/apiome/issues/7878) | — | ? | apiome-cli: remove the `repos` helper cluster — 9 modules (2,353 lines) and their tests…; Key: RDC-1; Effort: S; Notes: Done together with #7712 (RCC-47). |
| 45 | ✅ [#7879](https://github.com/apiome/apiome/issues/7879) | — | ? | apiome-cli: remove leftovers of the removed `data` and `types publish` commands and other…; Key: RDC-2; Effort: S |
| 46 | ✅ [#7889](https://github.com/apiome/apiome/issues/7889) | — | ? | apiome-rest: 18 test files at the package root (3,532 lines) are never collected; remove or…; Key: RDC-12; Effort: XS |
| 47 | ✅ [#7896](https://github.com/apiome/apiome/issues/7896) | — | ? | apiome-ui: remove the legacy sign-up sweep that runs at every start, orphan test scripts,…; Key: RDC-19; Effort: S |
| 48 | ✅ [#7880](https://github.com/apiome/apiome/issues/7880) | — | ? | apiome-db: drop eight tables no package reads or writes (`groups`, `group_classes`,…; Key: RDC-3; Effort: S |

## 2a. Scope boundary and format maturity

Keep Apiome to its boundary — APIs only: import and export of API descriptions, no data storage, data reshaping, integration or cataloging — and promise only what can be tested. A short list of formats is **stable** (round-trip tested in CI); every other format is **beta**. Epic: [#8013](https://github.com/apiome/apiome/issues/8013).

| # | Ticket | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- |
| 49 | ✅ [#8014](https://github.com/apiome/apiome/issues/8014) | — | ? | README goals and positioning: APIs only — no database for schemas or data, a Scope paragraph; Key: SCP-1; Effort: S; Notes: First: the README is what people read. |
| 50 | ✅ [#8015](https://github.com/apiome/apiome/issues/8015) | — | ? | Remove the mainframe record-layout formats (COBOL copybook, IMS, Natural DDM, PL/I, VSAM, CICS BMS) and the z/OS Connect copybook binding; Key: SCP-3; Effort: M; Notes: Decided 2026-12-13: remove, not hide. Existing items stay read-only with their source downloadable. |
| 51 | ✅ [#8016](https://github.com/apiome/apiome/issues/8016) | — | ? | Remove the data-platform formats: Kafka Connect, dbt, ODCS, Iceberg, Arrow and SQL DDL, including the SQL DDL export; Key: SCP-4; Effort: M; Notes: Decided 2026-12-13. Saved presets and auto-export rules for removed formats are disabled with a clear message. |
| 52 | ✅ [#8017](https://github.com/apiome/apiome/issues/8017) | — | ? | Maturity in the format registry: stable (OpenAPI/Swagger, AsyncAPI, GraphQL, Protobuf/gRPC, JSON Schema, Avro, Arazzo, Postman), round-trip tested in CI, and beta for the rest; Key: FMT-1; Effort: M; Notes: Stable list confirmed 2026-12-13. Everything below reads this field. |
| 53 | ✅ [#8018](https://github.com/apiome/apiome/issues/8018) | — | ? | Show Beta wherever a format is chosen or shown in the UI; Key: FMT-2; Effort: M |
| 54 | ✅ [#8019](https://github.com/apiome/apiome/issues/8019) | — | ? | Maturity in the CLI, MCP tools and API results; Key: FMT-3; Effort: S |
| 55 | ✅ [#8020](https://github.com/apiome/apiome/issues/8020) | — | ? | Documentation and counts by maturity: "N stable, M beta" in the README, a Format maturity page; Key: FMT-4; Effort: S |
| 56 | ✅ [#8021](https://github.com/apiome/apiome/issues/8021) | — | ? | Rename the user-facing "Catalog" to "API Library" (UI, docs, README, CLI help, MCP descriptions); internal identifiers after 1.0; Key: SCP-2; Effort: L; Notes: Name confirmed 2026-12-13. After SCP-3 and SCP-4, so removed pages are not renamed. |
| 57 | ✅ [#8022](https://github.com/apiome/apiome/issues/8022) | — | ? | Scope wording audit, "API quality" everywhere, and a wordlist check in CI; Key: SCP-5; Effort: S; Notes: Last: it guards everything above. |

## 2b. Contract Agreements off for the MVP

_Added 2026-12-16, at the owner's request, as the next steps: Contract Agreements are not finished, and it is fine to ship the MVP with them turned off. The code stays, tested, behind one switch (`FEATURE_AGREEMENTS`, off); no data is removed. Epic: [#8013](https://github.com/apiome/apiome/issues/8013)._

| # | Ticket | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- |
| 58 | ⬜ [#8041](https://github.com/apiome/apiome/issues/8041) | — | ? | Turn Contract Agreements off: one server switch; the ten agreement routers unmounted (404), the lifecycle sweep and agreement jobs stopped, pact and can-i-deploy work without them; Key: SCP-6; Effort: M; Notes: First. |
| 59 | ⬜ [#8042](https://github.com/apiome/apiome/issues/8042) | — | ? | Hide Contract Agreements in the UI behind `FEATURE_AGREEMENTS`: pages and proxies 404, no links, roles, scopes or help entries; Key: SCP-7; Effort: M; Notes: After #8041. |
| 60 | ⬜ [#8043](https://github.com/apiome/apiome/issues/8043) | — | ? | Docs: Contract Agreements are not in this release; REST reference, README, release notes, `SCOPE_BOUNDARY.md`; the CAG issues deferred; Key: SCP-8; Effort: S; Notes: After #8041 and #8042. |

## 3. Job handling

Move background work out of apiome-rest before building more features on it. From here on, no new sweeps or background tasks in the REST process.

| # | Ticket | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- |
| 61 | ✅ [#7899](https://github.com/apiome/apiome/issues/7899) | — | ? | Job contract and decision record: one way to queue, claim, retry and report background work; Key: JOB-1.1; Effort: M |
| 62 | ✅ [#7900](https://github.com/apiome/apiome/issues/7900) | — | ? | Database: the shared job table, wake-up notification, indexes and plan-check entries; Key: JOB-1.2; Effort: M |
| 63 | ✅ [#7901](https://github.com/apiome/apiome/issues/7901) | — | ? | Run apiome-rest as three commands from one image: `api`, `worker`, `scheduler`; Key: JOB-1.3; Effort: M |
| 64 | ✅ [#7902](https://github.com/apiome/apiome/issues/7902) | — | ? | Scheduler: move the 19 in-process sweeps out of the API process; Key: JOB-1.4; Effort: L |
| 65 | ✅ [#7903](https://github.com/apiome/apiome/issues/7903) | — | ? | Worker: the job runner (claim, heartbeat, time limit, retry, fairness, shutdown); Key: JOB-1.5; Effort: L |
| 66 | ✅ [#7904](https://github.com/apiome/apiome/issues/7904) | — | ? | Move on-demand engine work out of the request: import, conversion, lint, export, SDK…; Key: JOB-1.6; Effort: L; Notes: Closed after spec import (family 1 of 8, PR #7993); the other families are #7996–#8003 below. |
| 67 | ✅ [#7905](https://github.com/apiome/apiome/issues/7905) | — | ? | API contract for jobs: submit, wait briefly, then poll — one job resource for REST, CLI and UI; Key: JOB-1.7; Effort: M; Notes: Imports follow it; each family adopts `app.job_api` as it moves. UI screens other than the catalog import move to the shared poller with #7850 (open). |
| 68 | ✅ [#7906](https://github.com/apiome/apiome/issues/7906) | — | ? | Stuck work and retention under the new contract: fold the existing queue bugs into the job…; Key: JOB-1.8; Effort: M; Notes: Closed after webhook delivery (#7537, #7544; PR #7995); the remaining queues are the rows below #8003. |
| 69 | ✅ [#7996](https://github.com/apiome/apiome/issues/7996) | — | ? | Move the synchronous catalog imports into the worker; Key: JOB-1.13; Effort: S; Notes: Split from #7904; the rest of family 1. |
| 70 | ✅ [#7997](https://github.com/apiome/apiome/issues/7997) | — | ? | Move export and artifact generation into the worker; Key: JOB-1.14; Effort: M; Notes: Closes #7547. Export jobs run as `export.run`; the synchronous `/export/document` emit still answers in the request. |
| 71 | ✅ [#7998](https://github.com/apiome/apiome/issues/7998) | — | ? | Move lint and style-guide evaluation into the worker; Key: JOB-1.15; Effort: M; Notes: Job kind `lint.revision`; lint fix, publish pre-check, conversion and check-suite lint move with their families. |
| 72 | ✅ [#7999](https://github.com/apiome/apiome/issues/7999) | — | ? | Move conversion and round-trip into the worker; Key: JOB-1.16; Effort: M |
| 73 | ✅ [#8000](https://github.com/apiome/apiome/issues/8000) | — | ? | Move SDK regeneration and publish into the worker; Key: JOB-1.17; Effort: M; Notes: `sdk.publish` job kind; regeneration is the scheduled `sweep.sdk_regen`. SDK git delivery still builds in the request (pending move). |
| 74 | ✅ [#8001](https://github.com/apiome/apiome/issues/8001) | — | ? | Move contract, schema-suite and verification runs into the worker; Key: JOB-1.18; Effort: M; Notes: Closes #7573. Contract runs (`contract.run`) and pact commit statuses (`pact.commit_status`) done; schema-suite and hosted verification runs remain. |
| 75 | ✅ [#8002](https://github.com/apiome/apiome/issues/8002) | — | ? | Move MCP discovery, probes and health checks into the worker; Key: JOB-1.19; Effort: M |
| 76 | ✅ [#8003](https://github.com/apiome/apiome/issues/8003) | — | ? | Move notification and e-mail sends and the remaining `BackgroundTasks` into the worker; Key: JOB-1.20; Effort: M; Notes: Carries #7904's last two acceptance criteria. |
| 77 | ✅ [#7538](https://github.com/apiome/apiome/issues/7538) | — | ? | A crashed repository file scan leaves its job `running` forever and silently blocks…; Key: RCH-15; Effort: S; Notes: Rest of #7906: one queue per PR. |
| 78 | ✅ [#7539](https://github.com/apiome/apiome/issues/7539) | — | ? | An MCP discovery job left `queued` / `running` blocks its endpoint from ever being…; Key: RCH-16; Effort: S; Notes: High severity. Can land with #8002. |
| 79 | ⬜ [#7545](https://github.com/apiome/apiome/issues/7545) | — | ? | Auto-export queue: one tenant at its export-slot cap starves every other tenant; Key: RCH-22; Effort: S |
| 80 | ✅ [#7572](https://github.com/apiome/apiome/issues/7572) | — | ? | Contracts draft-change sweep joins every automatic contract to every unpublished version…; Key: RCH-49; Effort: S |
| 81 | ✅ [#7787](https://github.com/apiome/apiome/issues/7787) | — | ? | Retention exists on paper: nine purge functions are never scheduled, several delete…; Key: RDB-18; Effort: S |
| 82 | ⬜ [#7792](https://github.com/apiome/apiome/issues/7792) | — | ? | The usage sweep (V290) missed the treatment its agent twin got in V429; small…; Key: RDB-23; Effort: S |
| 83 | ✅ [#7907](https://github.com/apiome/apiome/issues/7907) | — | ? | See and operate the queue: metrics, an admin view, alerts and a runbook; Key: JOB-1.9; Effort: M; Notes: Metrics and alerts only; the admin pages are below. |
| 84 | ⬜ [#7909](https://github.com/apiome/apiome/issues/7909) | — | ? | Tests for job handling against a real database: crash, retry, idempotency, fairness, deploy skew; Key: JOB-1.11; Effort: M |
| 85 | ✅ [#7910](https://github.com/apiome/apiome/issues/7910) | — | ? | Documentation and upgrade notes for job handling; Key: JOB-1.12; Effort: S |

## 5. Release 1.0: high-severity hardening and the gate

_Restructured 2026-12-16: 1.0 hardens what exists. Every high-severity ticket from the hardening epics is a row here, security first, then data integrity, the import fixes, the CLI, and performance and availability. They are not sized yet (Effort: —); size each when it is picked up. New features and refactors moved to section 6._

| # | Ticket | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- |
| 86 | ⬜ [#7676](https://github.com/apiome/apiome/issues/7676) | — | ? | All 31 workflows use self-hosted runners in a public repository; 18 run pull-request code on…; Key: RCC-11; Effort: —; Notes: Security: blocks release. |
| 87 | ⬜ [#7584](https://github.com/apiome/apiome/issues/7584) | — | ? | Try It credentials are stored per scheme name, so one publisher's token is sent to another…; Key: RCB-5; Effort: —; Notes: Security: a token sent to another publisher. |
| 88 | ⬜ [#7775](https://github.com/apiome/apiome/issues/7775) | — | ? | `users create` and `users set-password` write a column that sign-in no longer reads; Key: RDB-6; Effort: —; Notes: Sign-in. |
| 89 | ⬜ [#7781](https://github.com/apiome/apiome/issues/7781) | — | ? | Write-once triggers reject the database's own foreign-key actions: deleting a user, project or…; Key: RDB-12; Effort: —; Notes: Deleting a user or project. |
| 90 | ⬜ [#7536](https://github.com/apiome/apiome/issues/7536) | — | ? | `publish_version` commits the publish before class schemas, notifications and the audit row…; Key: RCH-13; Effort: —; Notes: Publish integrity. |
| 91 | ⬜ [#7859](https://github.com/apiome/apiome/issues/7859) | — | ? | Versions page: "Append to changelog" saves with another revision's form state; late responses…; Key: RCU-55; Effort: —; Notes: Data written to the wrong revision. |
| 92 | ⬜ [#7864](https://github.com/apiome/apiome/issues/7864) | — | ? | Switching workspace leaves screens on the previous tenant's rows and permissions; a refused…; Key: RCU-60; Effort: —; Notes: Cross-tenant display. |
| 93 | ⬜ [#7874](https://github.com/apiome/apiome/issues/7874) | — | ? | Editors that overwrite stored data: the primitive editor rewrites the schema from a lossy…; Key: RCU-70; Effort: —; Notes: Data overwritten by editors. |
| 94 | ⬜ [#7738](https://github.com/apiome/apiome/issues/7738) | — | ? | One unstorable consumer-capture call fails the whole flush for every tenant; Key: RMK-14; Effort: — |
| 95 | ⬜ [#7872](https://github.com/apiome/apiome/issues/7872) | — | ? | OpenAPI import drops `$ref` parameters, responses and request bodies, and collapses all…; Key: RCU-68; Effort: —; Notes: Import data loss; gates #7930. |
| 96 | ⬜ [#7836](https://github.com/apiome/apiome/issues/7836) | — | ? | Schemas whose class name differs from the schema key lose their path links on import; Key: RCU-32; Effort: —; Notes: Import; gates #7930. |
| 97 | ⬜ [#7873](https://github.com/apiome/apiome/issues/7873) | — | ? | Format converters lose or invent content on ordinary input: Swagger 2, Protobuf, GraphQL,…; Key: RCU-69; Effort: —; Notes: Import and conversion; gates #7930. |
| 98 | ⬜ [#7860](https://github.com/apiome/apiome/issues/7860) | — | ? | Two reference walks are factorial in the size of a reference cycle: large real specs hang the…; Key: RCU-56; Effort: —; Notes: Import hangs; gates #7930. |
| 99 | ⬜ [#7858](https://github.com/apiome/apiome/issues/7858) | — | ? | The import wizard can analyse and import a different document than the one on screen, start…; Key: RCU-54; Effort: —; Notes: Import wizard; gates #7930. |
| 100 | ⬜ [#7680](https://github.com/apiome/apiome/issues/7680) | — | ? | A tenant given as a UUID breaks every tenant-scoped command (`limit=200` against a server…; Key: RCC-15; Effort: — |
| 101 | ⬜ [#7681](https://github.com/apiome/apiome/issues/7681) | — | ? | Export job download never checks the HTTP status: an error body is written as the artifact,…; Key: RCC-16; Effort: — |
| 102 | ⬜ [#7682](https://github.com/apiome/apiome/issues/7682) | — | ? | `apiome operations show` calls REST routes that do not exist, and ignores which operation was…; Key: RCC-17; Effort: — |
| 103 | ⬜ [#7683](https://github.com/apiome/apiome/issues/7683) | — | ? | `projects export` silently truncates the "whole project" backup, and many list reads ignore…; Key: RCC-18; Effort: — |
| 104 | ⬜ [#7684](https://github.com/apiome/apiome/issues/7684) | — | ? | `import auto -` (stdin) can never import an OpenAPI document; URL sources are fetched twice; Key: RCC-19; Effort: — |
| 105 | ⬜ [#7685](https://github.com/apiome/apiome/issues/7685) | — | ? | The CLI's OpenAPI normalisers rewrite every mapping in the document — examples, defaults and…; Key: RCC-20; Effort: — |
| 106 | ⬜ [#7540](https://github.com/apiome/apiome/issues/7540) | — | ? | Saved MCP catalog searches: every create, and every update of `filters`, returns 500; Key: RCH-17; Effort: — |
| 107 | ⬜ [#7535](https://github.com/apiome/apiome/issues/7535) | — | ? | Format-detection regexes are quadratic on blank-line runs — one detect call can freeze the…; Key: RCH-12; Effort: —; Notes: Availability. |
| 108 | ⬜ [#7563](https://github.com/apiome/apiome/issues/7563) | — | ? | Lint report GET runs document rebuild, linting and DB writes on the event loop; Key: RCH-40; Effort: — |
| 109 | ⬜ [#7564](https://github.com/apiome/apiome/issues/7564) | — | ? | xRegistry, `agents.json` and `llms.txt` read every published version of the tenant — with…; Key: RCH-41; Effort: — |
| 110 | ⬜ [#7565](https://github.com/apiome/apiome/issues/7565) | — | ? | Mock data plane blocks the event loop, re-hashes the whole spec and opens a new HTTP client on…; Key: RCH-42; Effort: — |
| 111 | ⬜ [#7746](https://github.com/apiome/apiome/issues/7746) | — | ? | Every validation call deep-copies the whole OpenAPI document and rebuilds its validator; Key: RMK-22; Effort: — |
| 112 | ⬜ [#7747](https://github.com/apiome/apiome/issues/7747) | — | ? | Sandbox and preview verify and compile the whole bundle on every request; Key: RMK-23; Effort: — |
| 113 | ⬜ [#7755](https://github.com/apiome/apiome/issues/7755) | — | ? | The gRPC mock is unreachable on a cold cache and goes dark again every spec-cache TTL; Key: RMK-31; Effort: — |
| 114 | ⬜ [#7756](https://github.com/apiome/apiome/issues/7756) | — | ? | GraphQL mock: small anonymous queries block the event loop — aliased introspection bypasses…; Key: RMK-32; Effort: — |
| 115 | ⬜ [#7854](https://github.com/apiome/apiome/issues/7854) | — | ? | MCP Insight fires 12 + N requests on open (N = snapshots, up to 200), all eagerly; Key: RCU-50; Effort: — |
| 116 | ⬜ [#7610](https://github.com/apiome/apiome/issues/7610) | — | ? | SpecViewer serialises the whole spec on every render, and statically imports `yaml`; Key: RCB-31; Effort: — |
| 117 | ⬜ [#7593](https://github.com/apiome/apiome/issues/7593) | — | ? | Hydration mismatches: locale-dependent dates and numbers, `Date.now()` relative times,…; Key: RCB-14; Effort: — |
| 118 | ⬜ [#7592](https://github.com/apiome/apiome/issues/7592) | — | ? | Search palette, Try It relay, sample generation, the navbar logo and badge links ignore…; Key: RCB-13; Effort: — |
| 119 | ⬜ [#7620](https://github.com/apiome/apiome/issues/7620) | — | ? | The Browse image is built without a lockfile; the committed `package-lock.json` is stale; the…; Key: RCB-41; Effort: — |
| 120 | ⬜ [#7819](https://github.com/apiome/apiome/issues/7819) | — | ? | The app sends no security headers: no content security policy, no frame protection, no HSTS; Key: RCU-15; Effort: S; Notes: Security headers; start in report-only mode. |
| 121 | ⬜ [#7523](https://github.com/apiome/apiome/issues/7523) | — | ? | MVP Launch hardening — apiome-rest code review findings; Key: RCH-EPIC; Effort: triage (~34); Notes: Its high-severity tickets are the rows above. Triage, under #8039, the 34 open medium- and low-severity tickets: fix for 1.0, defer, or close. |
| 122 | ⬜ [#7579](https://github.com/apiome/apiome/issues/7579) | — | ? | MVP Launch hardening — apiome-browse code review findings; Key: RCB-EPIC; Effort: triage (~42); Notes: Its high-severity tickets are the rows above. Triage, under #8039, the 42 open medium- and low-severity tickets: fix for 1.0, defer, or close. |
| 123 | ⬜ [#7631](https://github.com/apiome/apiome/issues/7631) | — | ? | MVP Launch hardening — apiome-mcp code review findings; Key: RCM-EPIC; Effort: triage (~26); Notes: Its high-severity tickets are the rows above. Triage, under #8039, the 26 open medium- and low-severity tickets: fix for 1.0, defer, or close. |
| 124 | ⬜ [#7665](https://github.com/apiome/apiome/issues/7665) | — | ? | MVP Launch hardening — apiome-cli code review findings; Key: RCC-EPIC; Effort: triage (~47); Notes: Its high-severity tickets are the rows above. Triage, under #8039, the 47 open medium- and low-severity tickets: fix for 1.0, defer, or close. |
| 125 | ⬜ [#7724](https://github.com/apiome/apiome/issues/7724) | — | ? | MVP Launch hardening — apiome-mock code review findings; Key: RMK-EPIC; Effort: triage (~33); Notes: Its high-severity tickets are the rows above. Triage, under #8039, the 33 open medium- and low-severity tickets: fix for 1.0, defer, or close. |
| 126 | ⬜ [#7769](https://github.com/apiome/apiome/issues/7769) | — | ? | MVP Launch hardening — apiome-db code and design review findings; Key: RDB-EPIC; Effort: triage (~24); Notes: Its high-severity tickets are the rows above. Triage, under #8039, the 24 open medium- and low-severity tickets: fix for 1.0, defer, or close. |
| 127 | ⬜ [#7804](https://github.com/apiome/apiome/issues/7804) | — | ? | MVP Launch hardening — apiome-ui code and design review findings; Key: RCU-EPIC; Effort: triage (~53); Notes: Its high-severity tickets are the rows above. Triage, under #8039, the 53 open medium- and low-severity tickets: fix for 1.0, defer, or close. |
| 128 | ⬜ [#7877](https://github.com/apiome/apiome/issues/7877) | — | ? | MVP Launch hardening — dead code that can be removed, all packages; Key: RDC-EPIC; Effort: triage (~13); Notes: It has no high-severity tickets. Triage, under #8039, the 13 open medium- and low-severity tickets: fix for 1.0, defer, or close. |
| 129 | ⬜ [#8039](https://github.com/apiome/apiome/issues/8039) | — | ? | Release gate for 1.0: triage the hardening epics, check the release end to end, cut it; Key: REL-1; Effort: M; Notes: Last. |

## 6. After 1.0

_Moved out of the 1.0 release on 2026-12-16, at the owner's request: they are new features or refactors, not hardening. Each issue is labelled `triage:deferred`; add them to [Apiome: Immediately After MVP Launch](https://github.com/orgs/apiome/projects/135). Build them from a new OOE after 1.0._

### Jobs admin console (was section 3, JOB-2)

| # | Ticket | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- |
| — | ~~[#7912](https://github.com/apiome/apiome/issues/7912)~~ | — | ? | ~~Record what every job did: attempts, events and captured logs; Key: JOB-2.1; Effort: M~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7913](https://github.com/apiome/apiome/issues/7913)~~ | — | ? | ~~Worker and scheduler registry: who is running, on what version, doing what; Key: JOB-2.2; Effort: M~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7914](https://github.com/apiome/apiome/issues/7914)~~ | — | ? | ~~Admin API for jobs: list, detail, attempts, events, logs, schedules and workers; Key: JOB-2.3; Effort: M~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7915](https://github.com/apiome/apiome/issues/7915)~~ | — | ? | ~~Admin console: Jobs overview page; Key: JOB-2.4; Effort: M~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7916](https://github.com/apiome/apiome/issues/7916)~~ | — | ? | ~~Admin console: job list with filters and saved views; Key: JOB-2.5; Effort: M~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7917](https://github.com/apiome/apiome/issues/7917)~~ | — | ? | ~~Admin console: job detail — timeline, attempts, result and log viewer; Key: JOB-2.6; Effort: L; Notes: **Stop here and record a demo video:** queue a job, follow its log live, retry a failure.~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7918](https://github.com/apiome/apiome/issues/7918)~~ | — | ? | ~~Admin console: Schedules and Workers pages; Key: JOB-2.7; Effort: M~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#8004](https://github.com/apiome/apiome/issues/8004)~~ | — | ? | ~~Admin console: named operator accounts with two-factor sign-in, so admin actions have an actor; Key: RCU-73; Effort: L; Notes: Follow-up to #7812; #7919 needs it.~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7919](https://github.com/apiome/apiome/issues/7919)~~ | — | ? | ~~Operator actions on jobs, with an audit trail: retry, cancel, pause, run now; Key: JOB-2.8; Effort: M; Notes: Needs #8004 for a named operator.~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7920](https://github.com/apiome/apiome/issues/7920)~~ | — | ? | ~~Job audit export and retention settings; Key: JOB-2.9; Effort: S~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7921](https://github.com/apiome/apiome/issues/7921)~~ | — | ? | ~~Docs, help entries, fixtures and tests for the admin Jobs pages; Key: JOB-2.10; Effort: S~~ → after 1.0, *Apiome: Immediately After MVP Launch* |

### Quality over time (was section 4)

| # | Ticket | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- |
| — | ~~[#7923](https://github.com/apiome/apiome/issues/7923)~~ | — | ? | ~~Quality history on the server: a snapshot every time an API is scored; Key: QOT-1.1; Effort: M; Notes: First: everything else reads this history. Record coverage with every snapshot.~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7924](https://github.com/apiome/apiome/issues/7924)~~ | — | ? | ~~Say what got worse: regression detection with the change, the rules and the author; Key: QOT-1.2; Effort: M~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7925](https://github.com/apiome/apiome/issues/7925)~~ | — | ? | ~~The ratchet: a gate that stops quality from dropping, on publish and in CI; Key: QOT-1.3; Effort: M; Notes: One verdict combining lint, breaking changes and contract results. Advisory mode by default.~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7926](https://github.com/apiome/apiome/issues/7926)~~ | — | ? | ~~Tell people when an API degrades: notifications, e-mail, webhooks and a weekly digest; Key: QOT-1.4; Effort: S~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7927](https://github.com/apiome/apiome/issues/7927)~~ | — | ? | ~~Keep watching: scheduled re-checks of connected repositories and live sources; Key: QOT-1.5; Effort: M~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7928](https://github.com/apiome/apiome/issues/7928)~~ | — | ? | ~~One guided path from findings to a better API; Key: QOT-1.6; Effort: M~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7929](https://github.com/apiome/apiome/issues/7929)~~ | — | ? | ~~The map: every API, its quality, its trend and its owner on one page — and a report to share; Key: QOT-1.7; Effort: M; Notes: Coverage is drawn as a graph beside the score on the project detail.~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7930](https://github.com/apiome/apiome/issues/7930)~~ | — | ? | ~~First run: bring your API and see your score in five minutes; Key: QOT-1.8; Effort: M; Notes: Gated by the import fixes #7872, #7836, #7873, #7860, #7858 — do those first.~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7931](https://github.com/apiome/apiome/issues/7931)~~ | — | ? | ~~Docs, CLI and Action reference, tests and the demo video for quality over time; Key: QOT-1.9; Effort: S; Notes: **Stop here and record the demo video:** import an API, improve it, break it in a pull request, watch the gate stop it.~~ → after 1.0, *Apiome: Immediately After MVP Launch* |

### Demo videos for work already shipped (was section 4a)

Cheap, and useful for the launch: record any of them around 1.0 if wanted.

| # | Ticket | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- |
| — | ~~[#7163](https://github.com/apiome/apiome/issues/7163)~~ | — | ? | ~~Pact Broker core demo video: 5-minute script; Key: PFX-EPIC-1; Effort: S~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7164](https://github.com/apiome/apiome/issues/7164)~~ | — | ? | ~~Bi-directional contract testing demo video: 5-minute script; Key: PFX-EPIC-2; Effort: S~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7165](https://github.com/apiome/apiome/issues/7165)~~ | — | ? | ~~Hosted provider verifier demo video: 4-minute script; Key: PFX-EPIC-3; Effort: S~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7166](https://github.com/apiome/apiome/issues/7166)~~ | — | ? | ~~Pact CLI and CI demo video: 4-minute script; Key: PFX-EPIC-4; Effort: S~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7167](https://github.com/apiome/apiome/issues/7167)~~ | — | ? | ~~Contracts workspace UI demo video: 5-minute script; Key: PFX-EPIC-5; Effort: S~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7168](https://github.com/apiome/apiome/issues/7168)~~ | — | ? | ~~Pact Broker migration and governance demo video: 4-minute script; Key: PFX-EPIC-6; Effort: S~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7169](https://github.com/apiome/apiome/issues/7169)~~ | — | ? | ~~Contracts in specs, gates and registry demo video: 4-minute script; Key: PFX-EPIC-7; Effort: S~~ → after 1.0, *Apiome: Immediately After MVP Launch* |

### Structural work (was section 5)

| # | Ticket | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- |
| — | ~~[#7845](https://github.com/apiome/apiome/issues/7845)~~ | — | ? | ~~One REST client for the BFF: the service token is hand-minted in ~66 route files, the base…; Key: RCU-41; Effort: L~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7870](https://github.com/apiome/apiome/issues/7870)~~ | — | ? | ~~One tenant-keyed client data layer instead of about 30 hand-written API wrappers and effect…; Key: RCU-66; Effort: XL; Notes: About three weeks; split by feature area (pacts, contracts, agreements, …).~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7876](https://github.com/apiome/apiome/issues/7876)~~ | — | ? | ~~Detect a newer deployed UI version and force a refresh when the open session is out of date; Key: RCU-72; Effort: M~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7908](https://github.com/apiome/apiome/issues/7908)~~ | — | ? | ~~Extract the `apiome-jobs` project: engine library, worker and scheduler in their own package…; Key: JOB-1.10; Effort: L; Notes: Only after step 3 has run in production for a release.~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
| — | ~~[#7578](https://github.com/apiome/apiome/issues/7578)~~ | — | ? | ~~Spike: port the concurrency-bound planes of apiome-rest to Go (assessment and staged plan); Key: RCH-55; Effort: M; Notes: Only after step 3: assess Go for the API tier.~~ → after 1.0, *Apiome: Immediately After MVP Launch* |
