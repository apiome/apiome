# Roadmap 01: Release 1.0

> **Order 01** ([NEXT_ROADMAPS](../NEXT_ROADMAPS.md)). Its tickets already exist on GitHub; they entered [`docs/OOE.md`](../OOE.md) on 2026-12-16.

## Description

> I am trying to get apiome to a 1.0 release, and harden the current code the way it exists. I realize there's hundreds of additional issues forthcoming, but those are mainly for new features, or enhancements to existing features.

> Additionally, turn off agreements since they're not finished. … it's fine to turn those off for the MVP.

Requested 2026-12-13 and 2026-12-16.

## Where this starts

- The MVP launch OOE ([finished/OOE_MVP_LAUNCH.md](../finished/OOE_MVP_LAUNCH.md)) finished its fix-now, safety-net, scope-boundary and job-engine work. Its new features (the jobs admin console, quality over time, demo videos) and refactors were moved after 1.0 on 2026-12-16; they are releases in [NEXT_ROADMAPS](../NEXT_ROADMAPS.md).
- The eight hardening epics (#7523, #7579, #7631, #7665, #7724, #7769, #7804, #7877) hold 309 open findings: 34 high, 224 medium, 51 low. 1.0 fixes every high one; the release gate triages the rest.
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

**Checkpoint:** No known security finding is open.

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

## Epic 18: The release gate

Done when the hardening epics are triaged, the release passes its end-to-end check on a clean deploy, and 1.0 is cut.

| # | Issue | Key | Summary | Size | Parallel | Area |
| --- | --- | --- | --- | --- | --- | --- |
| 18.1 | [#8039](https://github.com/apiome/apiome/issues/8039) | REL-1 | Release gate for 1.0: triage the hardening epics, check the release end to end on a clean deploy, cut 1.0 | M | N | all |

- **18.1 (#8039):** after every ticket above. **Needs you:** the triage decisions and the release sign-off.

**Checkpoint:** Apiome 1.0 is tagged and published.

## Work in order

The order of [`docs/OOE.md`](../OOE.md): agreements off first (it changes what the rest is tested against), the finished job handling, then security, data integrity, import fidelity, the CLI, and performance and availability. Within an epic the `Y` tickets can be built side by side. The gate is last.

```mermaid
flowchart LR
  A[11 agreements off] --> G[18 release gate]
  B[12 job handling] --> G
  C[13 security] --> G
  D[14 data integrity] --> G
  E[15 import fidelity] --> G
  F[16 CLI] --> G
  P[17 performance] --> G
```
