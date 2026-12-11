# MVP Launch — Order of Execution

_Drafted 2026-12-06. A checklist, top to bottom. Status lives in the projects: [Apiome: MVP Launch](https://github.com/orgs/apiome/projects/132) and [Apiome: MVP Launch Hardening](https://github.com/orgs/apiome/projects/134). This release was planned as RC10 ([`RC10_PLAN.md`](RC10_PLAN.md)); Contract Agreements were removed from it on 2026-12-06. Work scheduled straight after launch — runtime drift, agent readiness for APIs, fixes as pull requests and the public trust page — is in [Apiome: Immediately After MVP Launch](https://github.com/orgs/apiome/projects/135)._

> Every company runs on APIs. Apiome is the map. Your APIs reflect your company's image — Apiome helps you improve them and keep them that way.

Rules: work in order; tick the box when the ticket is closed; if a ticket is deferred, strike the row and say where it went.

**Effort** (estimated 2026-12-06, one developer working with an agent, including tests, docs and review): **XS** under half a day · **S** about a day · **M** two to three days · **L** about a week · **XL** more than two weeks — split it before starting. The JOB and QOT sizes are the ones written on those tickets. An epic row shows **(~N)**, the number of its open tickets not listed elsewhere here; at about a day each, that is roughly N working days.

| Section | Open | XS | S | M | L | XL | About (working days) |
|---|---|---|---|---|---|---|---|
| 1. Fix now | 28 | 0 | 18 | 8 | 2 | 0 | ~48 (9–10 weeks) |
| 2. Safety net and clean-up | 12 | 2 | 6 | 3 | 1 | 0 | ~20 (4 weeks) |
| 3. Job handling | 21 | 0 | 3 | 14 | 4 | 0 | ~58 (11–12 weeks) |
| 4. Quality over time | 9 | 0 | 2 | 7 | 0 | 0 | ~20 (4 weeks) |
| 4a. Demo videos | 7 | 0 | 7 | 0 | 0 | 0 | ~7 (1½ weeks) |
| 5. Remaining hardening and the release gate | 15 | 0 | 1 | 2 | 4 | 8 | ~350 — about 315 of them are the epics' open tickets; the gate needs those triaged, not all fixed |

## 1. Fix now

Exploitable or data-losing today. Small and independent — do these before anything else.

| # | Done | Ticket | Key | What | Effort | Notes |
|---|---|---|---|---|---|---|
| 1 | ☑ | [#7822](https://github.com/apiome/apiome/issues/7822) | RCU-18 | Account takeover: the `oauth_link_intent` cookie is unsigned and never compared with the… | — | Fix first. Then check existing linked identities for ones added without a session. |
| 2 | ☑ | [#7823](https://github.com/apiome/apiome/issues/7823) | RCU-19 | Account takeover through link-first providers: Better Auth re-resolves the user by provider… | — | Check which unverified-e-mail providers are enabled in production. |
| 3 | ☑ | [#7833](https://github.com/apiome/apiome/issues/7833) | RCU-29 | Import accepts an `existingProjectId` from another tenant | — | |
| 4 | ☑ | [#7832](https://github.com/apiome/apiome/issues/7832) | RCU-28 | "Undo import" permanently deletes a pre-existing project | — | Until fixed, hide the Undo button for imports into an existing project. |
| 5 | ☑ | [#7835](https://github.com/apiome/apiome/issues/7835) | RCU-31 | `/api/ollama/chat` and `/api/ollama/models` have no authentication, and the chat cache is… | — | |
| 6 | ☑ | [#7805](https://github.com/apiome/apiome/issues/7805) | RCU-1 | Disabling a user does not end their sessions | — | Disabled users must lose their sessions. |
| 7 | ☑ | [#7806](https://github.com/apiome/apiome/issues/7806) | RCU-2 | The server-action membership guard ignores suspended members and disabled or soft-deleted… | — | |
| 8 | ☑ | [#7807](https://github.com/apiome/apiome/issues/7807) | RCU-3 | The Tenants page writes members and administrators by direct SQL, bypassing the seat limit,… | — | |
| 9 | ☑ | [#7524](https://github.com/apiome/apiome/issues/7524) | RCH-1 | Path link, content-type and copy-from-class routes act on other tenants' rows | M | |
| 10 | ☑ | [#7526](https://github.com/apiome/apiome/issues/7526) | RCH-3 | MCP catalog and mock write routes have no RBAC check — a Viewer can set credentials,… | L | Viewers must be read-only; add the MCP and mock rows to the role matrix. |
| 11 | ☑ | [#7527](https://github.com/apiome/apiome/issues/7527) | RCH-4 | Restricted-scope API keys bypass the scope allowlist on Browse optional-auth routes and the… | S | |
| 12 | ☑ | [#7528](https://github.com/apiome/apiome/issues/7528) | RCH-5 | Global rate limiter is bypassed by any made-up `X-API-Key`, lets one client throttle a… | M | |
| 13 | ☑ | [#7529](https://github.com/apiome/apiome/issues/7529) | RCH-6 | MCP outbound client can be pointed at loopback and at hostnames that resolve to private… | S | |
| 14 | ☑ | [#7580](https://github.com/apiome/apiome/issues/7580) | RCB-1 | Public changelogs can expose a private baseline version | M | |
| 15 | ☑ | [#7581](https://github.com/apiome/apiome/issues/7581) | RCB-2 | A disabled workspace's public content stays visible in Browse | M | |
| 16 | ☑ | [#7582](https://github.com/apiome/apiome/issues/7582) | RCB-3 | The Try It relay is an anonymous, unthrottled HTTP proxy to any public host | M | |
| 17 | ☑ | [#7583](https://github.com/apiome/apiome/issues/7583) | RCB-4 | `POST /api/try-it/sample` can be hung or OOM-killed by one small anonymous request;… | S | |
| 18 | ☑ | [#7632](https://github.com/apiome/apiome/issues/7632) | RCM-1 | Agent proxy: the response size cap is applied after httpx decompresses each chunk… | S | |
| 19 | ☑ | [#7633](https://github.com/apiome/apiome/issues/7633) | RCM-2 | Agent proxy: a spec-supplied `pattern` is evaluated on the event loop for every call (ReDoS) | S | |
| 20 | ☑ | [#7634](https://github.com/apiome/apiome/issues/7634) | RCM-3 | `spec.describe_operation` / `spec.describe_component`: `$ref` expansion is exponential and… | S | |
| 21 | ☑ | [#7635](https://github.com/apiome/apiome/issues/7635) | RCM-4 | A `tools/call` without `Authorization` authenticates as the key that opened the session | S | |
| 22 | ☑ | [#7637](https://github.com/apiome/apiome/issues/7637) | RCM-6 | Catalog MCP keys of a deleted or disabled workspace keep working, and its specs stay in listings | S | |
| 23 | ☑ | [#7638](https://github.com/apiome/apiome/issues/7638) | RCM-7 | `spec.search`, `spec.search_semantic` and `spec.list_tags` ignore the key's scope; the scope… | S | |
| 24 | ☑ | [#7666](https://github.com/apiome/apiome/issues/7666) | RCC-1 | `--spec FILE` with a relative `$ref` zips and uploads every JSON / YAML file under the… | S | |
| 25 | ☑ | [#7667](https://github.com/apiome/apiome/issues/7667) | RCC-2 | The credentials file is written world-readable and non-atomically, and every rewrite drops… | S | |
| 26 | ☑ | [#7668](https://github.com/apiome/apiome/issues/7668) | RCC-3 | A `.env` in the current directory can redirect the saved API key to another host | S | |
| 27 | ☑ | [#7725](https://github.com/apiome/apiome/issues/7725) | RMK-1 | The callback delivery log is process-wide: any mock's `__mock__/callbacks/deliveries`… | S | |
| 28 | ☑ | [#7726](https://github.com/apiome/apiome/issues/7726) | RMK-2 | A published spec can hang or OOM the single-worker event loop through example synthesis and… | M | |
| 29 | ☑ | [#7727](https://github.com/apiome/apiome/issues/7727) | RMK-3 | A scenario rule's `matches` regex can freeze the whole event loop for every tenant | S | |
| 30 | ☑ | [#7728](https://github.com/apiome/apiome/issues/7728) | RMK-4 | Anyone can exhaust a tenant's monthly mock quota and write junk rows to its usage and audit… | S | |
| 31 | ☑ | [#7729](https://github.com/apiome/apiome/issues/7729) | RMK-5 | No request body size limit on the hosted data plane; the internal routes parse the body… | S | |
| 32 | ☑ | [#7770](https://github.com/apiome/apiome/issues/7770) | RDB-1 | `migrate` drops the whole `apiome` schema when it cannot find its history table | M | Do before any further deploy that runs `migrate`. |
| 33 | ☑ | [#7771](https://github.com/apiome/apiome/issues/7771) | RDB-2 | The production backup wrapper points at a CLI path that does not exist, so no scheduled… | S | Confirm a backup file exists afterwards. |
| 34 | ☑ | [#7772](https://github.com/apiome/apiome/issues/7772) | RDB-3 | Encrypted full backups cannot be decrypted by any command, are never restore-tested, and the… | M | Finish with a real restore drill. |
| 35 | ☑ | [#7773](https://github.com/apiome/apiome/issues/7773) | RDB-4 | Backups stop working at about 512 MB / 1 GiB, a failed same-day dump deletes the existing… | L | |
| 36 | ☑ | [#7774](https://github.com/apiome/apiome/issues/7774) | RDB-5 | `seed` can be pointed at a real database: it installs published credentials, or rewrites… | S | |

## 2. Safety net and clean-up

Tests that actually run, then delete dead code so later steps have less to fix.

| # | Done | Ticket | Key | What | Effort | Notes |
|---|---|---|---|---|---|---|
| 37 | ☑ | [#7871](https://github.com/apiome/apiome/issues/7871) | RCU-67 | CI for apiome-ui: the sign-in journey gate is a no-op that reports success, ESLint never… | L | Do first: later fixes need these tests to exist. |
| 38 | ☑ | [#7795](https://github.com/apiome/apiome/issues/7795) | RDB-26 | Four of the five database-backed tests never run in CI, and the rest of the suite asserts on… | M | |
| 39 | ☑ | [#7662](https://github.com/apiome/apiome/issues/7662) | RCM-31 | CI never executes the catalog SQL, tests a different Python than it ships, builds the image… | M | |
| 40 | ☑ | [#7766](https://github.com/apiome/apiome/issues/7766) | RMK-42 | CI tests a different Python than it ships, never builds the image on PRs, pushes mutable… | S | |
| 41 | ☑ | [#7812](https://github.com/apiome/apiome/issues/7812) | RCU-8 | Admin console sign-in: rate limit bypass with a spoofed X-Forwarded-For, one shared… | M | Short-term fix shipped (global budget, right-most hop, bounded limiter, revocable `jti`). Named operator accounts + 2FA, which job audit (#7919) needs to name an operator, still need their own ticket. |
| 42 | ☑ | [#7887](https://github.com/apiome/apiome/issues/7887) | RDC-10 | apiome-rest: remove 51 definitions and one file that nothing references (about 855 lines) | XS | Pure deletion; no test changes. |
| 43 | ☑ | [#7891](https://github.com/apiome/apiome/issues/7891) | RDC-14 | apiome-ui: remove 38 files that nothing imports (9,415 lines) | S | Pure deletion. `template-loader.ts` stays (the suite uses it). |
| 44 | ☑ | [#7878](https://github.com/apiome/apiome/issues/7878) | RDC-1 | apiome-cli: remove the `repos` helper cluster — 9 modules (2,353 lines) and their tests… | S | Done together with #7712 (RCC-47). |
| 45 | ☑ | [#7879](https://github.com/apiome/apiome/issues/7879) | RDC-2 | apiome-cli: remove leftovers of the removed `data` and `types publish` commands and other… | S | |
| 46 | ☑ | [#7889](https://github.com/apiome/apiome/issues/7889) | RDC-12 | apiome-rest: 18 test files at the package root (3,532 lines) are never collected; remove or… | XS | |
| 47 | ☑ | [#7896](https://github.com/apiome/apiome/issues/7896) | RDC-19 | apiome-ui: remove the legacy sign-up sweep that runs at every start, orphan test scripts,… | S | Remove the legacy sign-up sweep before dropping its tables. |
| 48 | ☑ | [#7880](https://github.com/apiome/apiome/issues/7880) | RDC-3 | apiome-db: drop eight tables no package reads or writes (`groups`, `group_classes`,… | S | Check production row counts first. |

## 3. Job handling

Move background work out of apiome-rest before building more features on it. From here on, no new sweeps or background tasks in the REST process.

| # | Done | Ticket | Key | What | Effort | Notes |
|---|---|---|---|---|---|---|
| 49 | ☑ | [#7899](https://github.com/apiome/apiome/issues/7899) | JOB-1.1 | Job contract and decision record: one way to queue, claim, retry and report background work | M | Design first; everything below builds on it. |
| 50 | ☑ | [#7900](https://github.com/apiome/apiome/issues/7900) | JOB-1.2 | Database: the shared job table, wake-up notification, indexes and plan-check entries | M | |
| 51 | ☑ | [#7901](https://github.com/apiome/apiome/issues/7901) | JOB-1.3 | Run apiome-rest as three commands from one image: `api`, `worker`, `scheduler` | M | No code moves — same image, three commands. Measure API latency before and after. |
| 52 | ☑ | [#7902](https://github.com/apiome/apiome/issues/7902) | JOB-1.4 | Scheduler: move the 19 in-process sweeps out of the API process | L | |
| 53 | ☑ | [#7903](https://github.com/apiome/apiome/issues/7903) | JOB-1.5 | Worker: the job runner (claim, heartbeat, time limit, retry, fairness, shutdown) | L | |
| 54 | ☑ | [#7904](https://github.com/apiome/apiome/issues/7904) | JOB-1.6 | Move on-demand engine work out of the request: import, conversion, lint, export, SDK… | L | One engine family per PR, import first. Spec import done (family 1 of 8); next: the synchronous catalog imports, then export. |
| 55 | ☑ | [#7905](https://github.com/apiome/apiome/issues/7905) | JOB-1.7 | API contract for jobs: submit, wait briefly, then poll — one job resource for REST, CLI and UI | M | Imports follow it today; each family adopts `app.job_api` as it moves (#7904). UI screens other than the catalog import move to the shared poller with #7850. |
| 56 | ☑ | [#7906](https://github.com/apiome/apiome/issues/7906) | JOB-1.8 | Stuck work and retention under the new contract: fold the existing queue bugs into the job… | M | One queue per PR. Webhook delivery done (#7537, #7544); next: repository file scans (#7538), MCP discovery (#7539), auto-export (#7545), then the sweeps (#7572, #7787, #7792). |
| 57 | ☐ | [#7907](https://github.com/apiome/apiome/issues/7907) | JOB-1.9 | See and operate the queue: metrics, an admin view, alerts and a runbook | M | Metrics and alerts only; the admin pages are below. |
| 58 | ☐ | [#7909](https://github.com/apiome/apiome/issues/7909) | JOB-1.11 | Tests for job handling against a real database: crash, retry, idempotency, fairness, deploy skew | M | |
| 59 | ☐ | [#7910](https://github.com/apiome/apiome/issues/7910) | JOB-1.12 | Documentation and upgrade notes for job handling | S | |
| 60 | ☐ | [#7912](https://github.com/apiome/apiome/issues/7912) | JOB-2.1 | Record what every job did: attempts, events and captured logs | M | |
| 61 | ☐ | [#7913](https://github.com/apiome/apiome/issues/7913) | JOB-2.2 | Worker and scheduler registry: who is running, on what version, doing what | M | |
| 62 | ☐ | [#7914](https://github.com/apiome/apiome/issues/7914) | JOB-2.3 | Admin API for jobs: list, detail, attempts, events, logs, schedules and workers | M | |
| 63 | ☐ | [#7915](https://github.com/apiome/apiome/issues/7915) | JOB-2.4 | Admin console: Jobs overview page | M | |
| 64 | ☐ | [#7916](https://github.com/apiome/apiome/issues/7916) | JOB-2.5 | Admin console: job list with filters and saved views | M | |
| 65 | ☐ | [#7917](https://github.com/apiome/apiome/issues/7917) | JOB-2.6 | Admin console: job detail — timeline, attempts, result and log viewer | L | **Stop here and record a demo video:** queue a job, follow its log live, retry a failure. |
| 66 | ☐ | [#7918](https://github.com/apiome/apiome/issues/7918) | JOB-2.7 | Admin console: Schedules and Workers pages | M | |
| 67 | ☐ | [#7919](https://github.com/apiome/apiome/issues/7919) | JOB-2.8 | Operator actions on jobs, with an audit trail: retry, cancel, pause, run now | M | Needs #7812 for a named operator. |
| 68 | ☐ | [#7920](https://github.com/apiome/apiome/issues/7920) | JOB-2.9 | Job audit export and retention settings | S | |
| 69 | ☐ | [#7921](https://github.com/apiome/apiome/issues/7921) | JOB-2.10 | Docs, help entries, fixtures and tests for the admin Jobs pages | S | |

## 4. Quality over time

The headline feature set: improve your APIs and keep them that way. Alerts and scheduled re-checks run on the job system from step 3.

| # | Done | Ticket | Key | What | Effort | Notes |
|---|---|---|---|---|---|---|
| 70 | ☐ | [#7923](https://github.com/apiome/apiome/issues/7923) | QOT-1.1 | Quality history on the server: a snapshot every time an API is scored | M | First: everything else reads this history. Record coverage with every snapshot. |
| 71 | ☐ | [#7924](https://github.com/apiome/apiome/issues/7924) | QOT-1.2 | Say what got worse: regression detection with the change, the rules and the author | M | |
| 72 | ☐ | [#7925](https://github.com/apiome/apiome/issues/7925) | QOT-1.3 | The ratchet: a gate that stops quality from dropping, on publish and in CI | M | One verdict combining lint, breaking changes and contract results. Advisory mode by default. |
| 73 | ☐ | [#7926](https://github.com/apiome/apiome/issues/7926) | QOT-1.4 | Tell people when an API degrades: notifications, e-mail, webhooks and a weekly digest | S | |
| 74 | ☐ | [#7927](https://github.com/apiome/apiome/issues/7927) | QOT-1.5 | Keep watching: scheduled re-checks of connected repositories and live sources | M | |
| 75 | ☐ | [#7928](https://github.com/apiome/apiome/issues/7928) | QOT-1.6 | One guided path from findings to a better API | M | |
| 76 | ☐ | [#7929](https://github.com/apiome/apiome/issues/7929) | QOT-1.7 | The map: every API, its quality, its trend and its owner on one page — and a report to share | M | Coverage is drawn as a graph beside the score on the project detail. |
| 77 | ☐ | [#7930](https://github.com/apiome/apiome/issues/7930) | QOT-1.8 | First run: bring your API and see your score in five minutes | M | Gated by the import fixes #7872, #7836, #7873, #7860, #7858 — do those first. |
| 78 | ☐ | [#7931](https://github.com/apiome/apiome/issues/7931) | QOT-1.9 | Docs, CLI and Action reference, tests and the demo video for quality over time | S | **Stop here and record the demo video:** import an API, improve it, break it in a pull request, watch the gate stop it. |

## 4a. Demo videos for work already shipped

Pact and contract testing are done; only the recordings are open. Record once the related hardening fixes are in.

| # | Done | Ticket | Key | What | Effort | Notes |
|---|---|---|---|---|---|---|
| 79 | ☐ | [#7163](https://github.com/apiome/apiome/issues/7163) | PFX-EPIC-1 | Pact Broker core demo video: 5-minute script | S | |
| 80 | ☐ | [#7164](https://github.com/apiome/apiome/issues/7164) | PFX-EPIC-2 | Bi-directional contract testing demo video: 5-minute script | S | |
| 81 | ☐ | [#7165](https://github.com/apiome/apiome/issues/7165) | PFX-EPIC-3 | Hosted provider verifier demo video: 4-minute script | S | |
| 82 | ☐ | [#7166](https://github.com/apiome/apiome/issues/7166) | PFX-EPIC-4 | Pact CLI and CI demo video: 4-minute script | S | |
| 83 | ☐ | [#7167](https://github.com/apiome/apiome/issues/7167) | PFX-EPIC-5 | Contracts workspace UI demo video: 5-minute script | S | |
| 84 | ☐ | [#7168](https://github.com/apiome/apiome/issues/7168) | PFX-EPIC-6 | Pact Broker migration and governance demo video: 4-minute script | S | |
| 85 | ☐ | [#7169](https://github.com/apiome/apiome/issues/7169) | PFX-EPIC-7 | Contracts in specs, gates and registry demo video: 4-minute script | S | |

## 5. Remaining hardening and the release gate

After features freeze. Work each epic's remaining tickets, then the structural items, then the gate.

| # | Done | Ticket | Key | What | Effort | Notes |
|---|---|---|---|---|---|---|
| 86 | ☐ | [#7523](https://github.com/apiome/apiome/issues/7523) | RCH-EPIC | MVP Launch hardening — apiome-rest code review findings | XL (~49) | Work the open tickets high severity first. 49 open beyond the rows above (12 high, 28 medium, 9 low). |
| 87 | ☐ | [#7579](https://github.com/apiome/apiome/issues/7579) | RCB-EPIC | MVP Launch hardening — apiome-browse code review findings | XL (~47) | Remaining tickets, high severity first. 47 open beyond the rows above (5 high, 32 medium, 10 low). |
| 88 | ☐ | [#7631](https://github.com/apiome/apiome/issues/7631) | RCM-EPIC | MVP Launch hardening — apiome-mcp code review findings | XL (~26) | Remaining tickets, high severity first. 26 open beyond the rows above (17 medium, 9 low). |
| 89 | ☐ | [#7665](https://github.com/apiome/apiome/issues/7665) | RCC-EPIC | MVP Launch hardening — apiome-cli code review findings | XL (~55) | Remaining tickets, high severity first. 55 open beyond the rows above (7 high, 42 medium, 6 low). |
| 90 | ☐ | [#7724](https://github.com/apiome/apiome/issues/7724) | RMK-EPIC | MVP Launch hardening — apiome-mock code review findings | XL (~38) | Remaining tickets, high severity first. 38 open beyond the rows above (5 high, 30 medium, 3 low). |
| 91 | ☐ | [#7769](https://github.com/apiome/apiome/issues/7769) | RDB-EPIC | MVP Launch hardening — apiome-db code and design review findings | XL (~28) | Remaining tickets, high severity first. 28 open beyond the rows above (2 high, 24 medium, 2 low). |
| 92 | ☐ | [#7804](https://github.com/apiome/apiome/issues/7804) | RCU-EPIC | MVP Launch hardening — apiome-ui code and design review findings | XL (~57) | Remaining tickets, high severity first. 57 open beyond the rows above (8 high, 44 medium, 5 low). |
| 93 | ☐ | [#7877](https://github.com/apiome/apiome/issues/7877) | RDC-EPIC | MVP Launch hardening — dead code that can be removed, all packages | L (~13) | Finish the remaining removals and owner decisions. 13 open beyond the rows above (6 medium, 7 low), mostly pure deletions. |
| 94 | ☐ | [#7845](https://github.com/apiome/apiome/issues/7845) | RCU-41 | One REST client for the BFF: the service token is hand-minted in ~66 route files, the base… | L | |
| 95 | ☐ | [#7870](https://github.com/apiome/apiome/issues/7870) | RCU-66 | One tenant-keyed client data layer instead of about 30 hand-written API wrappers and effect… | XL | About three weeks; split by feature area (pacts, contracts, agreements, …). |
| 96 | ☐ | [#7859](https://github.com/apiome/apiome/issues/7859) | RCU-55 | Versions page: "Append to changelog" saves with another revision's form state; late… | L | Fix the bugs, then split the Versions page. |
| 97 | ☐ | [#7819](https://github.com/apiome/apiome/issues/7819) | RCU-15 | The app sends no security headers: no content security policy, no frame protection, no HSTS | S | Security headers; start in report-only mode. |
| 98 | ☐ | [#7876](https://github.com/apiome/apiome/issues/7876) | RCU-72 | Detect a newer deployed UI version and force a refresh when the open session is out of date | M | |
| 99 | ☐ | [#7908](https://github.com/apiome/apiome/issues/7908) | JOB-1.10 | Extract the `apiome-jobs` project: engine library, worker and scheduler in their own package… | L | Only after step 3 has run in production for a release. |
| 100 | ☐ | [#7578](https://github.com/apiome/apiome/issues/7578) | RCH-55 | Spike: port the concurrency-bound planes of apiome-rest to Go (assessment and staged plan) | M | Only after step 3: assess Go for the API tier. |
