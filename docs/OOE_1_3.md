# Order of Execution: Apiome 1.3, prepared

The tickets of release **1.3**, *Operate it* ([NEXT_ROADMAPS.md](NEXT_ROADMAPS.md#what-is-in-13)), in the order they are built: the jobs console and operators with names, the smaller things an operator needs, and the faults left from 1.0. Prepared on 2026-12-24 as part of 1.1, and moved here unchanged on 2026-12-30, when 1.1 became the dashboards alone.

**This file is not read yet.** `ouro list` and `ouro run` read [`OOE.md`](OOE.md). This file becomes `OOE.md` when 1.2 is tagged and its OOE has moved to `docs/finished/`. Until then, build nothing from here. Plan it again on that day; the order below is the starting point.

**#** is the place in the order, **Ticket** the GitHub issue (⬜ open, ✅ closed), **Size** its estimated size (XS under half a day, S about a day, M two to three days, L about a week: split an L before building it), and **Code · area** the ticket's own code (`OPS1.4` is OPS-1.4) and the package it changes. **Parallel** `Y`: it can be built beside the other `Y` tickets of its epic; `N`: it can't. The tickets it comes after are named in *What and why*.

39 tickets: 11 for the jobs console and operator accounts, 4 smaller ones and 24 faults left from 1.0. Three parts of 1.3 have no tickets yet and are listed [at the end](#not-in-the-order-yet).

## Epic JOB: The jobs console, and operators with names

Done when an operator can see what every background job did, act on it, and have their name on the action.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 1 | ⬜ [#7912](https://github.com/apiome/apiome/issues/7912) | M | JOB2.1 · db | Y | Record what every job did: attempts, events and captured logs. |
| 2 | ⬜ [#7913](https://github.com/apiome/apiome/issues/7913) | M | JOB2.2 · db | Y | Worker and scheduler registry: who is running, on what version, doing what. |
| 3 | ⬜ [#7914](https://github.com/apiome/apiome/issues/7914) | M | JOB2.3 · rest | N | Admin API for jobs: list, detail, attempts, events, logs, schedules and workers. After #7912, #7913. |
| 4 | ⬜ [#7915](https://github.com/apiome/apiome/issues/7915) | M | JOB2.4 · ui | N | Admin console: Jobs overview page. After #7914. |
| 5 | ⬜ [#7916](https://github.com/apiome/apiome/issues/7916) | M | JOB2.5 · ui | N | Admin console: job list with filters and saved views. After #7914. |
| 6 | ⬜ [#7917](https://github.com/apiome/apiome/issues/7917) | L | JOB2.6 · ui | N | Admin console: job detail with timeline, attempts, result and log viewer. After #7914. Split before building. |
| 7 | ⬜ [#7918](https://github.com/apiome/apiome/issues/7918) | M | JOB2.7 · ui | N | Admin console: Schedules and Workers pages. After #7914. |
| 8 | ⬜ [#8004](https://github.com/apiome/apiome/issues/8004) | L | RCU.73 · ui | N | Named operator accounts with two-factor sign-in, so every admin action has a person's name on it. Split before building. It also settles whether a new sign-in can work while PostgreSQL is down (see #8196). |
| 9 | ⬜ [#7919](https://github.com/apiome/apiome/issues/7919) | M | JOB2.8 · rest | N | Operator actions on jobs, with an audit trail: retry, cancel, pause, run now. After #7914, #8004. |
| 10 | ⬜ [#7920](https://github.com/apiome/apiome/issues/7920) | S | JOB2.9 · rest | N | Job audit export and retention settings. After #7919. |
| 11 | ⬜ [#7921](https://github.com/apiome/apiome/issues/7921) | S | JOB2.10 · docs | N | Docs, help entries, fixtures and tests for the admin Jobs pages. After every ticket above in this epic. |

> **Checkpoint:** A failed job is found, read and retried from the admin console, and the audit trail names who did it.

## Epic OPR: Smaller things an operator needs

Done when the log names who made each request, an open session notices a new version, the BFF has one REST client, and the Compose stack has separate networks and limits. The weekly load test is in release 1.2 ([OOE_1_2.md](OOE_1_2.md), Epic FMT): the pass rate on real specifications runs beside it.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 12 | ⬜ [#8150](https://github.com/apiome/apiome/issues/8150) | S | rest | Y | The log says which account and workspace made each request, so "was my data read?" can be answered after a leak. |
| 13 | ⬜ [#7876](https://github.com/apiome/apiome/issues/7876) | M | RCU.72 · ui | Y | Detect a newer deployed UI version and force a refresh when the open session is out of date. Size is an estimate. |
| 14 | ⬜ [#7845](https://github.com/apiome/apiome/issues/7845) | L | RCU.41 · ui | N | One REST client for the BFF: the service token is hand-minted in about 66 route files. Split before building. Size is an estimate. |
| 15 | ⬜ [#8101](https://github.com/apiome/apiome/issues/8101) | M | REL.12 · deploy | N | The production Compose stack shares one network and runs with default privileges and no limits. Moved from 1.0 on 2026-12-25. Edits the same Compose files as #8172 and #8175. **Needs you:** the firewall rules on the production host. |

> **Checkpoint:** Each of the four is done and written up in the runbook.

## Epic FLT: Faults left from 1.0

Done when the findings marked *first after 1.0* in [TRIAGE_1_0.md](TRIAGE_1_0.md) are closed. There are 28: these 24, and four built in release 1.2 with the work they belong to (#7837, #7690, #7698, #7550). Their sizes are estimates from the findings: check each when it is picked up.

### UI

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 16 | ⬜ [#7843](https://github.com/apiome/apiome/issues/7843) | M | RCU.39 · ui | Y | Proxy error handling: upstream failures become an empty list with 200, and raw error text reaches the browser. |
| 17 | ⬜ [#7844](https://github.com/apiome/apiome/issues/7844) | M | RCU.40 · ui | Y | No timeout or abort on calls to apiome-rest; whole lists are re-assembled in the proxy; downloads are buffered. |
| 18 | ⬜ [#7826](https://github.com/apiome/apiome/issues/7826) | M | RCU.22 · ui | Y | Rate limits key on a spoofable client address and live in unbounded in-process maps. |

### Browse

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 19 | ⬜ [#7619](https://github.com/apiome/apiome/issues/7619) | M | RCB.40 · browse | Y | Crawlability: most pages have no metadata, version content is client-only, no sitemap or robots. |

### MCP

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 20 | ⬜ [#7641](https://github.com/apiome/apiome/issues/7641) | S | RCM.10 · mcp | Y | The capability gate runs before the registry gate: arbitrary tool names go into audit rows. |
| 21 | ⬜ [#7643](https://github.com/apiome/apiome/issues/7643) | M | RCM.12 · mcp | Y | Failed key attempts are unthrottled, and "revoked" or "expired" is reported before the secret is checked. |
| 22 | ⬜ [#7652](https://github.com/apiome/apiome/issues/7652) | M | RCM.21 · mcp | Y | Database pools hand out dead connections after a restart and queue waiters without bound. |
| 23 | ⬜ [#7657](https://github.com/apiome/apiome/issues/7657) | S | RCM.26 · mcp | Y | A missing or invalid key on `tools/call` has a different error shape and is not logged. |
| 24 | ⬜ [#7659](https://github.com/apiome/apiome/issues/7659) | S | RCM.28 · mcp | Y | Settings, docs and `.env.example` disagree: 9 settings undocumented, 29 missing from the example. |

### REST

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 25 | ⬜ [#7543](https://github.com/apiome/apiome/issues/7543) | S | RCH.20 · rest | Y | `GET /v1/versions/{t}/{p}/{id}` returns 304 for a revision that has changed. |
| 26 | ⬜ [#7555](https://github.com/apiome/apiome/issues/7555) | S | RCH.32 · rest | Y | Non-UUID ids and malformed input return 500 where 400 or 404 is right. |

### Database

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 27 | ✅ [#7784](https://github.com/apiome/apiome/issues/7784) | S | RDB.15 · db | Y | A deleted workspace's slug makes the next sign-up with that slug fail at INSERT. |
| 28 | ⬜ [#7779](https://github.com/apiome/apiome/issues/7779) | S | RDB.10 · db | Y | Database passwords reach process arguments and the REPL history file. |
| 29 | ⬜ [#7778](https://github.com/apiome/apiome/issues/7778) | M | RDB.9 · db | Y | Migrator: scripts are ordered lexically (V1000 sorts before V101), and `status` cannot see a database ahead of the code. |
| 30 | ✅ [#7776](https://github.com/apiome/apiome/issues/7776) | S | RDB.7 · db | Y | Deleted users keep identities that block re-registration. Read the owner decisions of 2026-12-05 in its comments first: disabled accounts keep their e-mail, deleted ones release it. |
| 31 | ✅ [#7782](https://github.com/apiome/apiome/issues/7782) | M | RDB.13 · db | Y | There is no working delete path for workspaces, versions or users. Read the owner decisions of 2026-12-05 in its comments first: soft delete, then purge after 30 days. |
| 32 | ⬜ [#7796](https://github.com/apiome/apiome/issues/7796) | S | RDB.27 · db | Y | apiome-db image: floating base, no lockfile, root, and a newer `pg_dump` than the server. |

### Mock

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 33 | ⬜ [#7753](https://github.com/apiome/apiome/issues/7753) | S | RMK.29 · mock | Y | No CORS on data-plane responses; OPTIONS and HEAD return 405. |
| 34 | ⬜ [#7740](https://github.com/apiome/apiome/issues/7740) | S | RMK.16 · mock | Y | Accept the Apiome key as Bearer on the mock, and stop answering 401 on public mocks for other credentials. |
| 35 | ⬜ [#7760](https://github.com/apiome/apiome/issues/7760) | M | RMK.36 · mock | Y | Kafka adapter: the address check and the connection are not atomic. |
| 36 | ⬜ [#7733](https://github.com/apiome/apiome/issues/7733) | M | RMK.9 · mock | Y | Capture proxy: no response size cap, no total deadline, `Set-Cookie` relayed. |
| 37 | ⬜ [#7742](https://github.com/apiome/apiome/issues/7742) | S | RMK.18 · mock | Y | No exception handlers: several inputs become plain-text 500s. |

### CLI

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 38 | ⬜ [#7700](https://github.com/apiome/apiome/issues/7700) | S | RCC.35 · cli | Y | `schema diff --exit-code` reports "identical" when anything outside paths and schemas changed. |
| 39 | ⬜ [#7719](https://github.com/apiome/apiome/issues/7719) | S | RCC.54 · cli | Y | `primitives import` without `--yes` in CI writes nothing and exits 0. |

> **Checkpoint:** No finding marked *first after 1.0* is open.

## Not in the order yet

These are part of 1.3 and have no tickets, so they can't be built from this file. Create them before this file becomes `OOE.md`.

- **Take your workspace with you:** export a workspace and restore it. [Roadmap 12](roadmaps/ROADMAP_12_TAKE_YOUR_WORKSPACE_WITH_YOU.md) is written, with 8 tickets to create (`/create-issues`).
- **An API's score through MCP:** an agent can read a score and not change it. No roadmap and no ticket.
- **The release gate for 1.3:** every release ends with one, as 1.0 does ([#8039](https://github.com/apiome/apiome/issues/8039)). No ticket. It goes last.
