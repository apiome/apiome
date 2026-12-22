# Roadmap 01: Release 1.0

> **Order 01** ([NEXT_ROADMAPS](../NEXT_ROADMAPS.md)). Its tickets already exist on GitHub; they entered [`docs/OOE.md`](../OOE.md) on 2026-12-16.

## Description

> I am trying to get apiome to a 1.0 release, and harden the current code the way it exists. I realize there's hundreds of additional issues forthcoming, but those are mainly for new features, or enhancements to existing features.

> Additionally, turn off agreements since they're not finished. … it's fine to turn those off for the MVP.

Requested 2026-12-13 and 2026-12-16.

## Where this starts

- The MVP launch OOE ([finished/OOE_MVP_LAUNCH.md](../finished/OOE_MVP_LAUNCH.md)) finished its fix-now, safety-net, scope-boundary and job-engine work. Its new features (the jobs admin console, quality over time, demo videos) and refactors were moved after 1.0 on 2026-12-16; they are releases in [NEXT_ROADMAPS](../NEXT_ROADMAPS.md).
- The eight hardening epics (#7523, #7579, #7631, #7665, #7724, #7769, #7804, #7877) hold 309 open findings: 34 high, 224 medium, 51 low. 1.0 fixes every high one; the release gate triages the rest.
- On 2026-12-21 the code was reviewed again against the order, with 33 of its 42 tickets done. Epic 19 comes from that review: four new tickets (the REST suite, Browse checks, dependencies and their audit) and 17 open findings that should not wait for the gate's triage. #7857 and #7834 were in it for a few hours and are out again: their code sits behind `FEATURE_GITLIKE`, which is off, and its routes answer 404 (see [NEXT_ROADMAPS](../NEXT_ROADMAPS.md)). They, and #7799, are rated medium, as their comments of 2026-12-05 and 06 decided.
- Contract Agreements were taken out of the release plan on 2026-12-06 but are still served.

## MVP definition

The MVP is the whole roadmap: 1.0 is cut when every ticket below is closed. Each epic's checkpoint says what is true when it is done.

## Epics

| Epic | Name | Goal | MVP |
| --- | --- | --- | --- |
| 11 | Contract Agreements off |  Contract Agreements are off everywhere, behind one switch, with their code and data kept. | Y |
| 12 | Job handling, finished |  the job system that replaced the in-process sweeps is fair across tenants and tested against a real database. | Y |
| 13 | Security blockers |  pull-request code can no longer reach the release runners, credentials stay with their publisher, and the app sends security headers. | Y |
| 14 | Data integrity |  no screen, editor or database rule writes the wrong data or refuses a legitimate delete. | Y |
| 15 | Import fidelity |  importing a real specification keeps everything it should, on the stable formats. | Y |
| 16 | CLI correctness |  the CLI's tenant, export, operations, backup and import commands do what they say, or fail loudly. | Y |
| 17 | Errors, performance and availability |  no single request can freeze a service, hang a tab or take a mock offline. | Y |
| 19 | Tested, patched and closed |  every change is tested before it merges, no shipped dependency has a known critical or high vulnerability, and the worst open security, data and upgrade findings are fixed. | Y |
| 21 | Security and network | an anonymous caller cannot exhaust, script or see into what belongs to someone else, and a break-in at one service does not open the others. | Y |
| 20 | Browse, ready for the public | an anonymous visitor cannot see what is private, reach what is internal or stall the site, and Browse can be deployed from the runbook. | Y |
| 18 | The release gate |  the hardening epics are triaged, the release passes its end-to-end check on a clean deploy, and 1.0 is cut. | Y |

Codes in the OOE are `R<epic>.<issue>`; each ticket keeps its own key (RCH-12, SCP-6, …) in its title. Sizes are estimates made on 2026-12-16 from each issue; an L is split before it is built.

---

## Epic 11: Contract Agreements off

Done when Contract Agreements are off everywhere, behind one switch, with their code and data kept.

| # | Issue | Key | Summary | Size | Parallel | Area |
| --- | --- | --- | --- | --- | --- | --- |
| 11.1 | [#8041](https://github.com/apiome/apiome/issues/8041) | SCP-6 | Turn Contract Agreements off: one server switch; the agreement routes answer 404, the lifecycle sweep and agreement jobs stop; pact and can-i-deploy work without them | M | N | rest |
| 11.2 | [#8042](https://github.com/apiome/apiome/issues/8042) | SCP-7 | Hold Contract Agreements back in the UI: `agreements` in `UNRELEASED_FEATURE_IDS`, its pages and proxies 404, no roles, scopes or help entries | S | N | ui |
| 11.3 | [#8043](https://github.com/apiome/apiome/issues/8043) | SCP-8 | Docs: Contract Agreements are not in this release; REST reference, README, release notes, `SCOPE_BOUNDARY.md`; the CAG issues deferred | S | N | docs |

- **11.2 (#8042):** after #8041.
- **11.3 (#8043):** after #8041, #8042.

**Checkpoint:** No page, route, job, scope or doc offers agreements; turning the switch on brings them back.

---

## Epic 12: Job handling, finished

Done when the job system that replaced the in-process sweeps is fair across tenants and tested against a real database.

| # | Issue | Key | Summary | Size | Parallel | Area |
| --- | --- | --- | --- | --- | --- | --- |
| 12.1 | [#7545](https://github.com/apiome/apiome/issues/7545) | RCH-22 | Auto-export queue: one tenant at its export-slot cap starves every other tenant | S | Y | rest |
| 12.2 | [#7792](https://github.com/apiome/apiome/issues/7792) | RDB-23 | The usage sweep (V290) missed the treatment its agent twin got in V429 | S | Y | db |
| 12.3 | [#7909](https://github.com/apiome/apiome/issues/7909) | JOB-1.11 | Tests for job handling against a real database: crash, retry, idempotency, fairness, deploy skew | M | Y | rest |

**Checkpoint:** Job handling is tested against a real database, and no tenant can starve another.

---

## Epic 13: Security blockers

Done when pull-request code can no longer reach the release runners, credentials stay with their publisher, and the app sends security headers.

| # | Issue | Key | Summary | Size | Parallel | Area |
| --- | --- | --- | --- | --- | --- | --- |
| 13.1 | [#7676](https://github.com/apiome/apiome/issues/7676) | RCC-11 | All 31 workflows use self-hosted runners in a public repository; 18 run pull-request code on them with approval only for first-time contributors | M | Y | ci |
| 13.2 | [#7584](https://github.com/apiome/apiome/issues/7584) | RCB-5 | Try It credentials are stored per scheme name, so one publisher's token is sent to another publisher's server | S | Y | browse |
| 13.3 | [#7819](https://github.com/apiome/apiome/issues/7819) | RCU-15 | The app sends no security headers: a content security policy (report-only first), frame protection and HSTS | S | Y | ui |

- **13.1 (#7676):** **Needs you:** the fork-PR approval setting and the runners themselves.

**Checkpoint:** No finding of this epic is open. The other security findings are in Epic 19, and the gate triages the rest.

---

## Epic 14: Data integrity

Done when no screen, editor or database rule writes the wrong data or refuses a legitimate delete.

| # | Issue | Key | Summary | Size | Parallel | Area |
| --- | --- | --- | --- | --- | --- | --- |
| 14.1 | [#7775](https://github.com/apiome/apiome/issues/7775) | RDB-6 | `users create` and `users set-password` write a column that sign-in no longer reads | S | Y | db |
| 14.2 | [#7781](https://github.com/apiome/apiome/issues/7781) | RDB-12 | Write-once triggers reject the database's own foreign-key actions: deleting a user, project or tenant fails, and verification retention can never run | M | Y | db |
| 14.3 | [#7536](https://github.com/apiome/apiome/issues/7536) | RCH-13 | `publish_version` commits the publish before class schemas, notifications and the audit row are written | M | Y | rest |
| 14.4 | [#7859](https://github.com/apiome/apiome/issues/7859) | RCU-55 | Versions page: "Append to changelog" saves with another revision's form state; late responses show one project's revisions under another | L | Y | ui |
| 14.5 | [#7864](https://github.com/apiome/apiome/issues/7864) | RCU-60 | Switching workspace leaves screens on the previous tenant's rows and permissions; a refused switch is shown as successful | M | Y | ui |
| 14.6 | [#7874](https://github.com/apiome/apiome/issues/7874) | RCU-70 | Editors that overwrite stored data: the primitive editor rewrites the schema from a lossy form; mock editors save an empty document after a failed load | M | Y | ui |
| 14.7 | [#7738](https://github.com/apiome/apiome/issues/7738) | RMK-14 | One unstorable consumer-capture call fails the whole flush for every tenant | S | Y | mock |

- **14.4 (#7859):** Split before building: fix the bugs, then split the Versions page.

**Checkpoint:** No known data-loss or wrong-write bug is open.

---

## Epic 15: Import fidelity

Done when importing a real specification keeps everything it should, on the stable formats.

| # | Issue | Key | Summary | Size | Parallel | Area |
| --- | --- | --- | --- | --- | --- | --- |
| 15.1 | [#7872](https://github.com/apiome/apiome/issues/7872) | RCU-68 | OpenAPI import drops `$ref` parameters, responses and request bodies, and collapses all referenced parameters into one | M | Y | ui |
| 15.2 | [#7836](https://github.com/apiome/apiome/issues/7836) | RCU-32 | Schemas whose class name differs from the schema key lose their path links on import | S | N | ui |
| 15.3 | [#7860](https://github.com/apiome/apiome/issues/7860) | RCU-56 | Two reference walks are factorial in the size of a reference cycle: large real specs hang the tab at Analyze and at Preview | M | Y | ui |
| 15.4 | [#7858](https://github.com/apiome/apiome/issues/7858) | RCU-54 | The import wizard can analyse and import a different document than the one on screen, start from a stale plan, and double-submit | M | Y | ui |
| 15.5 | [#7873](https://github.com/apiome/apiome/issues/7873) | RCU-69 | Format converters lose or invent content on ordinary input: Swagger 2, Protobuf, GraphQL, Avro, Thrift, RAML, JSON Schema | L | Y | ui |

- **15.2 (#7836):** after #7872.
- **15.5 (#7873):** Split by converter before building; the stable formats first.

**Checkpoint:** A real OpenAPI document and each stable format import without loss or hangs.

---

## Epic 16: CLI correctness

Done when the CLI's tenant, export, operations, backup and import commands do what they say, or fail loudly.

| # | Issue | Key | Summary | Size | Parallel | Area |
| --- | --- | --- | --- | --- | --- | --- |
| 16.1 | [#7680](https://github.com/apiome/apiome/issues/7680) | RCC-15 | A tenant given as a UUID breaks every tenant-scoped command (`limit=200` against a server maximum of 100) | S | Y | cli |
| 16.2 | [#7681](https://github.com/apiome/apiome/issues/7681) | RCC-16 | Export job download never checks the HTTP status: an error body is written as the artifact, exit 0 | S | Y | cli |
| 16.3 | [#7682](https://github.com/apiome/apiome/issues/7682) | RCC-17 | `apiome operations show` calls REST routes that do not exist, and ignores which operation was asked for | S | Y | cli |
| 16.4 | [#7683](https://github.com/apiome/apiome/issues/7683) | RCC-18 | `projects export` silently truncates the "whole project" backup, and many list reads ignore server paging | M | Y | cli |
| 16.5 | [#7684](https://github.com/apiome/apiome/issues/7684) | RCC-19 | `import auto -` (stdin) can never import an OpenAPI document; URL sources are fetched twice | S | Y | cli |
| 16.6 | [#7685](https://github.com/apiome/apiome/issues/7685) | RCC-20 | The CLI's OpenAPI normalisers rewrite every mapping in the document — examples, defaults and extensions included — and no other import path applies them | M | Y | cli |

**Checkpoint:** The CLI never reports success on a failure and never truncates silently.

---

## Epic 17: Errors, performance and availability

Done when no single request can freeze a service, hang a tab or take a mock offline.

| # | Issue | Key | Summary | Size | Parallel | Area |
| --- | --- | --- | --- | --- | --- | --- |
| 17.1 | [#7540](https://github.com/apiome/apiome/issues/7540) | RCH-17 | Saved MCP catalog searches: every create, and every update of `filters`, returns 500 | S | Y | rest |
| 17.2 | [#7535](https://github.com/apiome/apiome/issues/7535) | RCH-12 | Format-detection regexes are quadratic on blank-line runs — one detect call can freeze the whole process | S | Y | rest |
| 17.3 | [#7563](https://github.com/apiome/apiome/issues/7563) | RCH-40 | Lint report GET runs document rebuild, linting and DB writes on the event loop | M | Y | rest |
| 17.4 | [#7564](https://github.com/apiome/apiome/issues/7564) | RCH-41 | xRegistry, `agents.json` and `llms.txt` read every published version of the tenant — with change-report aggregates — on every request, on the event loop | M | Y | rest |
| 17.5 | [#7565](https://github.com/apiome/apiome/issues/7565) | RCH-42 | Mock data plane blocks the event loop, re-hashes the whole spec and opens a new HTTP client on every request | M | Y | rest |
| 17.6 | [#7746](https://github.com/apiome/apiome/issues/7746) | RMK-22 | Every validation call deep-copies the whole OpenAPI document and rebuilds its validator | S | Y | mock |
| 17.7 | [#7747](https://github.com/apiome/apiome/issues/7747) | RMK-23 | Sandbox and preview verify and compile the whole bundle on every request | M | Y | mock |
| 17.8 | [#7755](https://github.com/apiome/apiome/issues/7755) | RMK-31 | The gRPC mock is unreachable on a cold cache and goes dark again every spec-cache TTL | M | Y | mock |
| 17.9 | [#7756](https://github.com/apiome/apiome/issues/7756) | RMK-32 | GraphQL mock: small anonymous queries block the event loop — aliased introspection bypasses the complexity cap, fragment fan-out is exponential, deep nesting is an unhandled `RecursionError` | M | Y | mock |
| 17.10 | [#7854](https://github.com/apiome/apiome/issues/7854) | RCU-50 | MCP Insight fires 12 + N requests on open (N = snapshots, up to 200), all eagerly | M | Y | ui |
| 17.11 | [#7610](https://github.com/apiome/apiome/issues/7610) | RCB-31 | SpecViewer serialises the whole spec on every render, and statically imports `yaml` | S | Y | browse |
| 17.12 | [#7593](https://github.com/apiome/apiome/issues/7593) | RCB-14 | Hydration mismatches: locale-dependent dates and numbers, `Date.now()` relative times, `localStorage` read in a state initialiser | M | Y | browse |
| 17.13 | [#7592](https://github.com/apiome/apiome/issues/7592) | RCB-13 | Search palette, Try It relay, sample generation, the navbar logo and badge links ignore `NEXT_PUBLIC_BASE_PATH` | S | Y | browse |
| 17.14 | [#7620](https://github.com/apiome/apiome/issues/7620) | RCB-41 | The Browse image is built without a lockfile; the committed `package-lock.json` is stale; the base image floats | S | Y | browse |

**Checkpoint:** No known request can block an event loop, hang a page or make a mock unreachable.

---

## Epic 19: Tested, patched and closed

Done when every change is tested before it merges, no shipped dependency has a known critical or high vulnerability, and the worst open security, data and upgrade findings are fixed.

| # | Issue | Key | Summary | Size | Parallel | Area |
| --- | --- | --- | --- | --- | --- | --- |
| 19.1 | [#8082](https://github.com/apiome/apiome/issues/8082) | REL-2 | The full REST test suite is red (37 failures when it last ran) and does not run on pull requests | M | N | ci · rest |
| 19.2 | [#8085](https://github.com/apiome/apiome/issues/8085) | REL-5 | Browse has no pull-request checks: lint, types, tests and build run only after a merge | S | Y | ci · browse |
| 19.3 | [#8083](https://github.com/apiome/apiome/issues/8083) | REL-3 | Upgrade dependencies with known vulnerabilities (Next.js first), and ship the versions that were tested | L | N | all |
| 19.4 | [#8084](https://github.com/apiome/apiome/issues/8084) | REL-4 | Audit dependencies in CI, and extend Dependabot beyond GitHub Actions | S | N | ci |
| 19.7 | [#7825](https://github.com/apiome/apiome/issues/7825) | RCU-21 | Workspace "require two-factor" is enforced only by a page layout guard, which also fails open | M | Y | ui · rest |
| 19.8 | [#7639](https://github.com/apiome/apiome/issues/7639) | RCM-8 | MCP `version.export` bypasses the role check, the audit and the published-only rule | M | Y | mcp · rest |
| 19.9 | [#7525](https://github.com/apiome/apiome/issues/7525) | RCH-2 | Class-property routes accept `property_id`, `primitive_id` and `parent_id` from any tenant | M | Y | rest |
| 19.10 | [#7841](https://github.com/apiome/apiome/issues/7841) | RCU-37 | Proxy routes build REST URLs from unencoded request values, letting a caller reach any REST path | L | Y | ui |
| 19.11 | [#7842](https://github.com/apiome/apiome/issues/7842) | RCU-38 | Server-side request forgery in `POST /api/repositories/test-public-url` | S | Y | ui |
| 19.12 | [#7530](https://github.com/apiome/apiome/issues/7530) | RCH-7 | Push-webhook deliveries skip the SSRF guard and return response previews | S | Y | rest |
| 19.13 | [#7533](https://github.com/apiome/apiome/issues/7533) | RCH-10 | WSDL fetch sends the user's credential headers to every host the WSDL references | S | Y | rest |
| 19.14 | [#7672](https://github.com/apiome/apiome/issues/7672) | RCC-7 | HAR intake uploads credentials: `Authorization` and `Cookie` values, unredacted | S | Y | cli |
| 19.15 | [#7674](https://github.com/apiome/apiome/issues/7674) | RCC-9 | `mcp policy set --file` fails open: missing fields allow anonymous MCP and empty the tool ceiling | S | Y | cli |
| 19.16 | [#7759](https://github.com/apiome/apiome/issues/7759) | RMK-35 | Remove on-demand Kafka publish from the mock: caller-supplied payloads must never reach a broker | S | Y | mock |
| 19.17 | [#7824](https://github.com/apiome/apiome/issues/7824) | RCU-20 | Open redirect: the callback-path check accepts `/<TAB>/evil.com` | S | Y | ui |
| 19.18 | [#7589](https://github.com/apiome/apiome/issues/7589) | RCB-10 | No security headers or CSP in Browse; Monaco is loaded from a third-party CDN at runtime | M | Y | browse |
| 19.19 | [#7777](https://github.com/apiome/apiome/issues/7777) | RDB-8 | Migrator: no lock against concurrent runs, no `lock_timeout`, no way to run outside a transaction | M | N | db |
| 19.20 | [#7799](https://github.com/apiome/apiome/issues/7799) | RDB-30 | Upgrade notes for V400–V490: a maintenance window for self-hosted installs; check table and index bloat on production's `versions` | S | Y | db · docs |
| 19.21 | [#7780](https://github.com/apiome/apiome/issues/7780) | RDB-11 | "Tenant backup" and "PITR" cover three tables and are not a consistent snapshot | M | Y | db |
| 19.22 | [#7541](https://github.com/apiome/apiome/issues/7541) | RCH-18 | Branch merge advances the target tip without compare-and-set (lost update) | S | Y | rest |
| 19.23 | [#7838](https://github.com/apiome/apiome/issues/7838) | RCU-34 | Project delete and edit by direct SQL: permanent delete fails, and saving the edit dialog wipes metadata | M | Y | ui |
| 19.24 | [#8088](https://github.com/apiome/apiome/issues/8088) | REL-6 | One command starts a seeded test stack (app, database, account, API key), so a change can be tried unattended | M | N | scripts |
| 19.25 | [#8094](https://github.com/apiome/apiome/issues/8094) | REL-7 | The UI checks fail on `main` (9 unit tests, 2 browser specs, the Catalog journey), so every UI pull request is red | M | Y | ui · ci |

- **19.1 (#8082):** Built first: until it is done, REST changes merge untested. **Needs you:** making the check required on `main`.
- **19.2 (#8085):** Before the Browse tickets below, so they are checked.
- **19.3 (#8083):** After #8082. Split by package before building.
- **19.4 (#8084):** After #8083. **Needs you:** turning on Dependabot alerts.
- **19.10 (#7841):** Split by route family before building.
- **19.20 (#7799):** Rescoped: production has run V400–V490, so the scripts stay as released. The migrator's safeguards are #7777. **Needs you:** running the bloat check on production.
- **19.24 (#8088):** After #8082. **Needs you:** Docker or PostgreSQL on the machine that validates. Added 2026-12-21: 97 of the 103 test steps that could not be run in the last 40 validated pull requests needed it.
- **19.25 (#8094):** After #8082. **Needs you:** the runner `node-14`. Added 2026-12-21.

**Checkpoint:** The full test suites pass on every pull request; no `sev:high` finding is open; every finding of this epic is closed; an upgrade of a populated database is rehearsed.

---

## Epic 21: Security and network

Done when an anonymous caller cannot exhaust, script or see into what belongs to someone else, and a break-in at one service does not open the others.

| # | Issue | Key | Summary | Size | Parallel | Area |
| --- | --- | --- | --- | --- | --- | --- |
| 21.1 | [#7736](https://github.com/apiome/apiome/issues/7736) | RMK-12 | Behind the proxy every caller of a mock shares one rate limit, and the limit runs after the key check | M | N | mock |
| 21.2 | [#7758](https://github.com/apiome/apiome/issues/7758) | RMK-34 | Event streams have no cap or lifetime: one idle connection can use up a monthly quota | M | N | mock |
| 21.3 | [#7731](https://github.com/apiome/apiome/issues/7731) | RMK-7 | One caller can fill the session cap of every workspace | M | N | mock |
| 21.4 | [#7735](https://github.com/apiome/apiome/issues/7735) | RMK-11 | A published spec can run script on the mock's address: no `nosniff`, CSP or sandbox headers | S | Y | mock |
| 21.5 | [#7636](https://github.com/apiome/apiome/issues/7636) | RCM-5 | Anyone can open MCP sessions without a key, a cap or an idle timeout | S | Y | mcp |
| 21.6 | [#7827](https://github.com/apiome/apiome/issues/7827) | RCU-23 | State-changing routes do not check where a request came from | M | Y | ui |
| 21.7 | [#7865](https://github.com/apiome/apiome/issues/7865) | RCU-61 | Opening a private version puts the API key in the URL, and keeps it in the browser by default | S | Y | ui |
| 21.8 | [#7839](https://github.com/apiome/apiome/issues/7839) | RCU-35 | Home shows data of suspended memberships and disabled workspaces | M | Y | ui |
| 21.9 | [#7562](https://github.com/apiome/apiome/issues/7562) | RCH-39 | A webhook test run gives any member with `pacts:create` the stored secrets | S | Y | rest |
| 21.10 | [#7532](https://github.com/apiome/apiome/issues/7532) | RCH-9 | Webhook delivery logs show secrets sent in headers with ordinary names | S | N | rest |
| 21.11 | [#8100](https://github.com/apiome/apiome/issues/8100) | REL-11 | The public proxy forwards internal endpoints, sets no limits, and sends HSTS for customers' subdomains | S | Y | deploy |
| 21.12 | [#8101](https://github.com/apiome/apiome/issues/8101) | REL-12 | Containers share one network and run with default privileges and no limits | M | N | deploy |

- **21.3 (#7731):** Mock data stays temporary and bounded, as decided on #7759.
- **21.9 (#7562):** Decided 2026-12-05: saved webhooks only.
- **21.10 (#7532):** After #7562, in the same code.
- **21.11 (#8100):** **Needs you:** the same rules on the proxy in front of the UI and Browse.
- **21.12 (#8101):** After #8100, in the same files. **Needs you:** the firewall rules on the production host.

**Checkpoint:** No caller can use up another workspace's mock, quota or MCP server; no key or secret reaches a URL or a log; from outside, only the public endpoints answer.

---

## Epic 20: Browse, ready for the public

Done when an anonymous visitor cannot see what is private, reach what is internal or stall the site, and Browse can be deployed from the runbook.

Browse is released with Apiome 1.0 in January. On 2026-12-21 its 45 open findings outside the order, and its code, were reviewed: 16 findings and three new tickets are here. #7621 was closed as a duplicate of #8085. The rest go to the gate's triage.

| # | Issue | Key | Summary | Size | Parallel | Area |
| --- | --- | --- | --- | --- | --- | --- |
| 20.1 | [#8096](https://github.com/apiome/apiome/issues/8096) | REL-8 | Browse connects to the database as its owner: give it a read-only role | M | N | db · browse |
| 20.2 | [#7785](https://github.com/apiome/apiome/issues/7785) | RDB-16 | "Public" has three definitions: disabled projects, versions and workspaces must be hidden on Browse and MCP | M | N | db · mcp · browse |
| 20.3 | [#7587](https://github.com/apiome/apiome/issues/7587) | RCB-8 | Search trusts the summary table, so it can show a version that was made private | S | Y | browse |
| 20.4 | [#7585](https://github.com/apiome/apiome/issues/7585) | RCB-6 | Try It relay: a redirect can reach any path of the mock origin, which defaults to loopback | S | Y | browse · ui |
| 20.5 | [#7586](https://github.com/apiome/apiome/issues/7586) | RCB-7 | Try It relay: deadline, body caps, credential headers across redirects, IPv6 ranges, error text | M | N | browse · ui |
| 20.6 | [#7588](https://github.com/apiome/apiome/issues/7588) | RCB-9 | No canonical public address: feeds, manifests and the sign-in check trust the request's `Host` | M | Y | browse |
| 20.7 | [#7590](https://github.com/apiome/apiome/issues/7590) | RCB-11 | Copyable snippets carry unescaped publisher data into a shell or a page | S | Y | browse |
| 20.8 | [#7591](https://github.com/apiome/apiome/issues/7591) | RCB-12 | `'use server'` on query modules would make them callable from the browser | S | Y | browse |
| 20.9 | [#7603](https://github.com/apiome/apiome/issues/7603) | RCB-24 | Calls to apiome-rest have no timeout: a stalled REST hangs pages and sign-in | S | Y | browse |
| 20.10 | [#7601](https://github.com/apiome/apiome/issues/7601) | RCB-22 | A search failure or a database outage reads as "no results" | S | Y | browse |
| 20.11 | [#7615](https://github.com/apiome/apiome/issues/7615) | RCB-36 | Search can hold every database connection for 30 s | M | N | browse |
| 20.12 | [#8097](https://github.com/apiome/apiome/issues/8097) | REL-9 | Search and "Generate sample" have no per-visitor limit, and the Try It limit can be side-stepped | M | Y | browse |
| 20.13 | [#7608](https://github.com/apiome/apiome/issues/7608) | RCB-29 | `localhost` fallbacks reach visitors; production must refuse to start without its addresses | S | Y | browse |
| 20.14 | [#7623](https://github.com/apiome/apiome/issues/7623) | RCB-44 | No health check, and a full development install in the image | S | Y | browse |
| 20.15 | [#8098](https://github.com/apiome/apiome/issues/8098) | REL-10 | Nothing says how Browse runs in production | S | N | browse · docs |
| 20.16 | [#7602](https://github.com/apiome/apiome/issues/7602) | RCB-23 | "Generate sample" fails for any spec over 256 KB | S | Y | browse |
| 20.17 | [#7596](https://github.com/apiome/apiome/issues/7596) | RCB-17 | Landing on the feedback or changes tab never loads the spec | S | Y | browse |
| 20.18 | [#7598](https://github.com/apiome/apiome/issues/7598) | RCB-19 | A slow earlier response can show the wrong document | S | Y | browse |
| 20.19 | [#7599](https://github.com/apiome/apiome/issues/7599) | RCB-20 | Feedback buttons hang after a network error | S | Y | browse |

- **20.1 (#8096):** After #8088. The first slice of #7788. **Needs you:** the role's password in production.
- **20.2 (#7785):** Decided 2026-12-05: `enabled` hides content. After #8088.
- **20.5 (#7586):** After #7585, in the same file.
- **20.11 (#7615):** After #7601, in the same file.
- **20.14 (#7623):** The start command was fixed by #7620; the rest remains.
- **20.15 (#8098):** After #7588, #7608, #7623 and #8096. **Needs you:** how Browse is hosted today, and its public address.
- **20.16 (#7602):** With #8097: the size cap and the limit are set together.

**Checkpoint:** Browse reads the database with a role that cannot write; nothing disabled or private is shown; one visitor cannot use up the site; the runbook's check passes on a clean deploy.

---

## Epic 18: The release gate

Done when the hardening epics are triaged, the release passes its end-to-end check on a clean deploy, and 1.0 is cut.

| # | Issue | Key | Summary | Size | Parallel | Area |
| --- | --- | --- | --- | --- | --- | --- |
| 18.1 | [#8039](https://github.com/apiome/apiome/issues/8039) | REL-1 | Release gate for 1.0: triage the hardening epics, check the release end to end on a clean deploy, cut 1.0 | M | N | all |

- **18.1 (#8039):** after every ticket above. **Needs you:** the triage decisions and the release sign-off.

**Checkpoint:** Apiome 1.0 is tagged and published.

## Work in order

The order of [`docs/OOE.md`](../OOE.md): agreements off first (it changes what the rest is tested against), the finished job handling, then security, data integrity, import fidelity, the CLI, and performance and availability. Epic 19 was added on 2026-12-21: four of its tickets (the REST suite, the UI checks, the test stack and the Browse checks) come before what is left of Epic 17, and the rest after it, in the order dependencies, security, data and upgrades. Epic 21 (security and network) follows it, then Epic 20 (Browse), except Browse's first three tickets, which come right after the dependencies. Within an epic the `Y` tickets can be built side by side. The gate is last.

```mermaid
flowchart LR
  A[11 agreements off] --> G[18 release gate]
  B[12 job handling] --> G
  C[13 security] --> G
  D[14 data integrity] --> G
  E[15 import fidelity] --> G
  F[16 CLI] --> G
  T[19.1, 19.25, 19.24, 19.2 tests] --> P[17 performance]
  T --> H[19 dependencies, security, data]
  P --> G
  H --> S2[21 security and network]
  S2 --> B2[20 Browse]
  B2 --> G
```
