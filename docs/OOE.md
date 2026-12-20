# Order of Execution: Apiome 1.0

The tickets of [roadmap 01: Release 1.0](roadmaps/ROADMAP_01_RELEASE_1_0.md), in the order they are built. `ouro list --repo apiome/apiome` reads this file, and `ouro run --next N` takes tickets from the top. Mark a ticket ✅ when it closes. What comes after 1.0 is in [NEXT_ROADMAPS.md](NEXT_ROADMAPS.md); the OOE this replaced, with the MVP launch's finished work, is in [finished/OOE_MVP_LAUNCH.md](finished/OOE_MVP_LAUNCH.md).

**#** is the place in the order, **Ticket** the GitHub issue (⬜ open, ✅ closed), **Size** its estimated size (XS under half a day, S about a day, M two to three days, L about a week: split an L before building it), and **Code · area** the roadmap's item (`R<epic>.<issue>`) and the package it changes. **Parallel** `Y`: it can be built beside the other `Y` tickets of its epic; `N`: it can't. The tickets it comes after are named in *What and why*.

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

> **Checkpoint:** No known security finding is open.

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
| 23 | ⬜ [#7681](https://github.com/apiome/apiome/issues/7681) | S | R16.2 · cli | Y | Export job download never checks the HTTP status: an error body is written as the artifact, exit 0 (RCC-16). |
| 24 | ✅ [#7682](https://github.com/apiome/apiome/issues/7682) | S | R16.3 · cli | Y | `apiome operations show` calls REST routes that do not exist, and ignores which operation was asked for (RCC-17). |
| 25 | ⬜ [#7683](https://github.com/apiome/apiome/issues/7683) | M | R16.4 · cli | Y | `projects export` silently truncates the "whole project" backup, and many list reads ignore server paging (RCC-18). |
| 26 | ✅ [#7684](https://github.com/apiome/apiome/issues/7684) | S | R16.5 · cli | Y | `import auto -` (stdin) can never import an OpenAPI document; URL sources are fetched twice (RCC-19). |
| 27 | ✅ [#7685](https://github.com/apiome/apiome/issues/7685) | M | R16.6 · cli | Y | The CLI's OpenAPI normalisers rewrite every mapping in the document — examples, defaults and extensions included — and no other import path applies… (RCC-20). |

> **Checkpoint:** The CLI never reports success on a failure and never truncates silently.

## Epic 17: Errors, performance and availability

Done when no single request can freeze a service, hang a tab or take a mock offline.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 28 | ⬜ [#7540](https://github.com/apiome/apiome/issues/7540) | S | R17.1 · rest | Y | Saved MCP catalog searches: every create, and every update of `filters`, returns 500 (RCH-17). |
| 29 | ⬜ [#7535](https://github.com/apiome/apiome/issues/7535) | S | R17.2 · rest | Y | Format-detection regexes are quadratic on blank-line runs — one detect call can freeze the whole process (RCH-12). |
| 30 | ⬜ [#7563](https://github.com/apiome/apiome/issues/7563) | M | R17.3 · rest | Y | Lint report GET runs document rebuild, linting and DB writes on the event loop (RCH-40). |
| 31 | ⬜ [#7564](https://github.com/apiome/apiome/issues/7564) | M | R17.4 · rest | Y | xRegistry, `agents.json` and `llms.txt` read every published version of the tenant — with change-report aggregates — on every request, on the event… (RCH-41). |
| 32 | ⬜ [#7565](https://github.com/apiome/apiome/issues/7565) | M | R17.5 · rest | Y | Mock data plane blocks the event loop, re-hashes the whole spec and opens a new HTTP client on every request (RCH-42). |
| 33 | ⬜ [#7746](https://github.com/apiome/apiome/issues/7746) | S | R17.6 · mock | Y | Every validation call deep-copies the whole OpenAPI document and rebuilds its validator (RMK-22). |
| 34 | ⬜ [#7747](https://github.com/apiome/apiome/issues/7747) | M | R17.7 · mock | Y | Sandbox and preview verify and compile the whole bundle on every request (RMK-23). |
| 35 | ⬜ [#7755](https://github.com/apiome/apiome/issues/7755) | M | R17.8 · mock | Y | The gRPC mock is unreachable on a cold cache and goes dark again every spec-cache TTL (RMK-31). |
| 36 | ⬜ [#7756](https://github.com/apiome/apiome/issues/7756) | M | R17.9 · mock | Y | GraphQL mock: small anonymous queries block the event loop — aliased introspection bypasses the complexity cap, fragment fan-out is exponential, deep… (RMK-32). |
| 37 | ⬜ [#7854](https://github.com/apiome/apiome/issues/7854) | M | R17.10 · ui | Y | MCP Insight fires 12 + N requests on open (N = snapshots, up to 200), all eagerly (RCU-50). |
| 38 | ⬜ [#7610](https://github.com/apiome/apiome/issues/7610) | S | R17.11 · browse | Y | SpecViewer serialises the whole spec on every render, and statically imports `yaml` (RCB-31). |
| 39 | ⬜ [#7593](https://github.com/apiome/apiome/issues/7593) | M | R17.12 · browse | Y | Hydration mismatches: locale-dependent dates and numbers, `Date.now()` relative times, `localStorage` read in a state initialiser (RCB-14). |
| 40 | ⬜ [#7592](https://github.com/apiome/apiome/issues/7592) | S | R17.13 · browse | Y | Search palette, Try It relay, sample generation, the navbar logo and badge links ignore `NEXT_PUBLIC_BASE_PATH` (RCB-13). |
| 41 | ⬜ [#7620](https://github.com/apiome/apiome/issues/7620) | S | R17.14 · browse | Y | The Browse image is built without a lockfile; the committed `package-lock.json` is stale; the base image floats (RCB-41). |

> **Checkpoint:** No known request can block an event loop, hang a page or make a mock unreachable.

## Epic 18: The release gate

Done when the hardening epics are triaged, the release passes its end-to-end check on a clean deploy, and 1.0 is cut.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 42 | ⬜ [#8039](https://github.com/apiome/apiome/issues/8039) | M | R18.1 · all | N | Release gate for 1.0: triage the hardening epics, check the release end to end on a clean deploy, cut 1.0 (REL-1). After every ticket above. **Needs you:** the triage decisions and the release sign-off. |

> **Checkpoint:** Apiome 1.0 is tagged and published.
