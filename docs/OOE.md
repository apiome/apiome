# Order of Execution: Apiome 1.1, prepared

The tickets of release **1.1**, *Watch it* ([NEXT_ROADMAPS.md](NEXT_ROADMAPS.md#what-is-in-11)), in the order they are built: the **Operations and Adoption dashboards**, and nothing else. Prepared on 2026-12-24; made the dashboards alone on 2026-12-30, while 1.0 is still being built.

**This file is not read yet.** `ouro list` and `ouro run` read [`OOE.md`](OOE.md), which holds 1.0 until it is tagged. When 1.0 is done, its OOE moves to `docs/finished/` and this file becomes `OOE.md`. Until then, build nothing from here: 1.0 is frozen and comes first. Plan it again on that day with what 1.0 taught; the order below is the starting point.

**#** is the place in the order, **Ticket** the GitHub issue (⬜ open, ✅ closed), **Size** its estimated size (XS under half a day, S about a day, M two to three days, L about a week: split an L before building it), and **Code · area** the ticket's own code (`OPS1.4` is OPS-1.4) and the package it changes. **Parallel** `Y`: it can be built beside the other `Y` tickets of its epic; `N`: it can't. The tickets it comes after are named in *What and why*.

26 tickets, all for the two dashboards (Operations and Adoption) and the monitor site they live on. One part of 1.1 has no ticket yet and is listed [at the end](#not-in-the-order-yet).

**Why the dashboards are a release of their own** (owner, 2026-12-30): they are the next feature, wanted sooner rather than later, so 1.1 is the dashboards alone and everything else that was in 1.1 moves on, unchanged: the stable formats, import, export, contract testing and pacts to **1.2** ([OOE_1_2.md](OOE_1_2.md)), and the jobs console, the operator's smaller things and the faults left from 1.0 to **1.3** ([OOE_1_3.md](OOE_1_3.md)). The dashboard is how production is watched, and its history only starts on the day it starts collecting. Its first eight tickets end in a page that can be used and shown; everything after adds to it.

## Epic OPS-A: The dashboard's first usable page

Done when the Operations page shows service health, the key figures and Traffic, drawn from a history that survives a restart.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 1 | ✅ [#8172](https://github.com/apiome/apiome/issues/8172) | M | OPS1.1 · deploy | N | Keep a history of metrics: a private metrics database in the production stack, with no published port. The owner confirmed a separate database on 2026-12-24. |
| 2 | ✅ [#8173](https://github.com/apiome/apiome/issues/8173) | M | OPS1.2 · rest | Y | REST, worker and scheduler publish their metrics: request time as a histogram, jobs, import and export failures. After #8172. |
| 3 | ✅ [#8174](https://github.com/apiome/apiome/issues/8174) | M | OPS1.3 · ui | Y | UI, Browse, MCP and the mock publish their metrics. After #8172. |
| 4 | ✅ [#8176](https://github.com/apiome/apiome/issues/8176) | S | OPS1.5 · rest | Y | Record deploys, setting changes and backups as events on the timeline. After #8172. |
| 5 | ✅ [#8178](https://github.com/apiome/apiome/issues/8178) | M | OPS1.7 · ui | Y | Chart kit: lines, stacks, heatmap and one shared time cursor. |
| 6 | ✅ [#8383](https://github.com/apiome/apiome/issues/8383) | M | OPS1.26 · ui · rest | Y | The monitor site: `/monitor` behind its own password and session, built like the admin console's and sharing nothing with it. Read-only: nothing can be changed there. A new sign-in works with PostgreSQL stopped (owner, 2026-12-30). |
| 7 | ✅ [#8177](https://github.com/apiome/apiome/issues/8177) | M | OPS1.6 · rest | N | Monitor API that answers the dashboard's questions, for the monitor site's session only; the browser never reaches the metrics database itself. After #8173, #8176, #8383. |
| 8 | ✅ [#8179](https://github.com/apiome/apiome/issues/8179) | M | OPS1.8 · ui | N | Operations page: service health, key figures and Traffic. **The first usable page**, on the monitor site. After #8174, #8177, #8178, #8383. |

> **Checkpoint:** Someone with the monitor site's password opens `/monitor` and reads real traffic over time; the admin console's password does not open it. Show it to someone before going on.

## Epic OPS-B: Jobs, database, machines and the safety net

Done when every section of the first design is on real data, and the page still works with PostgreSQL stopped.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 9 | ✅ [#8175](https://github.com/apiome/apiome/issues/8175) | M | OPS1.4 · deploy | Y | Collect PostgreSQL, container, disk and proxy metrics. After #8172. |
| 10 | ✅ [#8180](https://github.com/apiome/apiome/issues/8180) | M | OPS1.9 · ui | N | Operations page: Jobs and Database. After #8175, #8179. |
| 11 | ✅ [#8181](https://github.com/apiome/apiome/issues/8181) | M | OPS1.10 · ui | N | Operations page: Machines and storage, and Safety net. After #8175, #8176, #8179. |
| 12 | ✅ [#8196](https://github.com/apiome/apiome/issues/8196) | M | OPS1.23 · ui | N | The page keeps working when PostgreSQL cannot be reached: a "Database unreachable" banner, the last hour first, PostgreSQL panels stop at their last reading (owner decision, 2026-12-24). After #8177, #8179. |

> **Checkpoint:** Stop PostgreSQL on the test stack: the page loads for a signed-in operator, says so, and shows what led up to it.

## Epic OPS-C: The extended design

Done when every panel of [the design](mockups/ops-dashboard/index.html), on both of its dashboards, is on real data, each names its source, and the page says what watching costs.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 13 | ✅ [#8185](https://github.com/apiome/apiome/issues/8185) | M | OPS1.12 · rest | Y | More numbers from the services: requests by client, imports and webhooks by outcome, MCP questions by tool, event loop delay, REST threads busy. After #8173, #8174. |
| 14 | ✅ [#8186](https://github.com/apiome/apiome/issues/8186) | M | OPS1.13 · deploy | Y | More numbers from PostgreSQL, the containers and the machine: transactions, checkpoints, scans, statements; held back, restarts, out-of-memory kills; time spent waiting. After #8175. |
| 15 | ✅ [#8190](https://github.com/apiome/apiome/issues/8190) | M | OPS1.17 · rest | Y | Alert rules over time, and a record of incidents with what people saw, the cause and what changed. It shows; it tells nobody (#8108). After #8173, #8176. |
| 16 | ✅ [#8193](https://github.com/apiome/apiome/issues/8193) | M | OPS1.20 · ui | N | Operations page: the added panels of Traffic, Jobs and Safety net, and the buttons that jump to a section. After #8179, #8180, #8181, #8185, #8190. |
| 17 | ✅ [#8194](https://github.com/apiome/apiome/issues/8194) | M | OPS1.21 · ui | N | Operations page: the added panels of Database and Machines, with the statements and containers tables. After #8180, #8181, #8185, #8186. |
| 18 | ✅ [#8187](https://github.com/apiome/apiome/issues/8187) | M | OPS1.14 · deploy | Y | Outside probe: is each public address reachable, and where does the time go. After #8172. **Needs you:** it runs on GitHub's runners (`.github/workflows/outside-probe.yml`), which is off until production has `APIOME_PROBE_TOKEN` and the repository its two variables and its secret (runbook §4.12). |
| 19 | ✅ [#8188](https://github.com/apiome/apiome/issues/8188) | M | OPS1.15 · ui | Y | Browser timings: page load and delay after a click for 1 page view in 10, sent to Apiome only, naming nobody. After #8172. |
| 20 | ✅ [#8191](https://github.com/apiome/apiome/issues/8191) | M | OPS1.18 · ui | N | Operations page: Seen from outside, and Track record (90 days, incidents, deploys per week). After #8179, #8187, #8188, #8190. |
| 21 | ✅ [#8189](https://github.com/apiome/apiome/issues/8189) | M | OPS1.16 · rest | Y | Product-use counts once an hour: projects by format, active workspaces, quality score, sign-up steps, free workspaces by projects used. Counts only, never a name. After #8172. |
| 22 | ✅ [#8192](https://github.com/apiome/apiome/issues/8192) | S | OPS1.19 · ui | N | Operations page: Product use. After #8179, #8189. |
| 23 | ✅ [#8199](https://github.com/apiome/apiome/issues/8199) | M | OPS1.24 · rest | Y | Adoption counts: retention first, then depth of use, sign-ups and time to first value. Active is something done on at least two different days of a week. Real numbers only, with the owner's own workspaces left out. After #8189. |
| 24 | ✅ [#8200](https://github.com/apiome/apiome/issues/8200) | M | OPS1.25 · ui | N | Adoption dashboard: a second page, switched to from Operations, with the system's record beside the usage. After #8179, #8191, #8192, #8199. |
| 25 | ⬜ [#8195](https://github.com/apiome/apiome/issues/8195) | S | OPS1.22 · ui | N | Every panel names its source, and Cost of watching shows the metrics database's own processor, memory and disk against budgets. After #8179, #8175. |
| 26 | ⬜ [#8182](https://github.com/apiome/apiome/issues/8182) | S | OPS1.11 · docs | N | Sample data, tests and docs for the whole page, and retire the old ops page. After every ticket above. |

> **Checkpoint:** Operations and Adoption match the design panel for panel, on real numbers, and its last section shows measured costs in place of the design's budgets.

## Not in the order yet

These are part of 1.1 and have no tickets, so they can't be built from this file. Create them before this file becomes `OOE.md`.

- **The release gate for 1.1:** every release ends with one, as 1.0 does ([#8039](https://github.com/apiome/apiome/issues/8039)). No ticket. It goes last.
