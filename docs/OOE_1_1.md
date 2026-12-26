# Order of Execution: Apiome 1.1, prepared

The tickets of release **1.1**, *Operate it* ([NEXT_ROADMAPS.md](NEXT_ROADMAPS.md#what-is-in-11)), in the order they are built, with the **Operations dashboard** first. Prepared on 2026-12-24, while 1.0 is still being built.

**This file is not read yet.** `ouro list` and `ouro run` read [`OOE.md`](OOE.md), which holds 1.0 until it is tagged. When 1.0 is done, its OOE moves to `docs/finished/` and this file becomes `OOE.md`. Until then, build nothing from here: 1.0 is frozen and comes first. Plan it again on that day with what 1.0 taught; the order below is the starting point.

**#** is the place in the order, **Ticket** the GitHub issue (⬜ open, ✅ closed), **Size** its estimated size (XS under half a day, S about a day, M two to three days, L about a week: split an L before building it), and **Code · area** the ticket's own code (`OPS1.4` is OPS-1.4) and the package it changes. **Parallel** `Y`: it can be built beside the other `Y` tickets of its epic; `N`: it can't. The tickets it comes after are named in *What and why*.

69 tickets: 25 for the two dashboards (Operations and Adoption), 11 for the jobs console and operator accounts, 5 smaller ones and the 28 faults left from 1.0. Three parts of 1.1 have no tickets yet and are listed [at the end](#not-in-the-order-yet).

**Why the dashboard is first:** it is how the rest of 1.1, and production itself, is watched. Its first seven tickets end in a page that can be used and shown; everything after adds to it.

## Epic OPS-A: The dashboard's first usable page

Done when the Operations page shows service health, the key figures and Traffic, drawn from a history that survives a restart.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 1 | ⬜ [#8172](https://github.com/apiome/apiome/issues/8172) | M | OPS1.1 · deploy | N | Keep a history of metrics: a private metrics database in the production stack, with no published port. The owner confirmed a separate database on 2026-12-24. |
| 2 | ⬜ [#8173](https://github.com/apiome/apiome/issues/8173) | M | OPS1.2 · rest | Y | REST, worker and scheduler publish their metrics: request time as a histogram, jobs, import and export failures. After #8172. |
| 3 | ⬜ [#8174](https://github.com/apiome/apiome/issues/8174) | M | OPS1.3 · ui | Y | UI, Browse, MCP and the mock publish their metrics. After #8172. |
| 4 | ⬜ [#8176](https://github.com/apiome/apiome/issues/8176) | S | OPS1.5 · rest | Y | Record deploys, setting changes and backups as events on the timeline. After #8172. |
| 5 | ⬜ [#8178](https://github.com/apiome/apiome/issues/8178) | M | OPS1.7 · ui | Y | Chart kit: lines, stacks, heatmap and one shared time cursor. |
| 6 | ⬜ [#8177](https://github.com/apiome/apiome/issues/8177) | M | OPS1.6 · rest | N | Admin API that answers the dashboard's questions; the browser never reaches the metrics database itself. After #8173, #8176. |
| 7 | ⬜ [#8179](https://github.com/apiome/apiome/issues/8179) | M | OPS1.8 · ui | N | Operations page: service health, key figures and Traffic. **The first usable page.** After #8174, #8177, #8178. |

> **Checkpoint:** An operator opens Operations in the admin console and reads real traffic over time. Show it to someone before going on.

## Epic OPS-B: Jobs, database, machines and the safety net

Done when every section of the first design is on real data, and the page still works with PostgreSQL stopped.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 8 | ⬜ [#8175](https://github.com/apiome/apiome/issues/8175) | M | OPS1.4 · deploy | Y | Collect PostgreSQL, container, disk and proxy metrics. After #8172. |
| 9 | ⬜ [#8180](https://github.com/apiome/apiome/issues/8180) | M | OPS1.9 · ui | N | Operations page: Jobs and Database. After #8175, #8179. |
| 10 | ⬜ [#8181](https://github.com/apiome/apiome/issues/8181) | M | OPS1.10 · ui | N | Operations page: Machines and storage, and Safety net. After #8175, #8176, #8179. |
| 11 | ⬜ [#8196](https://github.com/apiome/apiome/issues/8196) | M | OPS1.23 · ui | N | The page keeps working when PostgreSQL cannot be reached: a "Database unreachable" banner, the last hour first, PostgreSQL panels stop at their last reading (owner decision, 2026-12-24). After #8177, #8179. |

> **Checkpoint:** Stop PostgreSQL on the test stack: the page loads for a signed-in operator, says so, and shows what led up to it.

## Epic OPS-C: The extended design

Done when every panel of [the design](mockups/ops-dashboard/index.html), on both of its dashboards, is on real data, each names its source, and the page says what watching costs.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 12 | ⬜ [#8185](https://github.com/apiome/apiome/issues/8185) | M | OPS1.12 · rest | Y | More numbers from the services: requests by client, imports and webhooks by outcome, MCP questions by tool, event loop delay, REST threads busy. After #8173, #8174. |
| 13 | ⬜ [#8186](https://github.com/apiome/apiome/issues/8186) | M | OPS1.13 · deploy | Y | More numbers from PostgreSQL, the containers and the machine: transactions, checkpoints, scans, statements; held back, restarts, out-of-memory kills; time spent waiting. After #8175. |
| 14 | ⬜ [#8190](https://github.com/apiome/apiome/issues/8190) | M | OPS1.17 · rest | Y | Alert rules over time, and a record of incidents with what people saw, the cause and what changed. It shows; it tells nobody (#8108). After #8173, #8176. |
| 15 | ⬜ [#8193](https://github.com/apiome/apiome/issues/8193) | M | OPS1.20 · ui | N | Operations page: the added panels of Traffic, Jobs and Safety net, and the buttons that jump to a section. After #8179, #8180, #8181, #8185, #8190. |
| 16 | ⬜ [#8194](https://github.com/apiome/apiome/issues/8194) | M | OPS1.21 · ui | N | Operations page: the added panels of Database and Machines, with the statements and containers tables. After #8180, #8181, #8185, #8186. |
| 17 | ⬜ [#8187](https://github.com/apiome/apiome/issues/8187) | M | OPS1.14 · deploy | Y | Outside probe: is each public address reachable, and where does the time go. After #8172. **Needs you:** somewhere outside the production machine to run it. |
| 18 | ⬜ [#8188](https://github.com/apiome/apiome/issues/8188) | M | OPS1.15 · ui | Y | Browser timings: page load and delay after a click for 1 page view in 10, sent to Apiome only, naming nobody. After #8172. |
| 19 | ⬜ [#8191](https://github.com/apiome/apiome/issues/8191) | M | OPS1.18 · ui | N | Operations page: Seen from outside, and Track record (90 days, incidents, deploys per week). After #8179, #8187, #8188, #8190. |
| 20 | ⬜ [#8189](https://github.com/apiome/apiome/issues/8189) | M | OPS1.16 · rest | Y | Product-use counts once an hour: projects by format, active workspaces, quality score, sign-up steps, free workspaces by projects used. Counts only, never a name. After #8172. |
| 21 | ⬜ [#8192](https://github.com/apiome/apiome/issues/8192) | S | OPS1.19 · ui | N | Operations page: Product use. After #8179, #8189. |
| 22 | ⬜ [#8199](https://github.com/apiome/apiome/issues/8199) | M | OPS1.24 · rest | Y | Adoption counts: retention first, then depth of use, sign-ups and time to first value. Active is something done on at least two different days of a week. Real numbers only, with the owner's own workspaces left out. After #8189. |
| 23 | ⬜ [#8200](https://github.com/apiome/apiome/issues/8200) | M | OPS1.25 · ui | N | Adoption dashboard: a second page, switched to from Operations, with the system's record beside the usage. After #8179, #8191, #8192, #8199. |
| 24 | ⬜ [#8195](https://github.com/apiome/apiome/issues/8195) | S | OPS1.22 · ui | N | Every panel names its source, and Cost of watching shows the metrics database's own processor, memory and disk against budgets. After #8179, #8175. |
| 25 | ⬜ [#8182](https://github.com/apiome/apiome/issues/8182) | S | OPS1.11 · docs | N | Sample data, tests and docs for the whole page, and retire the old ops page. After every ticket above. |

> **Checkpoint:** Operations and Adoption match the design panel for panel, on real numbers, and its last section shows measured costs in place of the design's budgets.

## Epic JOB: The jobs console, and operators with names

Done when an operator can see what every background job did, act on it, and have their name on the action.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 26 | ⬜ [#7912](https://github.com/apiome/apiome/issues/7912) | M | JOB2.1 · db | Y | Record what every job did: attempts, events and captured logs. |
| 27 | ⬜ [#7913](https://github.com/apiome/apiome/issues/7913) | M | JOB2.2 · db | Y | Worker and scheduler registry: who is running, on what version, doing what. |
| 28 | ⬜ [#7914](https://github.com/apiome/apiome/issues/7914) | M | JOB2.3 · rest | N | Admin API for jobs: list, detail, attempts, events, logs, schedules and workers. After #7912, #7913. |
| 29 | ⬜ [#7915](https://github.com/apiome/apiome/issues/7915) | M | JOB2.4 · ui | N | Admin console: Jobs overview page. After #7914. |
| 30 | ⬜ [#7916](https://github.com/apiome/apiome/issues/7916) | M | JOB2.5 · ui | N | Admin console: job list with filters and saved views. After #7914. |
| 31 | ⬜ [#7917](https://github.com/apiome/apiome/issues/7917) | L | JOB2.6 · ui | N | Admin console: job detail with timeline, attempts, result and log viewer. After #7914. Split before building. |
| 32 | ⬜ [#7918](https://github.com/apiome/apiome/issues/7918) | M | JOB2.7 · ui | N | Admin console: Schedules and Workers pages. After #7914. |
| 33 | ⬜ [#8004](https://github.com/apiome/apiome/issues/8004) | L | RCU.73 · ui | N | Named operator accounts with two-factor sign-in, so every admin action has a person's name on it. Split before building. It also settles whether a new sign-in can work while PostgreSQL is down (see #8196). |
| 34 | ⬜ [#7919](https://github.com/apiome/apiome/issues/7919) | M | JOB2.8 · rest | N | Operator actions on jobs, with an audit trail: retry, cancel, pause, run now. After #7914, #8004. |
| 35 | ⬜ [#7920](https://github.com/apiome/apiome/issues/7920) | S | JOB2.9 · rest | N | Job audit export and retention settings. After #7919. |
| 36 | ⬜ [#7921](https://github.com/apiome/apiome/issues/7921) | S | JOB2.10 · docs | N | Docs, help entries, fixtures and tests for the admin Jobs pages. After every ticket above in this epic. |

> **Checkpoint:** A failed job is found, read and retried from the admin console, and the audit trail names who did it.

## Epic OPR: Smaller things an operator needs

Done when the log names who made each request, an open session notices a new version, the BFF has one REST client, a load test runs every week, and the Compose stack has separate networks and limits.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 37 | ⬜ [#8150](https://github.com/apiome/apiome/issues/8150) | S | rest | Y | The log says which account and workspace made each request, so "was my data read?" can be answered after a leak. |
| 38 | ⬜ [#7876](https://github.com/apiome/apiome/issues/7876) | M | RCU.72 · ui | Y | Detect a newer deployed UI version and force a refresh when the open session is out of date. Size is an estimate. |
| 39 | ⬜ [#7845](https://github.com/apiome/apiome/issues/7845) | L | RCU.41 · ui | N | One REST client for the BFF: the service token is hand-minted in about 66 route files. Split before building. Size is an estimate. |
| 40 | ⬜ [#8137](https://github.com/apiome/apiome/issues/8137) | M | rest | Y | Weekly load test with real specifications, several users and a small database. After #8088, #8105. |
| 41 | ⬜ [#8101](https://github.com/apiome/apiome/issues/8101) | M | REL.12 · deploy | N | The production Compose stack shares one network and runs with default privileges and no limits. Moved from 1.0 on 2026-12-25. Edits the same Compose files as #8172 and #8175. **Needs you:** the firewall rules on the production host. |

> **Checkpoint:** Each of the five is done and written up in the runbook.

## Epic FLT: Faults left from 1.0

Done when the 28 findings marked *first after 1.0* in [TRIAGE_1_0.md](TRIAGE_1_0.md) are closed. Their sizes are estimates from the findings: check each when it is picked up.

### UI

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 42 | ⬜ [#7843](https://github.com/apiome/apiome/issues/7843) | M | RCU.39 · ui | Y | Proxy error handling: upstream failures become an empty list with 200, and raw error text reaches the browser. |
| 43 | ⬜ [#7837](https://github.com/apiome/apiome/issues/7837) | M | RCU.33 · ui | Y | Import pipeline: job state is never evicted, an import can finish with no paths, and each import pins a pooled connection. |
| 44 | ⬜ [#7844](https://github.com/apiome/apiome/issues/7844) | M | RCU.40 · ui | Y | No timeout or abort on calls to apiome-rest; whole lists are re-assembled in the proxy; downloads are buffered. |
| 45 | ⬜ [#7826](https://github.com/apiome/apiome/issues/7826) | M | RCU.22 · ui | Y | Rate limits key on a spoofable client address and live in unbounded in-process maps. |

### Browse

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 46 | ⬜ [#7619](https://github.com/apiome/apiome/issues/7619) | M | RCB.40 · browse | Y | Crawlability: most pages have no metadata, version content is client-only, no sitemap or robots. |

### MCP

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 47 | ⬜ [#7641](https://github.com/apiome/apiome/issues/7641) | S | RCM.10 · mcp | Y | The capability gate runs before the registry gate: arbitrary tool names go into audit rows. |
| 48 | ⬜ [#7643](https://github.com/apiome/apiome/issues/7643) | M | RCM.12 · mcp | Y | Failed key attempts are unthrottled, and "revoked" or "expired" is reported before the secret is checked. |
| 49 | ⬜ [#7652](https://github.com/apiome/apiome/issues/7652) | M | RCM.21 · mcp | Y | Database pools hand out dead connections after a restart and queue waiters without bound. |
| 50 | ⬜ [#7657](https://github.com/apiome/apiome/issues/7657) | S | RCM.26 · mcp | Y | A missing or invalid key on `tools/call` has a different error shape and is not logged. |
| 51 | ⬜ [#7659](https://github.com/apiome/apiome/issues/7659) | S | RCM.28 · mcp | Y | Settings, docs and `.env.example` disagree: 9 settings undocumented, 29 missing from the example. |

### REST

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 52 | ⬜ [#7543](https://github.com/apiome/apiome/issues/7543) | S | RCH.20 · rest | Y | `GET /v1/versions/{t}/{p}/{id}` returns 304 for a revision that has changed. |
| 53 | ⬜ [#7550](https://github.com/apiome/apiome/issues/7550) | S | RCH.27 · rest | Y | Nightly Pacts clean-up: one failing workspace blocks every workspace sorted after it. |
| 54 | ⬜ [#7555](https://github.com/apiome/apiome/issues/7555) | S | RCH.32 · rest | Y | Non-UUID ids and malformed input return 500 where 400 or 404 is right. |

### Database

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 55 | ⬜ [#7784](https://github.com/apiome/apiome/issues/7784) | S | RDB.15 · db | Y | A deleted workspace's slug makes the next sign-up with that slug fail at INSERT. |
| 56 | ⬜ [#7779](https://github.com/apiome/apiome/issues/7779) | S | RDB.10 · db | Y | Database passwords reach process arguments and the REPL history file. |
| 57 | ⬜ [#7778](https://github.com/apiome/apiome/issues/7778) | M | RDB.9 · db | Y | Migrator: scripts are ordered lexically (V1000 sorts before V101), and `status` cannot see a database ahead of the code. |
| 58 | ⬜ [#7776](https://github.com/apiome/apiome/issues/7776) | S | RDB.7 · db | Y | Deleted users keep identities that block re-registration. Read the owner decisions of 2026-12-05 in its comments first: disabled accounts keep their e-mail, deleted ones release it. |
| 59 | ⬜ [#7782](https://github.com/apiome/apiome/issues/7782) | M | RDB.13 · db | Y | There is no working delete path for workspaces, versions or users. Read the owner decisions of 2026-12-05 in its comments first: soft delete, then purge after 30 days. |
| 60 | ⬜ [#7796](https://github.com/apiome/apiome/issues/7796) | S | RDB.27 · db | Y | apiome-db image: floating base, no lockfile, root, and a newer `pg_dump` than the server. |

### Mock

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 61 | ⬜ [#7753](https://github.com/apiome/apiome/issues/7753) | S | RMK.29 · mock | Y | No CORS on data-plane responses; OPTIONS and HEAD return 405. |
| 62 | ⬜ [#7740](https://github.com/apiome/apiome/issues/7740) | S | RMK.16 · mock | Y | Accept the Apiome key as Bearer on the mock, and stop answering 401 on public mocks for other credentials. |
| 63 | ⬜ [#7760](https://github.com/apiome/apiome/issues/7760) | M | RMK.36 · mock | Y | Kafka adapter: the address check and the connection are not atomic. |
| 64 | ⬜ [#7733](https://github.com/apiome/apiome/issues/7733) | M | RMK.9 · mock | Y | Capture proxy: no response size cap, no total deadline, `Set-Cookie` relayed. |
| 65 | ⬜ [#7742](https://github.com/apiome/apiome/issues/7742) | S | RMK.18 · mock | Y | No exception handlers: several inputs become plain-text 500s. |

### CLI

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 66 | ⬜ [#7690](https://github.com/apiome/apiome/issues/7690) | S | RCC.25 · cli | Y | Bulk import reports success for incomplete batches. |
| 67 | ⬜ [#7698](https://github.com/apiome/apiome/issues/7698) | M | RCC.33 · cli | Y | Gate exit codes: some gates pass when nothing was checked. |
| 68 | ⬜ [#7700](https://github.com/apiome/apiome/issues/7700) | S | RCC.35 · cli | Y | `schema diff --exit-code` reports "identical" when anything outside paths and schemas changed. |
| 69 | ⬜ [#7719](https://github.com/apiome/apiome/issues/7719) | S | RCC.54 · cli | Y | `primitives import` without `--yes` in CI writes nothing and exits 0. |

> **Checkpoint:** No finding marked *first after 1.0* is open.

## Not in the order yet

These are part of 1.1 and have no tickets, so they can't be built from this file. Create them before this file becomes `OOE.md`.

- **Take your workspace with you:** export a workspace and restore it. [Roadmap 12](roadmaps/ROADMAP_12_TAKE_YOUR_WORKSPACE_WITH_YOU.md) is written, with 8 tickets to create (`/create-issues`).
- **An API's score through MCP:** an agent can read a score and not change it. No roadmap and no ticket.
- **The release gate for 1.1:** every release ends with one, as 1.0 does ([#8039](https://github.com/apiome/apiome/issues/8039)). No ticket. It goes last.
