# Order of Execution: Apiome 1.0

The tickets of [roadmap 01: Release 1.0](roadmaps/ROADMAP_01_RELEASE_1_0.md), in the order they are built. `ouro list --repo apiome/apiome` reads this file, and `ouro run --next N` takes tickets from the top. Mark a ticket ✅ when it closes. What comes after 1.0 is in [NEXT_ROADMAPS.md](NEXT_ROADMAPS.md); the OOE this replaced, with the MVP launch's finished work, is in [finished/OOE_MVP_LAUNCH.md](finished/OOE_MVP_LAUNCH.md).

**#** is the place in the order, **Ticket** the GitHub issue (⬜ open, ✅ closed), **Size** its estimated size (XS under half a day, S about a day, M two to three days, L about a week: split an L before building it), and **Code · area** the roadmap's item (`R<epic>.<issue>`) and the package it changes. **Parallel** `Y`: it can be built beside the other `Y` tickets of its epic; `N`: it can't. The tickets it comes after are named in *What and why*.

**1.0 is frozen since 2026-12-23.** A ticket joins only when, without it, Apiome loses data, leaks data, or stops someone from importing. Everything else goes to a 1.x release in [NEXT_ROADMAPS.md](NEXT_ROADMAPS.md). The date may move (the target is the middle of January 2027); the list doesn't grow.

## Epic 11: Contract Agreements off

