# RC10 — Order of Execution

_Drafted 2026-12-06. A checklist, top to bottom. Status lives in the projects: [Apiome: RC10](https://github.com/orgs/apiome/projects/132) and [Apiome: RC10 Hardening](https://github.com/orgs/apiome/projects/134). Scope and background are in [`RC10_PLAN.md`](RC10_PLAN.md)._

Rules: work in order; tick the box when the ticket is closed; if a ticket is deferred, strike the row and say where it went.

## 1. Fix now

Exploitable or data-losing today. Small and independent — do these before anything else.

| # | Done | Ticket | Key | What | Notes |
|---|---|---|---|---|---|
| 1 | ☐ | [#7822](https://github.com/apiome/apiome/issues/7822) | RCU-18 | Account takeover: the `oauth_link_intent` cookie is unsigned and never compared with the… | Fix first. Then check existing linked identities for ones added without a session. |
| 2 | ☐ | [#7823](https://github.com/apiome/apiome/issues/7823) | RCU-19 | Account takeover through link-first providers: Better Auth re-resolves the user by provider… | Check which unverified-e-mail providers are enabled in production. |
| 3 | ☐ | [#7833](https://github.com/apiome/apiome/issues/7833) | RCU-29 | Import accepts an `existingProjectId` from another tenant |  |
| 4 | ☐ | [#7832](https://github.com/apiome/apiome/issues/7832) | RCU-28 | "Undo import" permanently deletes a pre-existing project | Until fixed, hide the Undo button for imports into an existing project. |
| 5 | ☐ | [#7835](https://github.com/apiome/apiome/issues/7835) | RCU-31 | `/api/ollama/chat` and `/api/ollama/models` have no authentication, and the chat cache is… |  |
| 6 | ☐ | [#7805](https://github.com/apiome/apiome/issues/7805) | RCU-1 | Disabling a user does not end their sessions | Disabled users must lose their sessions. |
| 7 | ☐ | [#7806](https://github.com/apiome/apiome/issues/7806) | RCU-2 | The server-action membership guard ignores suspended members and disabled or soft-deleted… |  |
| 8 | ☐ | [#7807](https://github.com/apiome/apiome/issues/7807) | RCU-3 | The Tenants page writes members and administrators by direct SQL, bypassing the seat limit,… |  |
| 9 | ☐ | [#7524](https://github.com/apiome/apiome/issues/7524) | RCH-1 | Path link, content-type and copy-from-class routes act on other tenants' rows |  |
| 10 | ☐ | [#7526](https://github.com/apiome/apiome/issues/7526) | RCH-3 | MCP catalog and mock write routes have no RBAC check — a Viewer can set credentials,… | Viewers must be read-only; add the MCP and mock rows to the role matrix. |
| 11 | ☐ | [#7527](https://github.com/apiome/apiome/issues/7527) | RCH-4 | Restricted-scope API keys bypass the scope allowlist on Browse optional-auth routes and the… |  |
| 12 | ☐ | [#7528](https://github.com/apiome/apiome/issues/7528) | RCH-5 | Global rate limiter is bypassed by any made-up `X-API-Key`, lets one client throttle a… |  |
| 13 | ☐ | [#7529](https://github.com/apiome/apiome/issues/7529) | RCH-6 | MCP outbound client can be pointed at loopback and at hostnames that resolve to private… |  |
| 14 | ☐ | [#7580](https://github.com/apiome/apiome/issues/7580) | RCB-1 | Public changelogs can expose a private baseline version |  |
| 15 | ☐ | [#7581](https://github.com/apiome/apiome/issues/7581) | RCB-2 | A disabled workspace's public content stays visible in Browse |  |
| 16 | ☐ | [#7582](https://github.com/apiome/apiome/issues/7582) | RCB-3 | The Try It relay is an anonymous, unthrottled HTTP proxy to any public host |  |
| 17 | ☐ | [#7583](https://github.com/apiome/apiome/issues/7583) | RCB-4 | `POST /api/try-it/sample` can be hung or OOM-killed by one small anonymous request;… |  |
| 18 | ☐ | [#7632](https://github.com/apiome/apiome/issues/7632) | RCM-1 | Agent proxy: the response size cap is applied after httpx decompresses each chunk… |  |
| 19 | ☐ | [#7633](https://github.com/apiome/apiome/issues/7633) | RCM-2 | Agent proxy: a spec-supplied `pattern` is evaluated on the event loop for every call (ReDoS) |  |
| 20 | ☐ | [#7634](https://github.com/apiome/apiome/issues/7634) | RCM-3 | `spec.describe_operation` / `spec.describe_component`: `$ref` expansion is exponential and… |  |
| 21 | ☐ | [#7635](https://github.com/apiome/apiome/issues/7635) | RCM-4 | A `tools/call` without `Authorization` authenticates as the key that opened the session |  |
| 22 | ☐ | [#7637](https://github.com/apiome/apiome/issues/7637) | RCM-6 | Catalog MCP keys of a deleted or disabled workspace keep working, and its specs stay in listings |  |
| 23 | ☐ | [#7638](https://github.com/apiome/apiome/issues/7638) | RCM-7 | `spec.search`, `spec.search_semantic` and `spec.list_tags` ignore the key's scope; the scope… |  |
| 24 | ☐ | [#7666](https://github.com/apiome/apiome/issues/7666) | RCC-1 | `--spec FILE` with a relative `$ref` zips and uploads every JSON / YAML file under the… |  |
| 25 | ☐ | [#7667](https://github.com/apiome/apiome/issues/7667) | RCC-2 | The credentials file is written world-readable and non-atomically, and every rewrite drops… |  |
| 26 | ☐ | [#7668](https://github.com/apiome/apiome/issues/7668) | RCC-3 | A `.env` in the current directory can redirect the saved API key to another host |  |
| 27 | ☐ | [#7725](https://github.com/apiome/apiome/issues/7725) | RMK-1 | The callback delivery log is process-wide: any mock's `__mock__/callbacks/deliveries`… |  |
| 28 | ☐ | [#7726](https://github.com/apiome/apiome/issues/7726) | RMK-2 | A published spec can hang or OOM the single-worker event loop through example synthesis and… |  |
| 29 | ☐ | [#7727](https://github.com/apiome/apiome/issues/7727) | RMK-3 | A scenario rule's `matches` regex can freeze the whole event loop for every tenant |  |
| 30 | ☐ | [#7728](https://github.com/apiome/apiome/issues/7728) | RMK-4 | Anyone can exhaust a tenant's monthly mock quota and write junk rows to its usage and audit… |  |
| 31 | ☐ | [#7729](https://github.com/apiome/apiome/issues/7729) | RMK-5 | No request body size limit on the hosted data plane; the internal routes parse the body… |  |
| 32 | ☐ | [#7770](https://github.com/apiome/apiome/issues/7770) | RDB-1 | `migrate` drops the whole `apiome` schema when it cannot find its history table | Do before any further deploy that runs `migrate`. |
| 33 | ☐ | [#7771](https://github.com/apiome/apiome/issues/7771) | RDB-2 | The production backup wrapper points at a CLI path that does not exist, so no scheduled… | Confirm a backup file exists afterwards. |
| 34 | ☐ | [#7772](https://github.com/apiome/apiome/issues/7772) | RDB-3 | Encrypted full backups cannot be decrypted by any command, are never restore-tested, and the… | Finish with a real restore drill. |
| 35 | ☐ | [#7773](https://github.com/apiome/apiome/issues/7773) | RDB-4 | Backups stop working at about 512 MB / 1 GiB, a failed same-day dump deletes the existing… |  |
| 36 | ☐ | [#7774](https://github.com/apiome/apiome/issues/7774) | RDB-5 | `seed` can be pointed at a real database: it installs published credentials, or rewrites… |  |

## 2. Safety net and clean-up

Tests that actually run, then delete dead code so later steps have less to fix.

| # | Done | Ticket | Key | What | Notes |
|---|---|---|---|---|---|
| 37 | ☐ | [#7871](https://github.com/apiome/apiome/issues/7871) | RCU-67 | CI for apiome-ui: the sign-in journey gate is a no-op that reports success, ESLint never… | Do first: later fixes need these tests to exist. |
| 38 | ☐ | [#7795](https://github.com/apiome/apiome/issues/7795) | RDB-26 | Four of the five database-backed tests never run in CI, and the rest of the suite asserts on… |  |
| 39 | ☐ | [#7662](https://github.com/apiome/apiome/issues/7662) | RCM-31 | CI never executes the catalog SQL, tests a different Python than it ships, builds the image… |  |
| 40 | ☐ | [#7766](https://github.com/apiome/apiome/issues/7766) | RMK-42 | CI tests a different Python than it ships, never builds the image on PRs, pushes mutable… |  |
| 41 | ☐ | [#7812](https://github.com/apiome/apiome/issues/7812) | RCU-8 | Admin console sign-in: rate limit bypass with a spoofed X-Forwarded-For, one shared… | Needed before job audit (#7919) can name an operator. |
| 42 | ☐ | [#7887](https://github.com/apiome/apiome/issues/7887) | RDC-10 | apiome-rest: remove 51 definitions and one file that nothing references (about 855 lines) | Pure deletion; no test changes. |
| 43 | ☐ | [#7891](https://github.com/apiome/apiome/issues/7891) | RDC-14 | apiome-ui: remove 38 files that nothing imports (9,415 lines) | Pure deletion. `template-loader.ts` stays (the suite uses it). |
| 44 | ☐ | [#7878](https://github.com/apiome/apiome/issues/7878) | RDC-1 | apiome-cli: remove the `repos` helper cluster — 9 modules (2,353 lines) and their tests… | Do together with #7712. |
| 45 | ☐ | [#7879](https://github.com/apiome/apiome/issues/7879) | RDC-2 | apiome-cli: remove leftovers of the removed `data` and `types publish` commands and other… |  |
| 46 | ☐ | [#7889](https://github.com/apiome/apiome/issues/7889) | RDC-12 | apiome-rest: 18 test files at the package root (3,532 lines) are never collected; remove or… |  |
| 47 | ☐ | [#7896](https://github.com/apiome/apiome/issues/7896) | RDC-19 | apiome-ui: remove the legacy sign-up sweep that runs at every start, orphan test scripts,… | Remove the legacy sign-up sweep before dropping its tables. |
| 48 | ☐ | [#7880](https://github.com/apiome/apiome/issues/7880) | RDC-3 | apiome-db: drop eight tables no package reads or writes (`groups`, `group_classes`,… | Check production row counts first. |

## 3. Job handling

Move background work out of apiome-rest before building more features on it. From here on, no new sweeps or background tasks in the REST process.

| # | Done | Ticket | Key | What | Notes |
|---|---|---|---|---|---|
| 49 | ☐ | [#7899](https://github.com/apiome/apiome/issues/7899) | JOB-1.1 | Job contract and decision record: one way to queue, claim, retry and report background work | Design first; everything below builds on it. |
| 50 | ☐ | [#7900](https://github.com/apiome/apiome/issues/7900) | JOB-1.2 | Database: the shared job table, wake-up notification, indexes and plan-check entries |  |
| 51 | ☐ | [#7901](https://github.com/apiome/apiome/issues/7901) | JOB-1.3 | Run apiome-rest as three commands from one image: `api`, `worker`, `scheduler` | No code moves — same image, three commands. Measure API latency before and after. |
| 52 | ☐ | [#7902](https://github.com/apiome/apiome/issues/7902) | JOB-1.4 | Scheduler: move the 19 in-process sweeps out of the API process |  |
| 53 | ☐ | [#7903](https://github.com/apiome/apiome/issues/7903) | JOB-1.5 | Worker: the job runner (claim, heartbeat, time limit, retry, fairness, shutdown) |  |
| 54 | ☐ | [#7904](https://github.com/apiome/apiome/issues/7904) | JOB-1.6 | Move on-demand engine work out of the request: import, conversion, lint, export, SDK… | One engine family per PR, import first. |
| 55 | ☐ | [#7905](https://github.com/apiome/apiome/issues/7905) | JOB-1.7 | API contract for jobs: submit, wait briefly, then poll — one job resource for REST, CLI and UI |  |
| 56 | ☐ | [#7906](https://github.com/apiome/apiome/issues/7906) | JOB-1.8 | Stuck work and retention under the new contract: fold the existing queue bugs into the job… |  |
| 57 | ☐ | [#7907](https://github.com/apiome/apiome/issues/7907) | JOB-1.9 | See and operate the queue: metrics, an admin view, alerts and a runbook | Metrics and alerts only; the admin pages are below. |
| 58 | ☐ | [#7909](https://github.com/apiome/apiome/issues/7909) | JOB-1.11 | Tests for job handling against a real database: crash, retry, idempotency, fairness, deploy skew |  |
| 59 | ☐ | [#7910](https://github.com/apiome/apiome/issues/7910) | JOB-1.12 | Documentation and upgrade notes for job handling |  |
| 60 | ☐ | [#7912](https://github.com/apiome/apiome/issues/7912) | JOB-2.1 | Record what every job did: attempts, events and captured logs |  |
| 61 | ☐ | [#7913](https://github.com/apiome/apiome/issues/7913) | JOB-2.2 | Worker and scheduler registry: who is running, on what version, doing what |  |
| 62 | ☐ | [#7914](https://github.com/apiome/apiome/issues/7914) | JOB-2.3 | Admin API for jobs: list, detail, attempts, events, logs, schedules and workers |  |
| 63 | ☐ | [#7915](https://github.com/apiome/apiome/issues/7915) | JOB-2.4 | Admin console: Jobs overview page |  |
| 64 | ☐ | [#7916](https://github.com/apiome/apiome/issues/7916) | JOB-2.5 | Admin console: job list with filters and saved views |  |
| 65 | ☐ | [#7917](https://github.com/apiome/apiome/issues/7917) | JOB-2.6 | Admin console: job detail — timeline, attempts, result and log viewer | **Stop here and record a demo video:** queue a job, follow its log live, retry a failure. |
| 66 | ☐ | [#7918](https://github.com/apiome/apiome/issues/7918) | JOB-2.7 | Admin console: Schedules and Workers pages |  |
| 67 | ☐ | [#7919](https://github.com/apiome/apiome/issues/7919) | JOB-2.8 | Operator actions on jobs, with an audit trail: retry, cancel, pause, run now | Needs #7812 for a named operator. |
| 68 | ☐ | [#7920](https://github.com/apiome/apiome/issues/7920) | JOB-2.9 | Job audit export and retention settings |  |
| 69 | ☐ | [#7921](https://github.com/apiome/apiome/issues/7921) | JOB-2.10 | Docs, help entries, fixtures and tests for the admin Jobs pages |  |

## 4. RC10 features — Contract Agreements (MVP)

Tagged MVP, in project rank order. While in an area, also fix that area's open hardening tickets. Scheduled or queued work uses the job system from step 3.

| # | Done | Ticket | Key | What | Notes |
|---|---|---|---|---|---|
| 70 | ☐ | [#6991](https://github.com/apiome/apiome/issues/6991) | CAG-4.1 | Immutable Contract Event Log |  |
| 71 | ☐ | [#7018](https://github.com/apiome/apiome/issues/7018) | CAG-9.1 | Per-Event Hash Chaining & Integrity Verifier |  |
| 72 | ☐ | [#7026](https://github.com/apiome/apiome/issues/7026) | CAG-11.1 | Counterparty CRM |  |
| 73 | ☐ | [#7027](https://github.com/apiome/apiome/issues/7027) | CAG-11.2 | Tenant Contract Policy Administration |  |
| 74 | ☐ | [#7028](https://github.com/apiome/apiome/issues/7028) | CAG-11.3 | Contract Event Webhooks & Notification Center |  |
| 75 | ☐ | [#6996](https://github.com/apiome/apiome/issues/6996) | CAG-5.1 | Pact Data Model & Contract Binding |  |
| 76 | ☐ | [#6997](https://github.com/apiome/apiome/issues/6997) | CAG-5.3 | Provider Verification & SLA Clause Binding |  |
| 77 | ☐ | [#7031](https://github.com/apiome/apiome/issues/7031) | CAG-5.5a | Agreement and consent status as can-i-deploy inputs |  |
| 78 | ☐ | [#7174](https://github.com/apiome/apiome/issues/7174) | video | **Stop here and record the demo video** for Contract Agreements epic 5 | Use the script in the ticket. |
| 79 | ☐ | [#7012](https://github.com/apiome/apiome/issues/7012) | CAG-8.1 | Pricing Model Builder |  |
| 80 | ☐ | [#6995](https://github.com/apiome/apiome/issues/6995) | CAG-4.5 | Audit Export & Integration |  |

## 4a. Contract Agreements — not tagged MVP

In project rank order. **Confirm each epic is in scope for RC10 before starting it**; anything deferred moves to the next release.

| # | Done | Ticket | Key | What | Notes |
|---|---|---|---|---|---|
| 81 | ☐ | [#6998](https://github.com/apiome/apiome/issues/6998) | CAG-6.1 | Expanded Clause Catalog & Tiered Breach Consequences |  |
| 82 | ☐ | [#7000](https://github.com/apiome/apiome/issues/7000) | CAG-6.3 | Template Governance & Analytics |  |
| 83 | ☐ | [#7001](https://github.com/apiome/apiome/issues/7001) | CAG-6.4 | Negotiation Counter-Proposals & Thread Resolution |  |
| 84 | ☐ | [#7002](https://github.com/apiome/apiome/issues/7002) | CAG-6.5 | Signing Integrity & Activation Tracker |  |
| 85 | ☐ | [#7003](https://github.com/apiome/apiome/issues/7003) | CAG-6.6 | Internal (Team-to-Team) Contract Mode |  |
| 86 | ☐ | [#6999](https://github.com/apiome/apiome/issues/6999) | CAG-6.2 | Dashboard Analytics, Search & Activity Feed |  |
| 87 | ☐ | [#7175](https://github.com/apiome/apiome/issues/7175) | video | **Stop here and record the demo video** for Contract Agreements epic 6 | Use the script in the ticket. |
| 88 | ☐ | [#6986](https://github.com/apiome/apiome/issues/6986) | CAG-3.1 | Usage Metering Pipeline |  |
| 89 | ☐ | [#6988](https://github.com/apiome/apiome/issues/6988) | CAG-3.3 | Payment Gateway Integration |  |
| 90 | ☐ | [#6987](https://github.com/apiome/apiome/issues/6987) | CAG-3.2 | Invoice Generation Engine |  |
| 91 | ☐ | [#6989](https://github.com/apiome/apiome/issues/6989) | CAG-3.4 | Revenue Sharing Calculator |  |
| 92 | ☐ | [#6990](https://github.com/apiome/apiome/issues/6990) | CAG-3.5 | Billing Dashboard & History |  |
| 93 | ☐ | [#7172](https://github.com/apiome/apiome/issues/7172) | video | **Stop here and record the demo video** for Contract Agreements epic 3 | Use the script in the ticket. |
| 94 | ☐ | [#6992](https://github.com/apiome/apiome/issues/6992) | CAG-4.2 | Dispute Resolution Evidence |  |
| 95 | ☐ | [#6993](https://github.com/apiome/apiome/issues/6993) | CAG-4.3 | Compliance Reporting Engine |  |
| 96 | ☐ | [#6994](https://github.com/apiome/apiome/issues/6994) | CAG-4.4 | Blockchain Anchoring (Optional) | Marked optional / exploratory — candidate to defer. |
| 97 | ☐ | [#7173](https://github.com/apiome/apiome/issues/7173) | video | **Stop here and record the demo video** for Contract Agreements epic 4 | Use the script in the ticket. |
| 98 | ☐ | [#7004](https://github.com/apiome/apiome/issues/7004) | CAG-7.1 | PII Classification & Pseudonymisation |  |
| 99 | ☐ | [#7005](https://github.com/apiome/apiome/issues/7005) | CAG-7.2 | Aggregate Query Definition Builder |  |
| 100 | ☐ | [#7008](https://github.com/apiome/apiome/issues/7008) | CAG-7.5 | Sharing Clause Refinements: Sync Cadence, Version Pinning & Bulk Configure |  |
| 101 | ☐ | [#7011](https://github.com/apiome/apiome/issues/7011) | CAG-7.8 | Consent Operations Dashboard & Log Integrity |  |
| 102 | ☐ | [#7009](https://github.com/apiome/apiome/issues/7009) | CAG-7.6 | Usage Quotas, Overage Pricing & Cross-Contract Analytics |  |
| 103 | ☐ | [#7006](https://github.com/apiome/apiome/issues/7006) | CAG-7.3 | Runtime Gateway Enforcement of Sharing Specs |  |
| 104 | ☐ | [#7007](https://github.com/apiome/apiome/issues/7007) | CAG-7.4 | Data Lineage & Verifiable Recall |  |
| 105 | ☐ | [#7010](https://github.com/apiome/apiome/issues/7010) | CAG-7.7 | Usage-Based Renewal Recommendations & Work Queue |  |
| 106 | ☐ | [#7176](https://github.com/apiome/apiome/issues/7176) | video | **Stop here and record the demo video** for Contract Agreements epic 7 | Use the script in the ticket. |
| 107 | ☐ | [#7014](https://github.com/apiome/apiome/issues/7014) | CAG-8.3 | ERP & Accounting Reconciliation |  |
| 108 | ☐ | [#7015](https://github.com/apiome/apiome/issues/7015) | CAG-8.4 | Expanded Payment & Payout Rails |  |
| 109 | ☐ | [#7017](https://github.com/apiome/apiome/issues/7017) | CAG-8.6 | Billing KPIs & Revenue Analytics |  |
| 110 | ☐ | [#7013](https://github.com/apiome/apiome/issues/7013) | CAG-8.2 | Billing Run Orchestration & Observability |  |
| 111 | ☐ | [#7016](https://github.com/apiome/apiome/issues/7016) | CAG-8.5 | Invoice Line-Item Disputes, Evidence & Tax Metadata |  |
| 112 | ☐ | [#7177](https://github.com/apiome/apiome/issues/7177) | video | **Stop here and record the demo video** for Contract Agreements epic 8 | Use the script in the ticket. |
| 113 | ☐ | [#7019](https://github.com/apiome/apiome/issues/7019) | CAG-9.2 | Multi-Adapter Tamper-Evidence Anchoring |  |
| 114 | ☐ | [#7020](https://github.com/apiome/apiome/issues/7020) | CAG-9.3 | GRC Framework Control Mapping & Posture Score |  |
| 115 | ☐ | [#7021](https://github.com/apiome/apiome/issues/7021) | CAG-9.4 | DSAR Fulfilment Workflow |  |
| 116 | ☐ | [#7022](https://github.com/apiome/apiome/issues/7022) | CAG-9.5 | Auditor Evidence Vault & Signed Reports |  |
| 117 | ☐ | [#7023](https://github.com/apiome/apiome/issues/7023) | CAG-9.6 | Mediation & Settlement Workflow |  |
| 118 | ☐ | [#7024](https://github.com/apiome/apiome/issues/7024) | CAG-9.7 | Tenant Data Portability Export |  |
| 119 | ☐ | [#7178](https://github.com/apiome/apiome/issues/7178) | video | **Stop here and record the demo video** for Contract Agreements epic 9 | Use the script in the ticket. |
| 120 | ☐ | [#7025](https://github.com/apiome/apiome/issues/7025) | CAG-10.4 | Contract Health Rollup & Verification Analytics |  |
| 121 | ☐ | [#7179](https://github.com/apiome/apiome/issues/7179) | video | **Stop here and record the demo video** for Contract Agreements epic 10 | Use the script in the ticket. |
| 122 | ☐ | [#7029](https://github.com/apiome/apiome/issues/7029) | CAG-11.4 | E-Signature Provider Integrations |  |
| 123 | ☐ | [#7030](https://github.com/apiome/apiome/issues/7030) | CAG-11.5 | Smart-Contract Clause Execution & Metric Oracles (Exploratory) | Marked optional / exploratory — candidate to defer. |
| 124 | ☐ | [#7180](https://github.com/apiome/apiome/issues/7180) | video | **Stop here and record the demo video** for Contract Agreements epic 11 | Use the script in the ticket. |

## 4b. Demo videos for work already shipped

These epics are done; only the recording is open. Record once the related hardening fixes are in.

| # | Done | Ticket | Key | What | Notes |
|---|---|---|---|---|---|
| 125 | ☐ | [#7170](https://github.com/apiome/apiome/issues/7170) | CAG-EPIC-1 | Contract Builder and Templates demo video: 5-minute script |  |
| 126 | ☐ | [#7171](https://github.com/apiome/apiome/issues/7171) | CAG-EPIC-2 | Data sharing and consent demo video: 5-minute script |  |
| 127 | ☐ | [#7163](https://github.com/apiome/apiome/issues/7163) | PFX-EPIC-1 | Pact Broker core demo video: 5-minute script |  |
| 128 | ☐ | [#7164](https://github.com/apiome/apiome/issues/7164) | PFX-EPIC-2 | Bi-directional contract testing demo video: 5-minute script |  |
| 129 | ☐ | [#7165](https://github.com/apiome/apiome/issues/7165) | PFX-EPIC-3 | Hosted provider verifier demo video: 4-minute script |  |
| 130 | ☐ | [#7166](https://github.com/apiome/apiome/issues/7166) | PFX-EPIC-4 | Pact CLI and CI demo video: 4-minute script |  |
| 131 | ☐ | [#7167](https://github.com/apiome/apiome/issues/7167) | PFX-EPIC-5 | Contracts workspace UI demo video: 5-minute script |  |
| 132 | ☐ | [#7168](https://github.com/apiome/apiome/issues/7168) | PFX-EPIC-6 | Pact Broker migration and governance demo video: 4-minute script |  |
| 133 | ☐ | [#7169](https://github.com/apiome/apiome/issues/7169) | PFX-EPIC-7 | Contracts in specs, gates and registry demo video: 4-minute script |  |

## 5. Remaining hardening and the release gate

After features freeze. Work each epic's remaining tickets, then the structural items, then the gate.

| # | Done | Ticket | Key | What | Notes |
|---|---|---|---|---|---|
| 134 | ☐ | [#7523](https://github.com/apiome/apiome/issues/7523) | RCH-EPIC | RC10 hardening — apiome-rest code review findings | Work the open tickets high severity first. |
| 135 | ☐ | [#7579](https://github.com/apiome/apiome/issues/7579) | RCB-EPIC | RC10 hardening — apiome-browse code review findings | Remaining tickets, high severity first. |
| 136 | ☐ | [#7631](https://github.com/apiome/apiome/issues/7631) | RCM-EPIC | RC10 hardening — apiome-mcp code review findings | Remaining tickets, high severity first. |
| 137 | ☐ | [#7665](https://github.com/apiome/apiome/issues/7665) | RCC-EPIC | RC10 hardening — apiome-cli code review findings | Remaining tickets, high severity first. |
| 138 | ☐ | [#7724](https://github.com/apiome/apiome/issues/7724) | RMK-EPIC | RC10 hardening — apiome-mock code review findings | Remaining tickets, high severity first. |
| 139 | ☐ | [#7769](https://github.com/apiome/apiome/issues/7769) | RDB-EPIC | RC10 hardening — apiome-db code and design review findings | Remaining tickets, high severity first. |
| 140 | ☐ | [#7804](https://github.com/apiome/apiome/issues/7804) | RCU-EPIC | RC10 hardening — apiome-ui code and design review findings | Remaining tickets, high severity first. |
| 141 | ☐ | [#7877](https://github.com/apiome/apiome/issues/7877) | RDC-EPIC | RC10 hardening — dead code that can be removed, all packages | Finish the remaining removals and owner decisions. |
| 142 | ☐ | [#7845](https://github.com/apiome/apiome/issues/7845) | RCU-41 | One REST client for the BFF: the service token is hand-minted in ~66 route files, the base… |  |
| 143 | ☐ | [#7870](https://github.com/apiome/apiome/issues/7870) | RCU-66 | One tenant-keyed client data layer instead of about 30 hand-written API wrappers and effect… |  |
| 144 | ☐ | [#7859](https://github.com/apiome/apiome/issues/7859) | RCU-55 | Versions page: "Append to changelog" saves with another revision's form state; late… | Fix the bugs, then split the Versions page. |
| 145 | ☐ | [#7819](https://github.com/apiome/apiome/issues/7819) | RCU-15 | The app sends no security headers: no content security policy, no frame protection, no HSTS | Security headers; start in report-only mode. |
| 146 | ☐ | [#7876](https://github.com/apiome/apiome/issues/7876) | RCU-72 | Detect a newer deployed UI version and force a refresh when the open session is out of date |  |
| 147 | ☐ | [#7908](https://github.com/apiome/apiome/issues/7908) | JOB-1.10 | Extract the `apiome-jobs` project: engine library, worker and scheduler in their own package… | Only after step 3 has run in production for a release. |
| 148 | ☐ | [#7578](https://github.com/apiome/apiome/issues/7578) | RCH-55 | Spike: port the concurrency-bound planes of apiome-rest to Go (assessment and staged plan) | Only after step 3: assess Go for the API tier. |
