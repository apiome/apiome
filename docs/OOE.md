# MVP Launch — Order of Execution

_Drafted 2026-12-06; progress updated 2026-12-11; section 2a added 2026-12-13. A checklist, top to bottom. Status lives in the projects: [Apiome: MVP Launch](https://github.com/orgs/apiome/projects/132) and [Apiome: MVP Launch Hardening](https://github.com/orgs/apiome/projects/134). This release was planned as RC10 ([`RC10_PLAN.md`](RC10_PLAN.md)); Contract Agreements were removed from it on 2026-12-06. Work scheduled straight after launch — runtime drift, agent readiness for APIs, fixes as pull requests and the public trust page — is in [Apiome: Immediately After MVP Launch](https://github.com/orgs/apiome/projects/135)._

> Every company runs on APIs. Apiome is the map. Your APIs reflect your company's image — Apiome helps you improve them and keep them that way.

Rules: work in order; tick the box when the ticket is closed; if a ticket is deferred, strike the row and say where it went.

**Effort** (estimated 2026-12-06, one developer working with an agent, including tests, docs and review): **XS** under half a day · **S** about a day · **M** two to three days · **L** about a week · **XL** more than two weeks — split it before starting. The JOB and QOT sizes are the ones written on those tickets. An epic row shows **(~N)**, the number of its open tickets not listed elsewhere here; at about a day each, that is roughly N working days.

| Section | Open | XS | S | M | L | XL | About (working days) |
|---|---|---|---|---|---|---|---|
| 1. Fix now | 0 | — | — | — | — | — | done |
| 2. Safety net and clean-up | 0 | — | — | — | — | — | done |
| 2a. Scope boundary and format maturity | 9 | 0 | 4 | 4 | 1 | 0 | ~19 (4 weeks) |
| 3. Job handling | 28 | 0 | 10 | 16 | 2 | 0 | ~60 (12 weeks) |
| 4. Quality over time | 9 | 0 | 2 | 7 | 0 | 0 | ~20 (4 weeks) |
| 4a. Demo videos | 7 | 0 | 7 | 0 | 0 | 0 | ~7 (1½ weeks) |
| 5. Remaining hardening and the release gate | 15 | 0 | 1 | 2 | 4 | 8 | ~344 — about 309 of them are the epics' open tickets; the gate needs those triaged, not all fixed |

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
| 52 | ⬜ [#8017](https://github.com/apiome/apiome/issues/8017) | — | ? | Maturity in the format registry: stable (OpenAPI/Swagger, AsyncAPI, GraphQL, Protobuf/gRPC, JSON Schema, Avro, Arazzo, Postman), round-trip tested in CI, and beta for the rest; Key: FMT-1; Effort: M; Notes: Stable list confirmed 2026-12-13. Everything below reads this field. |
| 53 | ⬜ [#8018](https://github.com/apiome/apiome/issues/8018) | — | ? | Show Beta wherever a format is chosen or shown in the UI; Key: FMT-2; Effort: M |
| 54 | ⬜ [#8019](https://github.com/apiome/apiome/issues/8019) | — | ? | Maturity in the CLI, MCP tools and API results; Key: FMT-3; Effort: S |
| 55 | ⬜ [#8020](https://github.com/apiome/apiome/issues/8020) | — | ? | Documentation and counts by maturity: "N stable, M beta" in the README, a Format maturity page; Key: FMT-4; Effort: S |
| 56 | ⬜ [#8021](https://github.com/apiome/apiome/issues/8021) | — | ? | Rename the user-facing "Catalog" to "API Library" (UI, docs, README, CLI help, MCP descriptions); internal identifiers after 1.0; Key: SCP-2; Effort: L; Notes: Name confirmed 2026-12-13. After SCP-3 and SCP-4, so removed pages are not renamed. |
| 57 | ⬜ [#8022](https://github.com/apiome/apiome/issues/8022) | — | ? | Scope wording audit, "API quality" everywhere, and a wordlist check in CI; Key: SCP-5; Effort: S; Notes: Last: it guards everything above. |

## 3. Job handling

Move background work out of apiome-rest before building more features on it. From here on, no new sweeps or background tasks in the REST process.

| # | Ticket | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- |
| 58 | ✅ [#7899](https://github.com/apiome/apiome/issues/7899) | — | ? | Job contract and decision record: one way to queue, claim, retry and report background work; Key: JOB-1.1; Effort: M |
| 59 | ✅ [#7900](https://github.com/apiome/apiome/issues/7900) | — | ? | Database: the shared job table, wake-up notification, indexes and plan-check entries; Key: JOB-1.2; Effort: M |
| 60 | ✅ [#7901](https://github.com/apiome/apiome/issues/7901) | — | ? | Run apiome-rest as three commands from one image: `api`, `worker`, `scheduler`; Key: JOB-1.3; Effort: M |
| 61 | ✅ [#7902](https://github.com/apiome/apiome/issues/7902) | — | ? | Scheduler: move the 19 in-process sweeps out of the API process; Key: JOB-1.4; Effort: L |
| 62 | ✅ [#7903](https://github.com/apiome/apiome/issues/7903) | — | ? | Worker: the job runner (claim, heartbeat, time limit, retry, fairness, shutdown); Key: JOB-1.5; Effort: L |
| 63 | ✅ [#7904](https://github.com/apiome/apiome/issues/7904) | — | ? | Move on-demand engine work out of the request: import, conversion, lint, export, SDK…; Key: JOB-1.6; Effort: L; Notes: Closed after spec import (family 1 of 8, PR #7993); the other families are #7996–#8003 below. |
| 64 | ✅ [#7905](https://github.com/apiome/apiome/issues/7905) | — | ? | API contract for jobs: submit, wait briefly, then poll — one job resource for REST, CLI and UI; Key: JOB-1.7; Effort: M; Notes: Imports follow it; each family adopts `app.job_api` as it moves. UI screens other than the catalog import move to the shared poller with #7850 (open). |
| 65 | ✅ [#7906](https://github.com/apiome/apiome/issues/7906) | — | ? | Stuck work and retention under the new contract: fold the existing queue bugs into the job…; Key: JOB-1.8; Effort: M; Notes: Closed after webhook delivery (#7537, #7544; PR #7995); the remaining queues are the rows below #8003. |
| 66 | ✅ [#7996](https://github.com/apiome/apiome/issues/7996) | — | ? | Move the synchronous catalog imports into the worker; Key: JOB-1.13; Effort: S; Notes: Split from #7904; the rest of family 1. |
| 67 | ✅ [#7997](https://github.com/apiome/apiome/issues/7997) | — | ? | Move export and artifact generation into the worker; Key: JOB-1.14; Effort: M; Notes: Closes #7547. Export jobs run as `export.run`; the synchronous `/export/document` emit still answers in the request. |
| 68 | ✅ [#7998](https://github.com/apiome/apiome/issues/7998) | — | ? | Move lint and style-guide evaluation into the worker; Key: JOB-1.15; Effort: M; Notes: Job kind `lint.revision`; lint fix, publish pre-check, conversion and check-suite lint move with their families. |
| 69 | ✅ [#7999](https://github.com/apiome/apiome/issues/7999) | — | ? | Move conversion and round-trip into the worker; Key: JOB-1.16; Effort: M |
| 70 | ✅ [#8000](https://github.com/apiome/apiome/issues/8000) | — | ? | Move SDK regeneration and publish into the worker; Key: JOB-1.17; Effort: M; Notes: `sdk.publish` job kind; regeneration is the scheduled `sweep.sdk_regen`. SDK git delivery still builds in the request (pending move). |
| 71 | ✅ [#8001](https://github.com/apiome/apiome/issues/8001) | — | ? | Move contract, schema-suite and verification runs into the worker; Key: JOB-1.18; Effort: M; Notes: Closes #7573. Contract runs (`contract.run`) and pact commit statuses (`pact.commit_status`) done; schema-suite and hosted verification runs remain. |
| 72 | ✅ [#8002](https://github.com/apiome/apiome/issues/8002) | — | ? | Move MCP discovery, probes and health checks into the worker; Key: JOB-1.19; Effort: M |
| 73 | ✅ [#8003](https://github.com/apiome/apiome/issues/8003) | — | ? | Move notification and e-mail sends and the remaining `BackgroundTasks` into the worker; Key: JOB-1.20; Effort: M; Notes: Carries #7904's last two acceptance criteria. |
| 74 | ⬜ [#7538](https://github.com/apiome/apiome/issues/7538) | — | ? | A crashed repository file scan leaves its job `running` forever and silently blocks…; Key: RCH-15; Effort: S; Notes: Rest of #7906: one queue per PR. |
| 75 | ✅ [#7539](https://github.com/apiome/apiome/issues/7539) | — | ? | An MCP discovery job left `queued` / `running` blocks its endpoint from ever being…; Key: RCH-16; Effort: S; Notes: High severity. Can land with #8002. |
| 76 | ⬜ [#7545](https://github.com/apiome/apiome/issues/7545) | — | ? | Auto-export queue: one tenant at its export-slot cap starves every other tenant; Key: RCH-22; Effort: S |
| 77 | ⬜ [#7572](https://github.com/apiome/apiome/issues/7572) | — | ? | Contracts draft-change sweep joins every automatic contract to every unpublished version…; Key: RCH-49; Effort: S |
| 78 | ⬜ [#7787](https://github.com/apiome/apiome/issues/7787) | — | ? | Retention exists on paper: nine purge functions are never scheduled, several delete…; Key: RDB-18; Effort: S |
| 79 | ⬜ [#7792](https://github.com/apiome/apiome/issues/7792) | — | ? | The usage sweep (V290) missed the treatment its agent twin got in V429; small…; Key: RDB-23; Effort: S |
| 80 | ⬜ [#7907](https://github.com/apiome/apiome/issues/7907) | — | ? | See and operate the queue: metrics, an admin view, alerts and a runbook; Key: JOB-1.9; Effort: M; Notes: Metrics and alerts only; the admin pages are below. |
| 81 | ⬜ [#7909](https://github.com/apiome/apiome/issues/7909) | — | ? | Tests for job handling against a real database: crash, retry, idempotency, fairness, deploy skew; Key: JOB-1.11; Effort: M |
| 82 | ⬜ [#7910](https://github.com/apiome/apiome/issues/7910) | — | ? | Documentation and upgrade notes for job handling; Key: JOB-1.12; Effort: S |
| 83 | ⬜ [#7912](https://github.com/apiome/apiome/issues/7912) | — | ? | Record what every job did: attempts, events and captured logs; Key: JOB-2.1; Effort: M |
| 84 | ⬜ [#7913](https://github.com/apiome/apiome/issues/7913) | — | ? | Worker and scheduler registry: who is running, on what version, doing what; Key: JOB-2.2; Effort: M |
| 85 | ⬜ [#7914](https://github.com/apiome/apiome/issues/7914) | — | ? | Admin API for jobs: list, detail, attempts, events, logs, schedules and workers; Key: JOB-2.3; Effort: M |
| 86 | ⬜ [#7915](https://github.com/apiome/apiome/issues/7915) | — | ? | Admin console: Jobs overview page; Key: JOB-2.4; Effort: M |
| 87 | ⬜ [#7916](https://github.com/apiome/apiome/issues/7916) | — | ? | Admin console: job list with filters and saved views; Key: JOB-2.5; Effort: M |
| 88 | ⬜ [#7917](https://github.com/apiome/apiome/issues/7917) | — | ? | Admin console: job detail — timeline, attempts, result and log viewer; Key: JOB-2.6; Effort: L; Notes: **Stop here and record a demo video:** queue a job, follow its log live, retry a failure. |
| 89 | ⬜ [#7918](https://github.com/apiome/apiome/issues/7918) | — | ? | Admin console: Schedules and Workers pages; Key: JOB-2.7; Effort: M |
| 90 | ⬜ [#8004](https://github.com/apiome/apiome/issues/8004) | — | ? | Admin console: named operator accounts with two-factor sign-in, so admin actions have an actor; Key: RCU-73; Effort: L; Notes: Follow-up to #7812; #7919 needs it. |
| 91 | ⬜ [#7919](https://github.com/apiome/apiome/issues/7919) | — | ? | Operator actions on jobs, with an audit trail: retry, cancel, pause, run now; Key: JOB-2.8; Effort: M; Notes: Needs #8004 for a named operator. |
| 92 | ⬜ [#7920](https://github.com/apiome/apiome/issues/7920) | — | ? | Job audit export and retention settings; Key: JOB-2.9; Effort: S |
| 93 | ⬜ [#7921](https://github.com/apiome/apiome/issues/7921) | — | ? | Docs, help entries, fixtures and tests for the admin Jobs pages; Key: JOB-2.10; Effort: S |

## 4. Quality over time

The headline feature set: improve your APIs and keep them that way. Alerts and scheduled re-checks run on the job system from step 3.

| # | Ticket | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- |
| 94 | ⬜ [#7923](https://github.com/apiome/apiome/issues/7923) | — | ? | Quality history on the server: a snapshot every time an API is scored; Key: QOT-1.1; Effort: M; Notes: First: everything else reads this history. Record coverage with every snapshot. |
| 95 | ⬜ [#7924](https://github.com/apiome/apiome/issues/7924) | — | ? | Say what got worse: regression detection with the change, the rules and the author; Key: QOT-1.2; Effort: M |
| 96 | ⬜ [#7925](https://github.com/apiome/apiome/issues/7925) | — | ? | The ratchet: a gate that stops quality from dropping, on publish and in CI; Key: QOT-1.3; Effort: M; Notes: One verdict combining lint, breaking changes and contract results. Advisory mode by default. |
| 97 | ⬜ [#7926](https://github.com/apiome/apiome/issues/7926) | — | ? | Tell people when an API degrades: notifications, e-mail, webhooks and a weekly digest; Key: QOT-1.4; Effort: S |
| 98 | ⬜ [#7927](https://github.com/apiome/apiome/issues/7927) | — | ? | Keep watching: scheduled re-checks of connected repositories and live sources; Key: QOT-1.5; Effort: M |
| 99 | ⬜ [#7928](https://github.com/apiome/apiome/issues/7928) | — | ? | One guided path from findings to a better API; Key: QOT-1.6; Effort: M |
| 100 | ⬜ [#7929](https://github.com/apiome/apiome/issues/7929) | — | ? | The map: every API, its quality, its trend and its owner on one page — and a report to share; Key: QOT-1.7; Effort: M; Notes: Coverage is drawn as a graph beside the score on the project detail. |
| 101 | ⬜ [#7930](https://github.com/apiome/apiome/issues/7930) | — | ? | First run: bring your API and see your score in five minutes; Key: QOT-1.8; Effort: M; Notes: Gated by the import fixes #7872, #7836, #7873, #7860, #7858 — do those first. |
| 102 | ⬜ [#7931](https://github.com/apiome/apiome/issues/7931) | — | ? | Docs, CLI and Action reference, tests and the demo video for quality over time; Key: QOT-1.9; Effort: S; Notes: **Stop here and record the demo video:** import an API, improve it, break it in a pull request, watch the gate stop it. |

## 4a. Demo videos for work already shipped

Pact and contract testing are done; only the recordings are open. Record once the related hardening fixes are in.

| # | Ticket | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- |
| 103 | ⬜ [#7163](https://github.com/apiome/apiome/issues/7163) | — | ? | Pact Broker core demo video: 5-minute script; Key: PFX-EPIC-1; Effort: S |
| 104 | ⬜ [#7164](https://github.com/apiome/apiome/issues/7164) | — | ? | Bi-directional contract testing demo video: 5-minute script; Key: PFX-EPIC-2; Effort: S |
| 105 | ⬜ [#7165](https://github.com/apiome/apiome/issues/7165) | — | ? | Hosted provider verifier demo video: 4-minute script; Key: PFX-EPIC-3; Effort: S |
| 106 | ⬜ [#7166](https://github.com/apiome/apiome/issues/7166) | — | ? | Pact CLI and CI demo video: 4-minute script; Key: PFX-EPIC-4; Effort: S |
| 107 | ⬜ [#7167](https://github.com/apiome/apiome/issues/7167) | — | ? | Contracts workspace UI demo video: 5-minute script; Key: PFX-EPIC-5; Effort: S |
| 108 | ⬜ [#7168](https://github.com/apiome/apiome/issues/7168) | — | ? | Pact Broker migration and governance demo video: 4-minute script; Key: PFX-EPIC-6; Effort: S |
| 109 | ⬜ [#7169](https://github.com/apiome/apiome/issues/7169) | — | ? | Contracts in specs, gates and registry demo video: 4-minute script; Key: PFX-EPIC-7; Effort: S |

## 5. Remaining hardening and the release gate

After features freeze. Work each epic's remaining tickets, then the structural items, then the gate.

| # | Ticket | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- |
| 110 | ⬜ [#7523](https://github.com/apiome/apiome/issues/7523) | — | ? | MVP Launch hardening — apiome-rest code review findings; Key: RCH-EPIC; Effort: XL (~45); Notes: Work the open tickets high severity first. 45 open beyond the rows above (11 high, 25 medium, 9 low). |
| 111 | ⬜ [#7579](https://github.com/apiome/apiome/issues/7579) | — | ? | MVP Launch hardening — apiome-browse code review findings; Key: RCB-EPIC; Effort: XL (~47); Notes: Remaining tickets, high severity first. 47 open beyond the rows above (5 high, 32 medium, 10 low). |
| 112 | ⬜ [#7631](https://github.com/apiome/apiome/issues/7631) | — | ? | MVP Launch hardening — apiome-mcp code review findings; Key: RCM-EPIC; Effort: XL (~26); Notes: Remaining tickets, high severity first. 26 open beyond the rows above (17 medium, 9 low). |
| 113 | ⬜ [#7665](https://github.com/apiome/apiome/issues/7665) | — | ? | MVP Launch hardening — apiome-cli code review findings; Key: RCC-EPIC; Effort: XL (~55); Notes: Remaining tickets, high severity first. 55 open beyond the rows above (7 high, 42 medium, 6 low). |
| 114 | ⬜ [#7724](https://github.com/apiome/apiome/issues/7724) | — | ? | MVP Launch hardening — apiome-mock code review findings; Key: RMK-EPIC; Effort: XL (~38); Notes: Remaining tickets, high severity first. 38 open beyond the rows above (5 high, 30 medium, 3 low). |
| 115 | ⬜ [#7769](https://github.com/apiome/apiome/issues/7769) | — | ? | MVP Launch hardening — apiome-db code and design review findings; Key: RDB-EPIC; Effort: XL (~26); Notes: Remaining tickets, high severity first. 26 open beyond the rows above (2 high, 22 medium, 2 low). |
| 116 | ⬜ [#7804](https://github.com/apiome/apiome/issues/7804) | — | ? | MVP Launch hardening — apiome-ui code and design review findings; Key: RCU-EPIC; Effort: XL (~57); Notes: Remaining tickets, high severity first. 57 open beyond the rows above (8 high, 44 medium, 5 low). |
| 117 | ⬜ [#7877](https://github.com/apiome/apiome/issues/7877) | — | ? | MVP Launch hardening — dead code that can be removed, all packages; Key: RDC-EPIC; Effort: L (~13); Notes: Finish the remaining removals and owner decisions. 13 open beyond the rows above (6 medium, 7 low), mostly pure deletions. |
| 118 | ⬜ [#7845](https://github.com/apiome/apiome/issues/7845) | — | ? | One REST client for the BFF: the service token is hand-minted in ~66 route files, the base…; Key: RCU-41; Effort: L |
| 119 | ⬜ [#7870](https://github.com/apiome/apiome/issues/7870) | — | ? | One tenant-keyed client data layer instead of about 30 hand-written API wrappers and effect…; Key: RCU-66; Effort: XL; Notes: About three weeks; split by feature area (pacts, contracts, agreements, …). |
| 120 | ⬜ [#7859](https://github.com/apiome/apiome/issues/7859) | — | ? | Versions page: "Append to changelog" saves with another revision's form state; late…; Key: RCU-55; Effort: L; Notes: Fix the bugs, then split the Versions page. |
| 121 | ⬜ [#7819](https://github.com/apiome/apiome/issues/7819) | — | ? | The app sends no security headers: no content security policy, no frame protection, no HSTS; Key: RCU-15; Effort: S; Notes: Security headers; start in report-only mode. |
| 122 | ⬜ [#7876](https://github.com/apiome/apiome/issues/7876) | — | ? | Detect a newer deployed UI version and force a refresh when the open session is out of date; Key: RCU-72; Effort: M |
| 123 | ⬜ [#7908](https://github.com/apiome/apiome/issues/7908) | — | ? | Extract the `apiome-jobs` project: engine library, worker and scheduler in their own package…; Key: JOB-1.10; Effort: L; Notes: Only after step 3 has run in production for a release. |
| 124 | ⬜ [#7578](https://github.com/apiome/apiome/issues/7578) | — | ? | Spike: port the concurrency-bound planes of apiome-rest to Go (assessment and staged plan); Key: RCH-55; Effort: M; Notes: Only after step 3: assess Go for the API tier. |