Done when Contract Agreements are off everywhere, behind one switch, with their code and data kept.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 1 | ✅ [#8041](https://github.com/apiome/apiome/issues/8041) | M | R11.1 · rest | N | Turn Contract Agreements off: one server switch; the agreement routes answer 404, the lifecycle sweep and agreement jobs stop; pact and can-i-deploy… (SCP-6). |
| 2 | ✅ [#8042](https://github.com/apiome/apiome/issues/8042) | S | R11.2 · ui | N | Hold Contract Agreements back in the UI: `agreements` in `UNRELEASED_FEATURE_IDS`, its pages and proxies 404, no roles, scopes or help entries (SCP-7). After #8041. |
| 3 | ✅ [#8043](https://github.com/apiome/apiome/issues/8043) | S | R11.3 · docs | N | Docs: Contract Agreements are not in this release; REST reference, README, release notes, `SCOPE_BOUNDARY.md`; the CAG issues deferred (SCP-8). After #8041, #8042. |

> **Checkpoint:** No page, route, job, scope or doc offers agreements; turning the switch on brings them back.

## Epic 12: Job handling, finished

Done when the job system that replaced the in-process sweeps is fair across tenants and tested against a real database.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 4 | ✅ [#7545](https://github.com/apiome/apiome/issues/7545) | S | R12.1 · rest | Y | Auto-export queue: one tenant at its export-slot cap starves every other tenant (RCH-22). |
| 5 | ✅ [#7792](https://github.com/apiome/apiome/issues/7792) | S | R12.2 · db | Y | The usage sweep (V290) missed the treatment its agent twin got in V429 (RDB-23). |
| 6 | ✅ [#7909](https://github.com/apiome/apiome/issues/7909) | M | R12.3 · rest | Y | Tests for job handling against a real database: crash, retry, idempotency, fairness, deploy skew (JOB-1.11). |

> **Checkpoint:** Job handling is tested against a real database, and no tenant can starve another.

## Epic 13: Security blockers

Done when pull-request code can no longer reach the release runners, credentials stay with their publisher, and the app sends security headers.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 7 | ✅ [#7676](https://github.com/apiome/apiome/issues/7676) | M | R13.1 · ci | Y | All 31 workflows use self-hosted runners in a public repository; 18 run pull-request code on them with approval only for first-time contributors (RCC-11). **Needs you:** the fork-PR approval setting and the runners themselves. |
| 8 | ✅ [#7584](https://github.com/apiome/apiome/issues/7584) | S | R13.2 · browse | Y | Try It credentials are stored per scheme name, so one publisher's token is sent to another publisher's server (RCB-5). |
| 9 | ✅ [#7819](https://github.com/apiome/apiome/issues/7819) | S | R13.3 · ui | Y | The app sends no security headers: a content security policy (report-only first), frame protection and HSTS (RCU-15). |

> **Checkpoint:** No finding of this epic is open. The other security findings are in Epic 19, and the gate triages the rest.

## Epic 14: Data integrity

Done when no screen, editor or database rule writes the wrong data or refuses a legitimate delete.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 10 | ✅ [#7775](https://github.com/apiome/apiome/issues/7775) | S | R14.1 · db | Y | `users create` and `users set-password` write a column that sign-in no longer reads (RDB-6). |
| 11 | ✅ [#7781](https://github.com/apiome/apiome/issues/7781) | M | R14.2 · db | Y | Write-once triggers reject the database's own foreign-key actions: deleting a user, project or tenant fails, and verification retention can never run (RDB-12). |
| 12 | ✅ [#7536](https://github.com/apiome/apiome/issues/7536) | M | R14.3 · rest | Y | `publish_version` commits the publish before class schemas, notifications and the audit row are written (RCH-13). |
| 13 | ✅ [#7859](https://github.com/apiome/apiome/issues/7859) | L | R14.4 · ui | Y | Versions page: "Append to changelog" saves with another revision's form state; late responses show one project's revisions under another (RCU-55). Split before building: fix the bugs, then split the Versions page. |
| 14 | ✅ [#7864](https://github.com/apiome/apiome/issues/7864) | M | R14.5 · ui | Y | Switching workspace leaves screens on the previous tenant's rows and permissions; a refused switch is shown as successful (RCU-60). |
| 15 | ✅ [#7874](https://github.com/apiome/apiome/issues/7874) | M | R14.6 · ui | Y | Editors that overwrite stored data: the primitive editor rewrites the schema from a lossy form; mock editors save an empty document after a failed… (RCU-70). |
| 16 | ✅ [#7738](https://github.com/apiome/apiome/issues/7738) | S | R14.7 · mock | Y | One unstorable consumer-capture call fails the whole flush for every tenant (RMK-14). |

> **Checkpoint:** No known data-loss or wrong-write bug is open.

## Epic 15: Import fidelity

Done when importing a real specification keeps everything it should, on the stable formats.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 17 | ✅ [#7872](https://github.com/apiome/apiome/issues/7872) | M | R15.1 · ui | Y | OpenAPI import drops `$ref` parameters, responses and request bodies, and collapses all referenced parameters into one (RCU-68). |
| 18 | ✅ [#7836](https://github.com/apiome/apiome/issues/7836) | S | R15.2 · ui | N | Schemas whose class name differs from the schema key lose their path links on import (RCU-32). After #7872. |
| 19 | ✅ [#7860](https://github.com/apiome/apiome/issues/7860) | M | R15.3 · ui | Y | Two reference walks are factorial in the size of a reference cycle: large real specs hang the tab at Analyze and at Preview (RCU-56). |
| 20 | ✅ [#7858](https://github.com/apiome/apiome/issues/7858) | M | R15.4 · ui | Y | The import wizard can analyse and import a different document than the one on screen, start from a stale plan, and double-submit (RCU-54). |
| 21 | ✅ [#7873](https://github.com/apiome/apiome/issues/7873) | L | R15.5 · ui | Y | Format converters lose or invent content on ordinary input: Swagger 2, Protobuf, GraphQL, Avro, Thrift, RAML, JSON Schema (RCU-69). Split by converter before building; the stable formats first. |

> **Checkpoint:** A real OpenAPI document and each stable format import without loss or hangs.

## Epic 16: CLI correctness

Done when the CLI's tenant, export, operations, backup and import commands do what they say, or fail loudly.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 22 | ✅ [#7680](https://github.com/apiome/apiome/issues/7680) | S | R16.1 · cli | Y | A tenant given as a UUID breaks every tenant-scoped command (`limit=200` against a server maximum of 100) (RCC-15). |
| 23 | ✅ [#7681](https://github.com/apiome/apiome/issues/7681) | S | R16.2 · cli | Y | Export job download never checks the HTTP status: an error body is written as the artifact, exit 0 (RCC-16). |
| 24 | ✅ [#7682](https://github.com/apiome/apiome/issues/7682) | S | R16.3 · cli | Y | `apiome operations show` calls REST routes that do not exist, and ignores which operation was asked for (RCC-17). |
| 25 | ✅ [#7683](https://github.com/apiome/apiome/issues/7683) | M | R16.4 · cli | Y | `projects export` silently truncates the "whole project" backup, and many list reads ignore server paging (RCC-18). |
| 26 | ✅ [#7684](https://github.com/apiome/apiome/issues/7684) | S | R16.5 · cli | Y | `import auto -` (stdin) can never import an OpenAPI document; URL sources are fetched twice (RCC-19). |
| 27 | ✅ [#7685](https://github.com/apiome/apiome/issues/7685) | M | R16.6 · cli | Y | The CLI's OpenAPI normalisers rewrite every mapping in the document — examples, defaults and extensions included — and no other import path applies… (RCC-20). |

> **Checkpoint:** The CLI never reports success on a failure and never truncates silently.

## Epic 17: Errors, performance and availability

Done when no single request can freeze a service, hang a tab or take a mock offline.

The outside alarm (R22.6) and the proxy rules it waits for (R21.11) were moved up on 2026-12-23: a failure is only as short as the time it takes to notice. So were the first ten minutes (R25.3, R25.1, R25.2) and what they wait for (#7809 and R24.1), so that someone new can try Apiome in early January, before the last tickets. Four tickets of Epic 19 (R19.1, R19.25, R19.24, R19.2) and three of Epic 22 (R22.1, R22.2, R22.4) are built here, ahead of the tickets that are left, so those are tested before they merge.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 28 | ✅ [#7540](https://github.com/apiome/apiome/issues/7540) | S | R17.1 · rest | Y | Saved MCP catalog searches: every create, and every update of `filters`, returns 500 (RCH-17). |
| 29 | ✅ [#7535](https://github.com/apiome/apiome/issues/7535) | S | R17.2 · rest | Y | Format-detection regexes are quadratic on blank-line runs — one detect call can freeze the whole process (RCH-12). |
| 30 | ✅ [#7563](https://github.com/apiome/apiome/issues/7563) | M | R17.3 · rest | Y | Lint report GET runs document rebuild, linting and DB writes on the event loop (RCH-40). |
| 31 | ✅ [#7564](https://github.com/apiome/apiome/issues/7564) | M | R17.4 · rest | Y | xRegistry, `agents.json` and `llms.txt` read every published version of the tenant — with change-report aggregates — on every request, on the event… (RCH-41). |
| 32 | ✅ [#7565](https://github.com/apiome/apiome/issues/7565) | M | R17.5 · rest | Y | Mock data plane blocks the event loop, re-hashes the whole spec and opens a new HTTP client on every request (RCH-42). |
| 33 | ✅ [#7746](https://github.com/apiome/apiome/issues/7746) | S | R17.6 · mock | Y | Every validation call deep-copies the whole OpenAPI document and rebuilds its validator (RMK-22). |
| 34 | ✅ [#8082](https://github.com/apiome/apiome/issues/8082) | M | R19.1 · ci · rest | N | The full REST test suite is red (37 failures when it last ran) and does not run on pull requests (REL-2). Built first: until it is done, REST changes merge untested. |
| 35 | ✅ [#8131](https://github.com/apiome/apiome/issues/8131) | S | R19.26 · ci | N | Builds for merged branches and older commits hold up the ones that matter: outdated builds cancel themselves (REL-27). |
| 36 | ✅ [#8094](https://github.com/apiome/apiome/issues/8094) | M | R19.25 · ui · ci | Y | The UI checks fail on `main` (9 unit tests, 2 browser specs, the Catalog journey), so every UI pull request is red (REL-7). After #8082. |
| 37 | ✅ [#8088](https://github.com/apiome/apiome/issues/8088) | M | R19.24 · scripts | N | One command starts a seeded test stack (app, database, account, API key), so a change can be tried unattended (REL-6). After #8082. |
| 38 | ✅ [#8100](https://github.com/apiome/apiome/issues/8100) | S | R21.11 · deploy | Y | The public proxy forwards internal endpoints, sets no limits, and sends HSTS for customers' subdomains (REL-11). **Needs you:** the same rules on the proxy in front of the UI and Browse. |
| 39 | ✅ [#8108](https://github.com/apiome/apiome/issues/8108) | S | R22.6 · deploy · docs | Y | Nothing tells you when production is down or failing: outside checks and a few alerts, in the runbook (REL-18). **Closed as not planned on 2026-12-24, not built:** the owner is choosing how production is monitored. |
| 40 | ✅ [#7809](https://github.com/apiome/apiome/issues/7809) | M | R23.17 · ui | Y | Removing a licence keeps its paid limits, and users with no plan row have none (RCU-5). |
| 41 | ✅ [#8116](https://github.com/apiome/apiome/issues/8116) | M | R25.3 · ui · rest · db | N | A new person on the Free plan can't import: the sample project uses up their only project. Free holds five, the sample and library items don't count as projects, and versions are unlimited (REL-23). After #7809, in the same file. |
| 42 | ✅ [#7923](https://github.com/apiome/apiome/issues/7923) | M | R24.1 · rest · db · ui | N | The quality chart's history lives in each person's browser, so two people see different trends for the same API: keep it on the server, with a snapshot every time an API is scored (QOT-1.1). |
| 43 | ✅ [#8113](https://github.com/apiome/apiome/issues/8113) | S | R25.1 · ui · docs | N | Getting started counts the sample project, so a new workspace opens on "You're all set": start from importing an API, seeing its score and fixing the top finding (REL-21). After #7923 and #8116. |
| 44 | ✅ [#8114](https://github.com/apiome/apiome/issues/8114) | S | R25.2 · ui · docs | Y | The import's last screen leads away from the findings, and most of its buttons do nothing (REL-22). |
| 45 | ✅ [#8085](https://github.com/apiome/apiome/issues/8085) | S | R19.2 · ci · browse | Y | Browse has no pull-request checks: lint, types, tests and build run only after a merge (REL-5). Before the Browse tickets below, so they are checked. |
| 46 | ✅ [#8103](https://github.com/apiome/apiome/issues/8103) | M | R22.1 · scripts · ci | Y | The two end-to-end tests last passed on July 31, and the golden path now fails at MCP: fix both, and run them nightly (REL-13). After #8094. |
| 47 | ✅ [#8104](https://github.com/apiome/apiome/issues/8104) | S | R22.2 · ci · mcp | Y | The MCP checks fail on and off on `main`: the converter sandbox cannot start on some runners (REL-14). **Needs you:** the runner setting. |
| 48 | ✅ [#8106](https://github.com/apiome/apiome/issues/8106) | S | R22.4 · ci | Y | The contract action's own check fails: its test stack starts no worker, so the import stays queued (REL-16). |
| 49 | ✅ [#7747](https://github.com/apiome/apiome/issues/7747) | M | R17.7 · mock | Y | Sandbox and preview verify and compile the whole bundle on every request (RMK-23). |
| 50 | ✅ [#7755](https://github.com/apiome/apiome/issues/7755) | M | R17.8 · mock | Y | The gRPC mock is unreachable on a cold cache and goes dark again every spec-cache TTL (RMK-31). |
| 51 | ✅ [#7756](https://github.com/apiome/apiome/issues/7756) | M | R17.9 · mock | Y | GraphQL mock: small anonymous queries block the event loop — aliased introspection bypasses the complexity cap, fragment fan-out is exponential, deep… (RMK-32). |
| 52 | ✅ [#7854](https://github.com/apiome/apiome/issues/7854) | M | R17.10 · ui | Y | MCP Insight fires 12 + N requests on open (N = snapshots, up to 200), all eagerly (RCU-50). |
| 53 | ✅ [#7610](https://github.com/apiome/apiome/issues/7610) | S | R17.11 · browse | Y | SpecViewer serialises the whole spec on every render, and statically imports `yaml` (RCB-31). |
| 54 | ✅ [#7593](https://github.com/apiome/apiome/issues/7593) | M | R17.12 · browse | Y | Hydration mismatches: locale-dependent dates and numbers, `Date.now()` relative times, `localStorage` read in a state initialiser (RCB-14). |
| 55 | ✅ [#7592](https://github.com/apiome/apiome/issues/7592) | S | R17.13 · browse | Y | Search palette, Try It relay, sample generation, the navbar logo and badge links ignore `NEXT_PUBLIC_BASE_PATH` (RCB-13). |
| 56 | ✅ [#7620](https://github.com/apiome/apiome/issues/7620) | S | R17.14 · browse | Y | The Browse image is built without a lockfile; the committed `package-lock.json` is stale; the base image floats (RCB-41). |

> **Checkpoint:** No known request can block an event loop, hang a page or make a mock unreachable.

## Epic 19: Tested, patched and closed

Done when every change is tested before it merges, no shipped dependency has a known critical or high vulnerability, and the worst open security, data and upgrade findings are fixed. Added 2026-12-21 after a review of the code against this order. R19.1, R19.25, R19.24 and R19.2 are in Epic 17 above, because they are built first.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 57 | ✅ [#8083](https://github.com/apiome/apiome/issues/8083) | L | R19.3 · all | N | Upgrade dependencies with known vulnerabilities (Next.js first), and ship the versions that were tested (REL-3). After #8082. Split by package before building. |
| 58 | ✅ [#8084](https://github.com/apiome/apiome/issues/8084) | S | R19.4 · ci | N | Audit dependencies in CI, and extend Dependabot beyond GitHub Actions (REL-4). After #8083. **Needs you:** turning on Dependabot alerts. |
| 59 | ✅ [#8096](https://github.com/apiome/apiome/issues/8096) | M | R20.1 · db · browse | N | Browse connects to the database as its owner: give it a read-only role (REL-8). After #8088. The first slice of #7788. **Needs you:** the role's password in production. |
| 60 | ✅ [#7785](https://github.com/apiome/apiome/issues/7785) | M | R20.2 · db · mcp · browse | N | "Public" has three definitions: disabled projects, versions and workspaces must be hidden on Browse and MCP (RDB-16). Decided 2026-12-05: `enabled` hides content. After #8088. |
| 61 | ✅ [#7587](https://github.com/apiome/apiome/issues/7587) | S | R20.3 · browse | Y | Search trusts the summary table, so it can show a version that was made private (RCB-8). |
| 62 | ✅ [#7825](https://github.com/apiome/apiome/issues/7825) | M | R19.7 · ui · rest | Y | Workspace "require two-factor" is enforced only by a page layout guard, which also fails open (RCU-21). |
| 63 | ✅ [#7639](https://github.com/apiome/apiome/issues/7639) | M | R19.8 · mcp · rest | Y | MCP `version.export` bypasses the role check, the audit and the published-only rule (RCM-8). |
| 64 | ✅ [#7525](https://github.com/apiome/apiome/issues/7525) | M | R19.9 · rest | Y | Class-property routes accept `property_id`, `primitive_id` and `parent_id` from any tenant (RCH-2). |
| 65 | ✅ [#7841](https://github.com/apiome/apiome/issues/7841) | L | R19.10 · ui | Y | Proxy routes build REST URLs from unencoded request values, letting a caller reach any REST path (RCU-37). Split by route family before building. |
| 66 | ✅ [#7842](https://github.com/apiome/apiome/issues/7842) | S | R19.11 · ui | Y | Server-side request forgery in `POST /api/repositories/test-public-url` (RCU-38). |
| 67 | ✅ [#7530](https://github.com/apiome/apiome/issues/7530) | S | R19.12 · rest | Y | Push-webhook deliveries skip the SSRF guard and return response previews (RCH-7). |
| 68 | ✅ [#7533](https://github.com/apiome/apiome/issues/7533) | S | R19.13 · rest | Y | WSDL fetch sends the user's credential headers to every host the WSDL references (RCH-10). |
| 69 | ✅ [#7672](https://github.com/apiome/apiome/issues/7672) | S | R19.14 · cli | Y | HAR intake uploads credentials: `Authorization` and `Cookie` values, unredacted (RCC-7). |
| 70 | ✅ [#7674](https://github.com/apiome/apiome/issues/7674) | S | R19.15 · cli | Y | `mcp policy set --file` fails open: missing fields allow anonymous MCP and empty the tool ceiling (RCC-9). |
| 71 | ✅ [#7759](https://github.com/apiome/apiome/issues/7759) | S | R19.16 · mock | Y | Remove on-demand Kafka publish from the mock: caller-supplied payloads must never reach a broker (RMK-35). |
| 72 | ✅ [#7824](https://github.com/apiome/apiome/issues/7824) | S | R19.17 · ui | Y | Open redirect: the callback-path check accepts `/<TAB>/evil.com` (RCU-20). |
| 73 | ✅ [#7589](https://github.com/apiome/apiome/issues/7589) | M | R19.18 · browse | Y | No security headers or CSP in Browse; Monaco is loaded from a third-party CDN at runtime (RCB-10). |
| 74 | ✅ [#7777](https://github.com/apiome/apiome/issues/7777) | M | R19.19 · db | N | Migrator: no lock against concurrent runs, no `lock_timeout`, no way to run outside a transaction (RDB-8). |
| 75 | ✅ [#7799](https://github.com/apiome/apiome/issues/7799) | S | R19.20 · db · docs | Y | Upgrade notes for V400–V490: a maintenance window for self-hosted installs; check table and index bloat on production's `versions` (RDB-30). Rescoped: production has run V400–V490, so the scripts stay as released. The migrator's safeguards are #7777. **Needs you:** running the bloat check on production. |
| 76 | ✅ [#7780](https://github.com/apiome/apiome/issues/7780) | M | R19.21 · db | Y | "Tenant backup" and "PITR" cover three tables and are not a consistent snapshot (RDB-11). |
| 77 | ✅ [#7541](https://github.com/apiome/apiome/issues/7541) | S | R19.22 · rest | Y | Branch merge advances the target tip without compare-and-set (lost update) (RCH-18). |
| 78 | ✅ [#7838](https://github.com/apiome/apiome/issues/7838) | M | R19.23 · ui | Y | Project delete and edit by direct SQL: permanent delete fails, and saving the edit dialog wipes metadata (RCU-34). |
| 79 | ✅ [#8133](https://github.com/apiome/apiome/issues/8133) | S | R19.27 · rest · mcp · mock · docs | Y | Apiome is Apache 2.0, but three packages say MIT and the REST API says Proprietary: say Apache 2.0 everywhere, and that support isn't included (REL-28). |

> **Checkpoint:** The full test suites pass on every pull request; no `sev:high` finding is open; every finding of this epic is closed; an upgrade of a populated database is rehearsed.

## Epic 21: Security and network

Done when an anonymous caller cannot exhaust, script or see into what belongs to someone else. Added 2026-12-21 after a review of the open security findings and the production network setup. [#8101](https://github.com/apiome/apiome/issues/8101) (one network, default privileges and no limits in the Compose stack) moved to 1.1 on 2026-12-25, not built (in 1.3 since 2026-12-30).

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 80 | ✅ [#7736](https://github.com/apiome/apiome/issues/7736) | M | R21.1 · mock | N | Behind the proxy every caller of a mock shares one rate limit, and the limit runs after the key check (RMK-12). |
| 81 | ✅ [#7758](https://github.com/apiome/apiome/issues/7758) | M | R21.2 · mock | N | Event streams have no cap or lifetime: one idle connection can use up a monthly quota (RMK-34). |
| 82 | ✅ [#7731](https://github.com/apiome/apiome/issues/7731) | M | R21.3 · mock | N | One caller can fill the session cap of every workspace (RMK-7). Mock data stays temporary and bounded, as decided on #7759. |
| 83 | ✅ [#7735](https://github.com/apiome/apiome/issues/7735) | S | R21.4 · mock | Y | A published spec can run script on the mock's address: no `nosniff`, CSP or sandbox headers (RMK-11). |
| 84 | ✅ [#7636](https://github.com/apiome/apiome/issues/7636) | S | R21.5 · mcp | Y | Anyone can open MCP sessions without a key, a cap or an idle timeout (RCM-5). |
| 85 | ✅ [#7827](https://github.com/apiome/apiome/issues/7827) | M | R21.6 · ui | Y | State-changing routes do not check where a request came from (RCU-23). |
| 86 | ✅ [#7865](https://github.com/apiome/apiome/issues/7865) | S | R21.7 · ui | Y | Opening a private version puts the API key in the URL, and keeps it in the browser by default (RCU-61). |
| 87 | ✅ [#7839](https://github.com/apiome/apiome/issues/7839) | M | R21.8 · ui | Y | Home shows data of suspended memberships and disabled workspaces (RCU-35). |
| 88 | ✅ [#7562](https://github.com/apiome/apiome/issues/7562) | S | R21.9 · rest | Y | A webhook test run gives any member with `pacts:create` the stored secrets (RCH-39). Decided 2026-12-05: saved webhooks only. |
| 89 | ✅ [#7532](https://github.com/apiome/apiome/issues/7532) | S | R21.10 · rest | N | Webhook delivery logs show secrets sent in headers with ordinary names (RCH-9). After #7562, in the same code. |
| 143 | ✅ [#8244](https://github.com/apiome/apiome/issues/8244) | S | R21.13 · ui · rest | Y | Search engines may crawl the UI and the REST API: `robots.txt` and `noindex` on both; Browse stays open. Added 2026-12-25, an exception to the freeze decided by the owner. |

> **Checkpoint:** No caller can use up another workspace's mock, quota or MCP server; no key or secret reaches a URL or a log; from outside, only the public endpoints answer.

## Epic 23: Findings that can't wait

Done when no open finding leaks a secret, crosses workspaces, loses data or breaks a documented flow. Added 2026-12-22, when the hardening findings outside this order were sorted: [TRIAGE_1_0.md](TRIAGE_1_0.md) has the decision for each one.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 90 | ✅ [#7642](https://github.com/apiome/apiome/issues/7642) | S | R23.1 · mcp | Y | Agents can reach the internal mock server, and other workspaces' mocks, by naming its address in a spec (RCM-11). |
| 91 | ✅ [#7640](https://github.com/apiome/apiome/issues/7640) | S | R23.2 · mcp | Y | Database and provider error text reaches the caller, on `tools/call` even before sign-in (RCM-9). |
| 92 | ✅ [#7669](https://github.com/apiome/apiome/issues/7669) | S | R23.3 · cli | Y | A server-supplied file name can write outside the chosen folder on export (RCC-4). |
| 93 | ✅ [#7670](https://github.com/apiome/apiome/issues/7670) | S | R23.4 · cli | Y | `pact migrate` sends the source broker's password to Apiome, and into a file and a report (RCC-5). |
| 94 | ✅ [#7671](https://github.com/apiome/apiome/issues/7671) | S | R23.5 · cli | Y | `pact setup --write-secrets` copies the caller's own key into every linked repository without asking (RCC-6). |
| 95 | ✅ [#7673](https://github.com/apiome/apiome/issues/7673) | S | R23.6 · cli | Y | URLs that carry secrets are printed and sent to Apiome (RCC-8). |
| 96 | ✅ [#7675](https://github.com/apiome/apiome/issues/7675) | S | R23.7 · cli | Y | `install.sh` installs whatever is on `main`, not the latest release (RCC-10). Before the gate: 1.0 is installed with it. |
| 97 | ✅ [#7732](https://github.com/apiome/apiome/issues/7732) | M | R23.8 · mock | Y | Outbound calls: DNS can change after the check, and a slow DNS server stalls the mock (RMK-8). |
| 98 | ✅ [#7734](https://github.com/apiome/apiome/issues/7734) | M | R23.9 · mock | N | Anyone can trigger callbacks with their own payload, and `..` escapes the allowed paths (RMK-10). After #7732, in the same code. |
| 99 | ✅ [#7730](https://github.com/apiome/apiome/issues/7730) | M | R23.10 · mock | Y | Consumer capture needs an API key; without one, only from an allow-list that starts empty (RMK-6). Decided 2026-12-05. |
| 100 | ✅ [#7531](https://github.com/apiome/apiome/issues/7531) | S | R23.11 · rest | Y | A cache purge accepts another workspace's release (RCH-8). |
| 101 | ✅ [#7552](https://github.com/apiome/apiome/issues/7552) | S | R23.12 · rest | Y | Deleting an MCP endpoint during a discovery brings back purged data, a credential row included (RCH-29). |
| 102 | ✅ [#7560](https://github.com/apiome/apiome/issues/7560) | S | R23.13 · rest | Y | The size limit on fetched documents is checked only after the whole answer is in memory (RCH-37). |
| 103 | ✅ [#7828](https://github.com/apiome/apiome/issues/7828) | M | R23.14 · ui | Y | Anyone can sign up with someone else's address and block their Google or GitHub sign-in (RCU-24). |
| 104 | ✅ [#7808](https://github.com/apiome/apiome/issues/7808) | M | R23.15 · ui | Y | Deleting a user can leave a workspace with no administrator (RCU-4). With the owner decisions on #7782 and #7776: accounts are disabled, not deleted. |
| 105 | ✅ [#7811](https://github.com/apiome/apiome/issues/7811) | S | R23.16 · ui | Y | Deleting a workspace leaves its keys, versions and memberships in place, against what the dialog says (RCU-7). After #7785, which decides what a disabled workspace hides. |
| 106 | ✅ [#7542](https://github.com/apiome/apiome/issues/7542) | M | R23.18 · rest | Y | Merge and rollback drop paths, operations and shared parts from the new revision (RCH-19). Decided 2026-12-05: they must carry everything. After #7541, in the same code. |
| 107 | ✅ [#7549](https://github.com/apiome/apiome/issues/7549) | S | R23.19 · rest | Y | The OpenAPI import worker has no time limit and can hang for good (RCH-26). |
| 108 | ✅ [#7687](https://github.com/apiome/apiome/issues/7687) | M | R23.20 · cli | Y | Import: query strings in path keys are dropped, and distinct operations collapse into one (RCC-22). |
| 109 | ✅ [#7686](https://github.com/apiome/apiome/issues/7686) | M | R23.21 · cli | Y | Import: valid `required`, `pattern` and `enum` content is removed or changed (RCC-21). |
| 110 | ✅ [#7688](https://github.com/apiome/apiome/issues/7688) | S | R23.22 · cli | Y | Import: text and tabs inside YAML strings are changed, and JSON with a byte-order mark is refused (RCC-23). |
| 111 | ✅ [#7645](https://github.com/apiome/apiome/issues/7645) | M | R23.23 · mcp | Y | Audit rows are lost in a database outage, and shutdown hangs (RCM-14). |
| 112 | ✅ [#7646](https://github.com/apiome/apiome/issues/7646) | S | R23.24 · mcp | Y | One failed read gives a paying workspace the Free limits, for up to a day (RCM-15). |
| 113 | ✅ [#7820](https://github.com/apiome/apiome/issues/7820) | M | R23.25 · ui | Y | No error, loading or not-found page: one failing screen takes down the whole application (RCU-16). |
| 114 | ✅ [#7866](https://github.com/apiome/apiome/issues/7866) | M | R23.26 · ui | Y | Unsaved edits are thrown away without asking (RCU-62). |
| 115 | ✅ [#7609](https://github.com/apiome/apiome/issues/7609) | M | R23.27 · browse | Y | Browse pages are never cached, and have no not-found page, so a traffic spike goes straight to the database (RCB-30). |
| 116 | ✅ [#7797](https://github.com/apiome/apiome/issues/7797) | S | R23.28 · db · docs | Y | The database README's instructions would destroy the database (RDB-28). |
| 145 | ✅ [#8259](https://github.com/apiome/apiome/issues/8259) | S | R23.30 · db | Y | Two migrators at once deadlock when a script builds an index concurrently, which also keeps the database checks red on `main`. Added 2026-12-25. |
| 144 | ✅ [#8251](https://github.com/apiome/apiome/issues/8251) | M | R23.29 · ui | Y | The UI on `main` does not build since Better Auth moved to 1.7, and with only the build fixed no page that reads a session would answer. Added 2026-12-25: nothing can be deployed without it. |

> **Checkpoint:** Every finding of this epic is closed, with a test that failed before the fix.

## Epic 20: Browse, ready for the public

Done when an anonymous visitor cannot see what is private, reach what is internal or stall the site, and Browse can be deployed from the runbook. Added 2026-12-21: Browse is released with Apiome 1.0 in January. R20.1 to R20.3 are in Epic 19 above, right after the dependencies. #8085 (its pull-request checks) and #7589 (its security headers) are in the epics above too.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 117 | ✅ [#7585](https://github.com/apiome/apiome/issues/7585) | S | R20.4 · browse · ui | Y | Try It relay: a redirect can reach any path of the mock origin, which defaults to loopback (RCB-6). |
| 118 | ✅ [#7586](https://github.com/apiome/apiome/issues/7586) | M | R20.5 · browse · ui | N | Try It relay: deadline, body caps, credential headers across redirects, IPv6 ranges, error text (RCB-7). After #7585, in the same file. |
| 119 | ✅ [#7588](https://github.com/apiome/apiome/issues/7588) | M | R20.6 · browse | Y | No canonical public address: feeds, manifests and the sign-in check trust the request's `Host` (RCB-9). |
| 120 | ✅ [#7590](https://github.com/apiome/apiome/issues/7590) | S | R20.7 · browse | Y | Copyable snippets carry unescaped publisher data into a shell or a page (RCB-11). |
| 121 | ✅ [#7591](https://github.com/apiome/apiome/issues/7591) | S | R20.8 · browse | Y | `'use server'` on query modules would make them callable from the browser (RCB-12). |
| 122 | ✅ [#7603](https://github.com/apiome/apiome/issues/7603) | S | R20.9 · browse | Y | Calls to apiome-rest have no timeout: a stalled REST hangs pages and sign-in (RCB-24). |
| 123 | ✅ [#7601](https://github.com/apiome/apiome/issues/7601) | S | R20.10 · browse | Y | A search failure or a database outage reads as "no results" (RCB-22). |
| 124 | ✅ [#7615](https://github.com/apiome/apiome/issues/7615) | M | R20.11 · browse | N | Search can hold every database connection for 30 s (RCB-36). After #7601, in the same file. |
| 125 | ✅ [#8097](https://github.com/apiome/apiome/issues/8097) | M | R20.12 · browse | Y | Search and "Generate sample" have no per-visitor limit, and the Try It limit can be side-stepped (REL-9). |
| 126 | ✅ [#7608](https://github.com/apiome/apiome/issues/7608) | S | R20.13 · browse | Y | `localhost` fallbacks reach visitors; production must refuse to start without its addresses (RCB-29). |
| 127 | ✅ [#7623](https://github.com/apiome/apiome/issues/7623) | S | R20.14 · browse | Y | No health check, and a full development install in the image (RCB-44). The start command was fixed by #7620; the rest remains. |
| 128 | ✅ [#8098](https://github.com/apiome/apiome/issues/8098) | S | R20.15 · browse · docs | N | Nothing says how Browse runs in production (REL-10). After #7588, #7608, #7623 and #8096. |
| 129 | ✅ [#7602](https://github.com/apiome/apiome/issues/7602) | S | R20.16 · browse | Y | "Generate sample" fails for any spec over 256 KB (RCB-23). With #8097: the size cap and the limit are set together. |
| 130 | ✅ [#7596](https://github.com/apiome/apiome/issues/7596) | S | R20.17 · browse | Y | Landing on the feedback or changes tab never loads the spec (RCB-17). |
| 131 | ✅ [#7598](https://github.com/apiome/apiome/issues/7598) | S | R20.18 · browse | Y | A slow earlier response can show the wrong document (RCB-19). |
| 132 | ✅ [#7599](https://github.com/apiome/apiome/issues/7599) | S | R20.19 · browse | Y | Feedback buttons hang after a network error (RCB-20). |
| 133 | ✅ [#7600](https://github.com/apiome/apiome/issues/7600) | S | R20.20 · browse | N | Search results repeat or go missing between pages, and the pager offers pages that can't be reached (RCB-21). After #7615, in the same file. |

> **Checkpoint:** Browse reads the database with a role that cannot write; nothing disabled or private is shown; one visitor cannot use up the site; the runbook's check passes on a clean deploy.

## Epic 22: Proven and operable

Done when tests prove every night that Apiome works as a whole, and the people who run it know when it doesn't. Added 2026-12-22, after a review of what this order did not cover. R22.1, R22.2 and R22.4 are in Epic 17 above, because they are built first.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 134 | ✅ [#8105](https://github.com/apiome/apiome/issues/8105) | M | R22.3 · rest · db · ci | Y | The three nightly speed checks are always red, so a slowdown would go unseen: set honest budgets, and fix what is really slow (REL-15). After #8082. |
| 135 | ✅ [#8107](https://github.com/apiome/apiome/issues/8107) | M | R22.5 · db · mcp · mock | N | MCP and the mock connect to the database as the superuser: give each its own role with only the rights it needs (REL-17). After #8096. The second slice of #7788. **Needs you:** the roles' passwords in production. |
| 136 | ✅ [#8109](https://github.com/apiome/apiome/issues/8109) | S | R22.7 · docs · db | Y | The backup guide never says to keep the application's encryption keys, without which a restored database can't read its stored credentials (REL-19). |
| 137 | ✅ [#8110](https://github.com/apiome/apiome/issues/8110) | S | R22.8 · docs · browse · ui | Y | There is no way to report a security problem or a bad public API: `SECURITY.md`, a report link on Browse, and the legal pages set in production (REL-20). **Needs you:** the contact address, and turning on private vulnerability reporting. |

> **Checkpoint:** The golden path, the sign-in journey and the speed checks pass every night; stopping a service raises an alert; a restore on a new host can read its stored credentials.

## Epic 24: The same quality history for everyone

Done when everyone in a workspace sees the same quality history for an API, and can tell whether it is getting better or worse. Added 2026-12-22: the first ticket of *Quality over time*; its other eight stay in the *Quality over time* release, 1.4 since 2026-12-30 ([NEXT_ROADMAPS.md](NEXT_ROADMAPS.md)).

Its ticket, #7923 (R24.1), is built early: it is in the table of Epic 17.

It is right when two people open the same API and see the same quality line, including the versions imported before this change.

## Epic 25: The first ten minutes

Done when someone new, with nobody beside them, goes from importing an API to seeing what is wrong with it without being led somewhere else. Added 2026-12-22. The guided fix (#7928) and the timed first run (#7930) stay in the *Quality over time* release (1.4 since 2026-12-30).

R25.1, R25.2 and R25.3 are built early: they are in the table of Epic 17.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 138 | ✅ [#8118](https://github.com/apiome/apiome/issues/8118) | M | R25.4 · rest · ui · db | N | The API checks no plan limit, and library items have none: check both on the server, wherever one is created (REL-24). After #8116. |

> **Checkpoint:** In a new workspace, Getting started begins at 0 of 5; following its buttons leads from an import to that API's findings, and no button on the way does nothing.

## Epic 26: MCP only reads

Done when nothing an agent can reach through Apiome's MCP server, in Apiome or in a customer's own API, can change anything. From [decision 2](decisions/0002-mcp-is-read-only.md), 2026-12-23.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 139 | ✅ [#8127](https://github.com/apiome/apiome/issues/8127) | M | R26.1 · mcp · rest · ui · db | N | The docs say MCP is read-only, but `contract_run_start` and `pact.record_deployment` write: remove both, and test that every tool only reads (REL-25). |
| 140 | ✅ [#8129](https://github.com/apiome/apiome/issues/8129) | M | R26.2 · rest · mcp · ui · db | N | Agent access lets someone switch on a write operation of a customer's API for agents: reads only, and no switch (REL-26). After #8127. |

> **Checkpoint:** With an MCP API key and with an agent key, every tool the server lists is marked read-only, and the release's end-to-end check proves it.

## Epic 18: The release gate

Done when the release passes its end-to-end check on a clean deploy, and 1.0 is cut.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 141 | ⬜ [#8039](https://github.com/apiome/apiome/issues/8039) | M | R18.1 · all | N | Release gate for 1.0: check the release end to end on a clean deploy, MCP included, and cut 1.0 (REL-1). After every ticket above. The clean deploy follows the [runbook](runbooks/PRODUCTION_DEPLOY.md), with the `browse` profile and its check (§4.8). The findings were sorted on 2026-12-22 ([TRIAGE_1_0.md](TRIAGE_1_0.md)). **Needs you:** the release sign-off. |

> **Checkpoint:** Apiome 1.0 is tagged and published.
