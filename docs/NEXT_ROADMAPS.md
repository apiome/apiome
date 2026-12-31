# Next Roadmaps

The releases after the MVP launch, in the order they are built, from 1.0 to 2.0. Apiome is built with
[Ouroboros](https://github.com/NobuData/ouroboros-lite): `ouro list --repo apiome/apiome` reads
[`OOE.md`](OOE.md), and `ouro run` builds its tickets from the top.

**Done:** ✅ released, ⬜ not yet. A release is done when its OOE is complete and it is tagged.

## How a release is made

1. **One OOE at a time.** [`OOE.md`](OOE.md) holds one release. `/create-ooe` is refused while it has an
   open ticket. When every row is ✅ and the release is tagged, the OOE moves to `docs/finished/`
   with its roadmap, and this file marks the release ✅.
2. **The roadmap is written when the release is next, not before.** `/create-roadmap` writes
   `docs/roadmaps/ROADMAP_<NN>_RELEASE_<X_Y>.md` from the issues listed below. Most of them exist:
   reuse them, split any ticket bigger than M, and file only what is missing with `/create-issues`.
   The lists below are the starting point, not a promise: re-plan each release with what the one
   before it taught (usage, support, what was missed). A roadmap written early keeps its own number
   and joins the release's OOE.
3. **Baby steps.** A release has one theme a user can feel. A feature that is built but held back
   is turned on by itself, behind `UNRELEASED_FEATURE_IDS`, with its docs restored in the same PR
   ([PLAN_POST_LAUNCH_ENABLEMENT](PLAN_POST_LAUNCH_ENABLEMENT.md) § 0).
4. **Every release ends with a gate,** as 1.0's does ([#8039](https://github.com/apiome/apiome/issues/8039)):
   no open high-severity bug, the release's findings triaged, an end-to-end check on a clean deploy,
   release notes, the tag.
5. **Stay inside the boundary.** APIs only ([SCOPE_BOUNDARY](SCOPE_BOUNDARY.md)). A feature that
   would store, move or govern data rather than describe an interface is not planned.

**The rule behind the order:** first the code that exists has to be trustworthy (1.0), watched (1.1),
keeping the promises it already makes (1.2) and operable (1.3). Then the headline promise, *improve your
APIs and keep them that way* (1.4). Then the features that are already built and only held back, one at
a time (1.5–1.7), because they cost the least to ship. Then new depth where Apiome is ahead (trust signals, clients and contracts, security posture,
agents), and last what an enterprise buys as one package (2.0).

## The releases

| Done | Order | Release | Theme | Built from (open issues) | Why here |
| --- | --- | --- | --- | --- | --- |
| ⬜ | 01 | **1.0** | Harden what exists | [Roadmap 01](roadmaps/ROADMAP_01_RELEASE_1_0.md), in [`OOE.md`](OOE.md) now: agreements off, the job system finished, the high-severity findings, tests on every pull request, patched dependencies, security and network, Browse ready for the public, the end-to-end tests and monitoring, one quality history for everyone, the first ten minutes, MCP only reads, the release gate (141 tickets) | Nothing new until the code that shipped is trustworthy. |
| ⬜ | 02 | **1.1** | Watch it | The **Operations and Adoption dashboards**, OPS-EPIC-1 [#8171](https://github.com/apiome/apiome/issues/8171) (#8172–#8182, #8185–#8196, #8199, #8200, #8383), built like [its design](mockups/ops-dashboard/index.html), on a monitor site of their own at `/monitor` and a history of metrics kept outside Apiome's own database (26 ticketed). Nothing else: on 2026-12-30 the owner made the dashboards a release of their own, to have them sooner. One row for each: [What is in 1.1](#what-is-in-11); the order, prepared: [OOE_1_1.md](OOE_1_1.md) | It is how production is watched, and its history only starts on the day it starts collecting. It changes nothing a person using Apiome touches, and it records real import and export failures, which is what 1.2 fixes first. |
| ⬜ | 03 | **1.2** | Trust it | The eight stable formats round-trip with no known gap and are measured on real specifications, import and export faults fixed, contract testing and pacts frozen and proved end to end, SFH-EPIC-1 [#8306](https://github.com/apiome/apiome/issues/8306) (#8307–#8320) with 26 findings of the 1.0 reviews (41 ticketed). Moved from 1.1 on 2026-12-30, unchanged. One row for each: [What is in 1.2](#what-is-in-12); the order, prepared: [OOE_1_2.md](OOE_1_2.md) | "A failed import is a failed use case": import and export are what a new person meets first, and a stable format has to keep its promise before more is built on it. Contract testing and pacts are frozen, so they are finished instead of grown. |
| ⬜ | 04 | **1.3** | Operate it | 24 of the 28 findings marked *first after 1.0* in [TRIAGE_1_0.md](TRIAGE_1_0.md) (the other four are in 1.2); the jobs admin console, JOB-EPIC-2 [#7911](https://github.com/apiome/apiome/issues/7911) (#7912–#7921) with named operator accounts [#8004](https://github.com/apiome/apiome/issues/8004); one REST client for the BFF [#7845](https://github.com/apiome/apiome/issues/7845); forced refresh on a new UI version [#7876](https://github.com/apiome/apiome/issues/7876); an API's score through MCP, read-only (no ticket yet); **take your workspace with you**, export and restore, [Roadmap 12](roadmaps/ROADMAP_12_TAKE_YOUR_WORKSPACE_WITH_YOU.md) (8, written, not yet ticketed); the account and workspace of each request in the log [#8150](https://github.com/apiome/apiome/issues/8150); networks, privileges and limits for the Compose stack [#8101](https://github.com/apiome/apiome/issues/8101) (39 ticketed). Moved from 1.1 on 2026-12-30, unchanged; the weekly load test went to 1.2 with the formats. One row for each: [What is in 1.3](#what-is-in-13); the order, prepared: [OOE_1_3.md](OOE_1_3.md) | 1.0 moves all background work to a worker and a scheduler; running that in production needs operators who can see, retry and cancel jobs, with a name on every action. The BFF client removes the class of bug the UI review kept finding. |
| ⬜ | 05 | **1.4** | Quality over time | QOT-EPIC-1 [#7922](https://github.com/apiome/apiome/issues/7922) (#7924–#7931; #7923, the history itself, moved into 1.0); the seven contract-testing demo videos #7163–#7169 (15) | The headline: score an API, see what got worse, gate it in CI, get told. It needs 1.0's import fixes (#7930 is gated on them) and the job system that 1.3 makes operable, for scheduled re-checks. The videos are the launch's content. |
| ⬜ | 06 | **1.5** | How it all connects | Enable Dependency graph [#6902](https://github.com/apiome/apiome/issues/6902), then Schema registry [#6904](https://github.com/apiome/apiome/issues/6904) (2 umbrellas, split into S/M tickets) | Built and held back: the cheapest features to ship. The enablement plan's order puts these two first; each is turned on by itself. |
| ⬜ | 07 | **1.6** | Bring in what runs | Rename Connectors to API Sources [#7989](https://github.com/apiome/apiome/issues/7989); Enable API Sources [#6896](https://github.com/apiome/apiome/issues/6896), then Shadow APIs [#6900](https://github.com/apiome/apiome/issues/6900); the credential vault's core, CVT-EPIC-1 [#6130](https://github.com/apiome/apiome/issues/6130) and connectors on vault references [#6138](https://github.com/apiome/apiome/issues/6138) (~10) | API Sources hold gateway credentials, so the vault's core comes with them, not after. Shadow APIs are built from API Sources' inventories. |
| ⬜ | 08 | **1.7** | Ship as products | Enable Products [#6898](https://github.com/apiome/apiome/issues/6898): products and plans only, declared, not enforced ([APX roadmap](ROADMAP_API_PRODUCTS_AND_APPLICATION_ACCESS.md) epic 1) | The last held-back feature. Applications, keys and gateway provisioning (APX-2…4) are not in it. |
| ⬜ | 09 | **1.8** | Trust signals | QOT-EPIC-2 [#7932](https://github.com/apiome/apiome/issues/7932) (runtime drift, agent readiness, fixes as pull requests, the public trust page); Runtime Drift Governance [#5757](https://github.com/apiome/apiome/issues/5757), RDG-EPIC-1…4 (~25) | Quality over time measured the description; this measures the running API against it, and opens the fix. RDG's usage ingest is the base QOT-2.1 needs; merge the overlap when the roadmap is written. |
| ⬜ | 10 | **1.9** | Clients and contracts | SDK Breadth & Migration [#5790](https://github.com/apiome/apiome/issues/5790), SDX-EPIC-1…5; Cross-Protocol Contracts [#5727](https://github.com/apiome/apiome/issues/5727), XPC-EPIC-1…5; SDK docs [#4500](https://github.com/apiome/apiome/issues/4500); GraphQL specifications as projects (no tickets yet) (~40; take the first epic of each) | Contract testing and the hosted mock are done; this carries them to GraphQL, AsyncAPI and gRPC, and the SDKs to Java and C#. |
| ⬜ | 11 | **1.10** | Security posture and governance | API Security Posture [#5917](https://github.com/apiome/apiome/issues/5917), ASP-EPIC-1…5; Governance Maturity [#5852](https://github.com/apiome/apiome/issues/5852), GVM-EPIC-1, 2, 5; cross-format governance GOV-EPIC-3 [#4426](https://github.com/apiome/apiome/issues/4426) (~45) | An OWASP API Top 10 score, SARIF in code scanning, secret and PII scanning, waivers with an owner: what a security team asks for before it adopts a tool. |
| ⬜ | 12 | **1.11** | Agents | Agent Tool Quality [#5823](https://github.com/apiome/apiome/issues/5823), ATQ-EPIC-1…5; Agent Authorization's protocol and registry epics AAU-EPIC-4, 5 [#5713](https://github.com/apiome/apiome/issues/5713), [#5721](https://github.com/apiome/apiome/issues/5721); AGX-EPIC-3 [#4506](https://github.com/apiome/apiome/issues/4506) (~30) | The MCP surface exists; this makes the tools an API exposes good for agents, and current with the protocol. Agent readiness (QOT-2.2) is its score. |
| ⬜ | 13 | **2.0** | Enterprise | Enterprise Identity [#5660](https://github.com/apiome/apiome/issues/5660), EID-EPIC-1…5 (SSO, SCIM, audit streaming, policy, reader SSO); Agent Authorization AAU-EPIC-1…3; Portal Consumer Experience [#5887](https://github.com/apiome/apiome/issues/5887), PCX-EPIC-1…5; Browse search, BDX-EPIC-1…5; API access, APX-EPIC-2…5; the vault's external backends and lifecycle, CVT-EPIC-3…5; the admin console, HIVE-EPIC-9 [#5272](https://github.com/apiome/apiome/issues/5272) (~140, built as several roadmaps, one OOE each) | What an enterprise buys together: its own sign-in and provisioning, private portals for its consumers, applications and keys, its own secret store, an audit trail it can stream. Each piece needs the one before it (PCX-5 needs EID-5; AAU-2 needs EID-1), so 2.0 is released once they are all done. |

## What is in 1.1

The **Operations and Adoption dashboards**, and nothing else (owner, 2026-12-30: the dashboards are the next feature, wanted sooner
rather than later). The order of work is prepared in [OOE_1_1.md](OOE_1_1.md); it becomes `OOE.md` when 1.0 is tagged, and is
planned again then.

**Who can open it** (owner, 2026-12-30): only people with access to the monitor site. It is at `/monitor`, behind a password and a
screen like the admin console's, and with the decision of 2026-12-24 it has its own password and session: neither opens the
other ([#8383](https://github.com/apiome/apiome/issues/8383)). Both dashboards are behind the one password. **It is read-only** (owner, 2026-12-30): no notes and
no write access there. A note on a deploy or an incident is written from the admin console and only shown on the monitor site.

| Feature | What you get | Tickets |
| --- | --- | --- |
| **Operations and Adoption dashboards** | A second dashboard, **Adoption**, is switched to from the first: retention, depth of use and growth, in real numbers, beside the system's record. Operations is one dense page of graphs in the admin console: traffic, the view from outside, a 90-day track record, product use, jobs, database, machines and backups over time, read together. Every panel names its source, and the page says what watching costs. Built like [its design](mockups/ops-dashboard/index.html) | OPS-EPIC-1 [#8171](https://github.com/apiome/apiome/issues/8171): #8172–#8182, #8185–#8196, #8199 and #8200, listed below |

### The Operations dashboard, ticket by ticket

| Ticket | What it builds | Size | After |
| --- | --- | --- | --- |
| [#8172](https://github.com/apiome/apiome/issues/8172) | Keep a history of metrics: a private metrics database in the production stack | M | — |
| [#8173](https://github.com/apiome/apiome/issues/8173) | REST, worker and scheduler publish their metrics | M | #8172 |
| [#8174](https://github.com/apiome/apiome/issues/8174) | UI, Browse, MCP and the mock publish their metrics | M | #8172 |
| [#8175](https://github.com/apiome/apiome/issues/8175) | Collect PostgreSQL, container, disk and proxy metrics | M | #8172 |
| [#8176](https://github.com/apiome/apiome/issues/8176) | Record deploys, setting changes and backups on the timeline | S | #8172 |
| [#8383](https://github.com/apiome/apiome/issues/8383) | The monitor site: `/monitor` behind its own password | M | — |
| [#8177](https://github.com/apiome/apiome/issues/8177) | Monitor API that answers the dashboard's questions | M | #8173, #8176, #8383 |
| [#8178](https://github.com/apiome/apiome/issues/8178) | Chart kit: lines, stacks, heatmap and one shared time cursor | M | — |
| [#8179](https://github.com/apiome/apiome/issues/8179) | Operations page: service health, key figures and Traffic (**the first usable page**) | M | #8174, #8177, #8178, #8383 |
| [#8180](https://github.com/apiome/apiome/issues/8180) | Operations page: Jobs and Database | M | #8175, #8179 |
| [#8181](https://github.com/apiome/apiome/issues/8181) | Operations page: Machines and storage, and Safety net | M | #8175, #8176, #8179 |
| [#8185](https://github.com/apiome/apiome/issues/8185) | More numbers from the services: clients, imports, MCP questions, webhooks and runtime health | M | #8173, #8174 |
| [#8186](https://github.com/apiome/apiome/issues/8186) | More numbers from PostgreSQL, the containers and the machine | M | #8175 |
| [#8187](https://github.com/apiome/apiome/issues/8187) | Outside probe: is each public address reachable, and where does the time go | M | #8172 |
| [#8188](https://github.com/apiome/apiome/issues/8188) | Browser timings: page load and delay after a click, as visitors feel them | M | #8172 |
| [#8189](https://github.com/apiome/apiome/issues/8189) | Product-use counts, once an hour | M | #8172 |
| [#8190](https://github.com/apiome/apiome/issues/8190) | Alert rules over time, and a record of incidents | M | #8173, #8176 |
| [#8191](https://github.com/apiome/apiome/issues/8191) | Operations page: Seen from outside, and Track record | M | #8179, and #8187, #8188 and #8190 |
| [#8192](https://github.com/apiome/apiome/issues/8192) | Operations page: Product use | S | #8179, and #8189 |
| [#8193](https://github.com/apiome/apiome/issues/8193) | Operations page: the added panels of Traffic, Jobs and Safety net | M | #8179, #8180, #8181, and #8185 and #8190 |
| [#8194](https://github.com/apiome/apiome/issues/8194) | Operations page: the added panels of Database and Machines | M | #8180, #8181, and #8185 and #8186 |
| [#8195](https://github.com/apiome/apiome/issues/8195) | Every panel names its source, and the page shows what watching costs | S | #8179, #8175 |
| [#8196](https://github.com/apiome/apiome/issues/8196) | The Operations page keeps working when PostgreSQL cannot be reached | M | #8177, #8179 |
| [#8199](https://github.com/apiome/apiome/issues/8199) | Adoption counts: retention, depth of use, sign-ups and time to first value | M | #8189 |
| [#8200](https://github.com/apiome/apiome/issues/8200) | Adoption dashboard: a second page, switched to from Operations | M | #8179, #8191, #8192, and #8199 |
| [#8182](https://github.com/apiome/apiome/issues/8182) | Sample data, tests and docs; retire the old ops page | S | every ticket above |

The first 11 tickets build the first design (39 panels). #8185–#8196 were added on 2026-12-24, when the owner approved the extended design (67 panels) and decided that the page keeps working, and says so, when PostgreSQL can't be reached. History stays in a separate metrics database (#8172). #8199 and #8200 add the **Adoption** dashboard, with the owner's rules for it: retention first, depth of use second; a workspace is active in a week when it did something on at least two different days; real numbers only, with every percentage beside its count.

It shows a problem to someone who is looking; it sends no alerts. How production is watched is still
undecided ([#8108](https://github.com/apiome/apiome/issues/8108), closed as not planned).

## What is in 1.2

**The owner's definition** (2026-12-27, said of the release this work was then in): *"A finished 1.1 is a tested 1.0 with import
and export features approaching perfection. Contract testing and pacts should be frozen, and should be offered as fully
functional features."* On 2026-12-30 the owner moved this work to 1.2, unchanged, so that the dashboards ship first.

- **Import and export are measured on the eight stable formats.** Beta formats stay beta; a stable format is hardened, and
  improved where that is needed. The measure is the list of known round-trip gaps reaching zero (27 on 2026-12-27), and a
  pass rate on real specifications shown per format.
- **Contract testing and pacts are frozen:** nothing new is added to either. The PactFlow parity roadmap
  ([ROADMAP_PACTFLOW_PARITY.md](ROADMAP_PACTFLOW_PARITY.md)) stops where it is. Whether a later release adds to them again
  (1.9 lists contract testing for GraphQL, AsyncAPI and gRPC) is not decided.
- **1.4 and later are not planned again yet.** The rows above stand until they are; the aim is to stay competitive.

The order of work is prepared in [OOE_1_2.md](OOE_1_2.md).

| Feature | What you get | Tickets |
| --- | --- | --- |
| **Stable formats that keep their promise** | Each of the eight stable formats imports, exports and imports again with nothing lost, and shows two numbers: its known gaps and its pass rate on real specifications | SFH-EPIC-1 [#8306](https://github.com/apiome/apiome/issues/8306): #8307–#8316 |
| **Import and export that do what they say** | The same result through the wizard, the CLI and REST; an export is the file that was generated, delivered once | #8317, #8318 and 14 findings ([TRIAGE_1_0.md](TRIAGE_1_0.md#taken-into-12)) |
| **Contract testing and pacts, frozen and working** | Nothing new; every documented step proved end to end on a clean install | #8319, #8320 and 12 findings |
| **Weekly load test** | Real specifications and several users, every week | [#8137](https://github.com/apiome/apiome/issues/8137) |

## What is in 1.3

What an operator needs to run Apiome, and the faults left from 1.0. Moved from 1.1 on 2026-12-30, unchanged. The order of
work is prepared in [OOE_1_3.md](OOE_1_3.md).

| Feature | What you get | Tickets |
| --- | --- | --- |
| **Jobs admin console** | What every background job did, on which worker, with its logs; retry, cancel and pause | JOB-EPIC-2 [#7911](https://github.com/apiome/apiome/issues/7911): #7912–#7921 |
| **Named operator accounts** | Every admin action has a person's name on it, behind two-factor sign-in | [#8004](https://github.com/apiome/apiome/issues/8004) |
| **Take your workspace with you** | Export a workspace and restore it | [Roadmap 12](roadmaps/ROADMAP_12_TAKE_YOUR_WORKSPACE_WITH_YOU.md): 8, not yet ticketed |
| **An API's score through MCP** | An agent can read a score, and not change it | No ticket yet |
| **Refresh on a new version** | An open session notices a newer UI and reloads | [#7876](https://github.com/apiome/apiome/issues/7876) |
| **Who made each request** | The log names the account and workspace | [#8150](https://github.com/apiome/apiome/issues/8150) |
| **A safer Compose stack** | For people who host Apiome with Docker Compose: separate networks, fewer privileges, memory limits and pinned base images. Moved from 1.0 on 2026-12-25 | [#8101](https://github.com/apiome/apiome/issues/8101) |
| **One REST client for the BFF** | No new screen: removes a class of bug from about 66 route files | [#7845](https://github.com/apiome/apiome/issues/7845) |
| **Faults left from 1.0** | 24 of the 28 marked *first after 1.0*; the other four are built in 1.2 with import, contract testing and pacts | [TRIAGE_1_0.md](TRIAGE_1_0.md) |

## Structural work, when it is felt

These are not features. Each is pulled into a release when the pain it removes is felt, and no later
than the release named:

- **One tenant-keyed client data layer** [#7870](https://github.com/apiome/apiome/issues/7870) (about
  three weeks; split by feature area). By 2.0, before the enterprise screens are built on the old one.
- **Extract `apiome-jobs`** [#7908](https://github.com/apiome/apiome/issues/7908): only after the job
  system has run in production for a release. Not before 1.2.
- **Split the Versions page** (the second half of [#7859](https://github.com/apiome/apiome/issues/7859),
  whose bugs are fixed): `apiome-ui/src/app/ade/dashboard/versions/page.tsx` is one component of
  about 6,100 lines that owns every dialog's state. Move the lists into a `useProjectVersions`
  hook, the Compare dialog into its own component with a `useVersionCompare` hook, and replace the
  inline merge, rollback, branch, tag and fork dialogs with the ones in
  `components/ade/version-dialogs/`. Before the next feature is added to that page.
- **Import conversions on the server** (the second half of [#7873](https://github.com/apiome/apiome/issues/7873),
  whose bugs are fixed). **In 1.2 for the stable formats:** [#8317](https://github.com/apiome/apiome/issues/8317) (Swagger 2, JSON Schema) and
  [#8318](https://github.com/apiome/apiome/issues/8318) (Protobuf, GraphQL, Avro). Thrift and RAML are beta and wait. What it is: the Import wizard still converts Swagger 2, Protobuf, GraphQL, Avro, Thrift,
  RAML and JSON Schema in the browser (`apiome-ui/src/app/utils/*-converter.ts`), beside the
  apiome-rest import adapters for the same formats. Route the wizard through the adapters, as
  Postman already is (`/api/import/postman/openapi`), and delete the browser converters, so there
  is one conversion per format. Compare the adapters' output with the converters' first. Before
  another format is added to the wizard.
- **Go for the concurrency-bound planes, a spike** [#7578](https://github.com/apiome/apiome/issues/7578):
  only if 1.0's event-loop fixes leave a plane that still can't keep up.
- **Before the Git-like controls are turned on:** the change report needs a sanitiser
  [#7857](https://github.com/apiome/apiome/issues/7857), and the branch, tag and revision routes need a role check
  [#7834](https://github.com/apiome/apiome/issues/7834). Both sit behind `FEATURE_GITLIKE`, which is off: nobody can reach
  them today, and both become real the moment it is on. Whichever release turns it on builds them
  first.

## Not in a release yet

Decide these before 2.0 is planned:

- **What one import of a workflow and its APIs creates.** [Decision 1](decisions/0001-one-spec-is-one-project.md) says a
  project each; through the CLI and REST it is a library item today, and importing the same
  OpenAPI file twice there makes two projects. Settle that record's open questions first.
- **GraphQL as a project** (planned for 1.9, where contract testing reaches GraphQL). By
  [decision 1](decisions/0001-one-spec-is-one-project.md) it becomes one when Apiome can edit, version, publish, lint and
  grade it as fully as OpenAPI. Decide first who can see it, its rules and grades, and how the library
  items people already have move.
- **What isn't in Apiome yet, asked through MCP.** An agent sees the person's code; MCP tells it what
  Apiome holds; the answer is a table of each API as resolved or unresolved, and a person imports
  what they choose ([decision 2](decisions/0002-mcp-is-read-only.md)). Try it with today's tools
  (`spec.list_my_specs`) before building anything. Two things must be right first: library items and
  unpublished projects have to be visible, or they are reported as unresolved, and a match needs more
  than a name. Shadow APIs [#6900](https://github.com/apiome/apiome/issues/6900) (1.6) answers the same question from a gateway.
- **OpenAPI 4 ("Moonwalk").** Watch it; build nothing until a draft can be implemented. When one can,
  start by recognising the version and saying plainly that it isn't supported yet.
- **API Library items through MCP.** MCP tells an agent which APIs there are, where they are and what is
  in them, but it reads published projects only, so an API in any other format is missing from the answer.
- **A simpler import, in baby steps** (noted 2026-12-22). The import wizard shows a lot in a short
  time. It is good enough for 1.0; after that, simplify it or split it into more logical steps, one
  small change at a time, led by what users say. The same goes for the tabs: first explain how to use
  them, then decide whether they need to change. #7928 and #7930 (1.4) touch the same path.
- **Contract Agreements** ([CAG roadmap](ROADMAP_CONTRACT_AGREEMENTS.md), [#6966](https://github.com/apiome/apiome/issues/6966),
  ~36 open). Turned off in 1.0, kept behind `FEATURE_AGREEMENTS`. Finish them and turn them on, or
  retire them. Billing (CAG-3, CAG-8) is the largest part and the furthest from describing APIs.
- **The pre-2026 epics:** 93 `[Epic]` issues (#881–#1491, #3174–#3496) with about 355 open children,
  from the early plans (course platforms, student gamification, payments, localization, IDE
  extensions and more). Many are superseded by the roadmaps above, and some sit outside the scope
  boundary. One triage pass: close what is superseded or out of scope, and fold the rest into a
  release's roadmap when it is written.
- **Housekeeping:** 47 epics are still open with no open children (such as #6097, #3439, #2745).
  Close them.
