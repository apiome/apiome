# Findings sorted for 1.0

On 2026-12-22 every open finding of the hardening reviews that was not in the [order of execution](OOE.md) got a decision, instead of waiting for the release gate ([#8039](https://github.com/apiome/apiome/issues/8039)). There were 215.

| Decision | Findings | Meaning | Label |
| --- | --- | --- | --- |
| **Fix for 1.0** | 29 | A security problem, lost data, a leak between workspaces, or a broken documented flow. In the order, as Epic 23, and #7600 in Epic 20. | `release:1.0` |
| **First after 1.0** | 28 | A real fault that has a workaround or a small reach. Built in 1.3; four of them in 1.2. | `triage:deferred` |
| **Taken into 1.2** | 22 | The faults of import, export, contract testing and pacts, moved from *After 1.0* on 2026-12-27. | `triage:deferred` |
| **After 1.0** | 135 | Speed, tidiness, tests, consistency. | `triage:deferred` |
| **Closed** | 1 | No longer true, or replaced. | |

The decisions come from each ticket's text, and the owner's comments on it. A few were checked in the code; most were not, so confirm a finding with a failing test before fixing it, as every ticket asks. A finding can be moved: change its label, and move its line here.

New findings after this date are sorted when they are filed.

## Fix for 1.0

The list is [Epic 23](OOE.md#epic-23-findings-that-cant-wait) of the order, and one finding moved here later on 2026-12-22:

- [#7600](https://github.com/apiome/apiome/issues/7600) Search paging: the pager offers pages that cannot be reached, and results repeat or go missing between pages (RCB-21) Finding an API is the first thing Apiome promises.

## First after 1.0

**UI**

- [#7843](https://github.com/apiome/apiome/issues/7843) Proxy error handling: upstream failures become an empty list with 200, the structured 409 is dropped, and raw error text reaches the browser (RCU-39)
- [#7837](https://github.com/apiome/apiome/issues/7837) Import pipeline: job state is never evicted, an import can finish with no paths, and each import pins a pooled connection (RCU-33)
- [#7844](https://github.com/apiome/apiome/issues/7844) No timeout or abort on calls to apiome-rest; whole lists are re-assembled in the proxy; downloads are buffered (RCU-40)
- [#7826](https://github.com/apiome/apiome/issues/7826) Rate limits key on a spoofable client address and live in unbounded in-process maps; SMS sends are limited per destination only (RCU-22)

**Browse**

- [#7619](https://github.com/apiome/apiome/issues/7619) Crawlability: most pages have no metadata, version content is client-only, directory rows are not links, no sitemap or robots (RCB-40)

**MCP**

- [#7641](https://github.com/apiome/apiome/issues/7641) The capability gate runs before the registry gate: arbitrary tool names go into audit rows and can poison audit batches (RCM-10)
- [#7643](https://github.com/apiome/apiome/issues/7643) Failed key attempts are unthrottled on both surfaces, and "revoked" / "expired" is reported before the secret is checked (RCM-12)
- [#7652](https://github.com/apiome/apiome/issues/7652) Database pools hand out dead connections after a restart, lose both timeouts when the URL carries `options=`, and queue waiters without bound (RCM-21)
- [#7657](https://github.com/apiome/apiome/issues/7657) A missing or invalid key on `tools/call` has a different error shape from every other method, is not logged, and two `Authorization` parsers disagree (RCM-26)
- [#7659](https://github.com/apiome/apiome/issues/7659) Settings vs docs vs `.env.example`: 9 settings undocumented, 29 missing from the example; remove the unused `APIOME_MCP_INTERNAL_SECRET` (RCM-28)

**REST**

- [#7543](https://github.com/apiome/apiome/issues/7543) `GET /v1/versions/{t}/{p}/{id}` returns 304 for a revision that has changed (RCH-20)
- [#7550](https://github.com/apiome/apiome/issues/7550) Nightly Pacts clean-up: one failing workspace blocks every workspace sorted after it, every tick (RCH-27)
- [#7555](https://github.com/apiome/apiome/issues/7555) Non-UUID ids and malformed input return 500 instead of 400 / 404 on several routes (RCH-32)

**Database**

- [#7784](https://github.com/apiome/apiome/issues/7784) Soft-delete and uniqueness disagree: a deleted workspace's slug makes the next sign-up with that slug fail at INSERT (RDB-15)
- [#7779](https://github.com/apiome/apiome/issues/7779) Database passwords reach process arguments and the REPL history file; `users … --password` is swallowed by the global option (RDB-10)
- [#7778](https://github.com/apiome/apiome/issues/7778) Migrator: scripts are ordered lexically (V1000 sorts before V101), `repair` accepts whatever is on disk, and `status` cannot see a database ahead of the code (RDB-9)
- [#7776](https://github.com/apiome/apiome/issues/7776) Deleted users keep identities that block re-registration: phone numbers always, and e-mail when deleted through the CLI (RDB-7)
- [#7782](https://github.com/apiome/apiome/issues/7782) There is no working hard-delete path: workspace and version deletes are blocked by NO ACTION foreign keys, and users who created anything can never be removed (RDB-13)
- [#7796](https://github.com/apiome/apiome/issues/7796) apiome-db image: floating base, no lockfile, root, dev dependencies, and a newer `pg_dump` than the server (RDB-27)

**Mock**

- [#7753](https://github.com/apiome/apiome/issues/7753) No CORS on data-plane responses; OPTIONS and HEAD return 405 (RMK-29)
- [#7740](https://github.com/apiome/apiome/issues/7740) Accept the Apiome key as Bearer on the mock, and stop answering 401 on public mocks for credentials that are not Apiome keys (RMK-16)
- [#7760](https://github.com/apiome/apiome/issues/7760) Kafka adapter: the address check and the connection are not atomic (DNS rebinding and advertised-broker redirection) (RMK-36)
- [#7733](https://github.com/apiome/apiome/issues/7733) Capture proxy: no response size cap, no total deadline, repeated headers collapsed and `Set-Cookie` relayed (RMK-9)
- [#7742](https://github.com/apiome/apiome/issues/7742) No exception handlers: several inputs become plain-text 500s; a forced status is not range-checked (RMK-18)

**CLI**

- [#7690](https://github.com/apiome/apiome/issues/7690) Bulk import reports success for incomplete batches (RCC-25)
- [#7698](https://github.com/apiome/apiome/issues/7698) Gate exit codes: some gates pass when nothing was checked, and verdict failures share exit 1 with "could not run" (RCC-33)
- [#7700](https://github.com/apiome/apiome/issues/7700) `schema diff --exit-code` reports "identical" when anything outside paths and `components.schemas` changed (RCC-35)
- [#7719](https://github.com/apiome/apiome/issues/7719) `primitives import` without `--yes` in CI writes nothing and exits 0 (RCC-54)

## Taken into 1.2

The owner's definition of 2026-12-27 puts import and export of the stable formats first, and freezes contract testing and pacts as fully working features. These 22 findings were *After 1.0* and are the faults of those four areas, so they are built with that work, in the epics FMT, IMP, EXP and CTP of [its prepared order](OOE_1_2.md). The work was first planned for 1.1 and moved to release 1.2 on 2026-12-30, when 1.1 became the dashboards alone, with the tickets of [#8306](https://github.com/apiome/apiome/issues/8306). Speed and tidiness findings in the same areas stay below.

**Import**

- [#7840](https://github.com/apiome/apiome/issues/7840) Version-label and project-slug checks in the import path ignore soft-deleted rows that still hold the unique key (RCU-36)
- [#7689](https://github.com/apiome/apiome/issues/7689) `import json-schema`, `import json-schema-type` and single-file `import arazzo` are stubs that hide working server adapters (RCC-24)
- [#7691](https://github.com/apiome/apiome/issues/7691) Job waits (import, export, MCP discovery, deliveries): one transient error aborts, the job id is never printed, nothing is cancelled on timeout or Ctrl-C (RCC-26)
- [#7677](https://github.com/apiome/apiome/issues/7677) Local files named by untrusted inputs are read and uploaded: `schema test --suite` manifests, symlinks in bulk imports; gzip bodies inflate without bound (RCC-12)

**Export**

- [#7546](https://github.com/apiome/apiome/issues/7546) Releasing a halted auto-export is check-then-act: concurrent releases deliver twice, and a late worker can overwrite a reaped run (RCH-23)
- [#7851](https://github.com/apiome/apiome/issues/7851) Studio "Download .zip" rebuilds the archive from decoded text instead of serving the generated artifact (RCU-47)
- [#7850](https://github.com/apiome/apiome/issues/7850) Job polling: the export tracker never stops, overlapping polls can regress a finished job, and seven poll loops have seven policies (RCU-46)
- [#7706](https://github.com/apiome/apiome/issues/7706) Output files are written non-atomically and overwritten silently; `--out` guesses file-or-directory; bundles are unpacked over existing directories (RCC-41)
- [#7649](https://github.com/apiome/apiome/issues/7649) `spec.get_openapi` omits project metadata, so the document does not match the REST export (RCM-18)
- [#7653](https://github.com/apiome/apiome/issues/7653) `version.export` waits as long as common client timeouts, so the job id is lost (RCM-22)
- [#7605](https://github.com/apiome/apiome/issues/7605) Export, SDK and contract-check clients read `Content-Disposition` and `Retry-After`, which REST's CORS does not expose (RCB-26)
- [#7714](https://github.com/apiome/apiome/issues/7714) The generated CLI reference omits the generic `export <format>` and `import <format>` commands and lists exit codes twice (RCC-49)

**Contract testing**

- [#7720](https://github.com/apiome/apiome/issues/7720) `compat` / `diff` / pre-flight gates: `--format json` prints text, a typo exits with the "gate failed" code, unknown verdicts are handled four ways, and `--fail-on` passes with no lint verdict (RCC-55)
- [#7744](https://github.com/apiome/apiome/issues/7744) `apiome-mock attest` records "verified" for an empty or unrelated conformance report (RMK-20)

**Pacts**

- [#7534](https://github.com/apiome/apiome/issues/7534) Pact Broker host-alias base URL is built from the raw `Host` header and flows into webhook payloads and commit-status links (RCH-11)
- [#7694](https://github.com/apiome/apiome/issues/7694) `apiome pact`: every command ignores the root `--timeout`, and `--tenant` is silently overridden by `PACT_BROKER_BASE_URL` (RCC-29)
- [#7695](https://github.com/apiome/apiome/issues/7695) `pact publish` across several consumers is not atomic and reports nothing about the part that succeeded (RCC-30)
- [#7696](https://github.com/apiome/apiome/issues/7696) `pact migrate --follow` never copies changes to records it already imported, and one transient error ends a pass or the follower (RCC-31)
- [#7697](https://github.com/apiome/apiome/issues/7697) pact-broker CLI compatibility gaps that change CI behaviour (RCC-32)
- [#7702](https://github.com/apiome/apiome/issues/7702) `mock run` and `pact record`: the child is killed 0.25 s after Ctrl-C, SIGTERM is not forwarded, and exit codes are lost (RCC-37)
- [#7743](https://github.com/apiome/apiome/issues/7743) A capture URL for a consumer with a non-Latin-1 name returns 500 on every call (RMK-19)
- [#7745](https://github.com/apiome/apiome/issues/7745) Cache correctness: a cancelled loader fails every waiter, a NOTIFY mid-compile leaves a stale pact stub, and validation merges the `$ref` root into the schema (RMK-21)

## After 1.0

### UI (32)

- [#7810](https://github.com/apiome/apiome/issues/7810) Workspace slug availability ignores soft-deleted workspaces, and the admin console does not validate slugs (RCU-6)
- [#7813](https://github.com/apiome/apiome/issues/7813) Operator and tenant-administration actions done by direct SQL leave no audit trail (RCU-9)
- [#7814](https://github.com/apiome/apiome/issues/7814) Multi-statement admin writes run without a transaction, and the create-workspace wizard reports success when steps failed (RCU-10)
- [#7815](https://github.com/apiome/apiome/issues/7815) Workspace API-key actions also act on agent keys and skip the soft-delete rules (RCU-11)
- [#7816](https://github.com/apiome/apiome/issues/7816) Tenants page loads every administered workspace's member list up front; admin console lists rescan whole tables (RCU-12)
- [#7817](https://github.com/apiome/apiome/issues/7817) Move workspace, member and user administration SQL behind apiome-rest (RCU-13)
- [#7818](https://github.com/apiome/apiome/issues/7818) Several server modules use the build-time REST base URL; the admin-session gate is written six ways; dead admin code (RCU-14)
- [#7821](https://github.com/apiome/apiome/issues/7821) apiome-ui image: floating base, no lockfile, `--legacy-peer-deps` (RCU-17)
- [#7829](https://github.com/apiome/apiome/issues/7829) GitHub proxy routes send any linked account's token to GitHub and build the URL from raw input; admin SSO proxy accepts `..` (RCU-25)
- [#7830](https://github.com/apiome/apiome/issues/7830) Every authenticated request runs the membership query, some three times; the provider configuration is rebuilt and hashed on every auth request (RCU-26)
- [#7831](https://github.com/apiome/apiome/issues/7831) Dead and duplicated auth plumbing (RCU-27)
- [#7834](https://github.com/apiome/apiome/issues/7834) Branch, tag and revision routes write SQL with no role check (RCU-30)
- [#7845](https://github.com/apiome/apiome/issues/7845) One REST client for the BFF: the service token is hand-minted in ~66 route files, the base URL is resolved three ways, and tenant resolution is duplicated (RCU-41)
- [#7846](https://github.com/apiome/apiome/issues/7846) `lib/db/helper.ts`: dead functions with no tenant scoping, and SQL writes that duplicate apiome-rest (RCU-42)
- [#7847](https://github.com/apiome/apiome/issues/7847) MCP catalog shows "empty" when the read fails, and the failed read wipes the "changed since last view" marks (RCU-43)
- [#7848](https://github.com/apiome/apiome/issues/7848) "Print / Save as PDF" on the MCP Insight report can never work (RCU-44)
- [#7849](https://github.com/apiome/apiome/issues/7849) List loaders do not discard stale responses; the repository file filter's debounce does nothing (RCU-45)
- [#7852](https://github.com/apiome/apiome/issues/7852) Repository screens ship unwired controls with developer-facing text and an invented per-format breakdown (RCU-48)
- [#7853](https://github.com/apiome/apiome/issues/7853) Write controls on the MCP, repositories, connectors and export screens are not role-gated (RCU-49)
- [#7855](https://github.com/apiome/apiome/issues/7855) Catalog list: the whole catalog is fetched, then the whole quality-history store is re-parsed once per item (RCU-51)
- [#7856](https://github.com/apiome/apiome/issues/7856) Smaller defects on the catalog and test-bench screens (RCU-52)
- [#7857](https://github.com/apiome/apiome/issues/7857) Stored XSS: the change report renders tenant-authored HTML with `rehype-raw` and no sanitiser (RCU-53)
- [#7861](https://github.com/apiome/apiome/issues/7861) Versions and Projects pages: every state change re-renders 6,141 lines; Compare runs on the main thread; every project is rendered (RCU-57)
- [#7862](https://github.com/apiome/apiome/issues/7862) CSV exports are quoted with `JSON.stringify` and unguarded against formulas; smaller defects on the versions screens (RCU-58)
- [#7863](https://github.com/apiome/apiome/issues/7863) About 15,000 lines under `utils/`, `version-dialogs/` and the old import dialog have no production importer; fetch and error handling is written many ways (RCU-59)
- [#7867](https://github.com/apiome/apiome/issues/7867) Shared table and drawer defects: bulk actions count rows they will not touch, drawers lose focus on close, row clicks fire on text selection (RCU-63)
- [#7868](https://github.com/apiome/apiome/issues/7868) Every signed-in page renders only after a client session fetch and four serial server-action reads (RCU-64)
- [#7869](https://github.com/apiome/apiome/issues/7869) `globals.css` is a 1.33 MB, 53,566-line render-blocking stylesheet on every route, including sign-in (RCU-65)
- [#7870](https://github.com/apiome/apiome/issues/7870) One tenant-keyed client data layer instead of about 30 hand-written API wrappers and effect loads (RCU-66)
- [#7875](https://github.com/apiome/apiome/issues/7875) Import helpers: whole document re-uploaded per preview page, spec viewer re-serialised on every render, URL import fetches from the browser (RCU-71)
- [#7876](https://github.com/apiome/apiome/issues/7876) Detect a newer deployed UI version and force a refresh when the open session is out of date (RCU-72)
- [#8004](https://github.com/apiome/apiome/issues/8004) Admin console: named operator accounts with two-factor sign-in, so admin actions have an actor (RCU-73)

### Browse (21)

- [#7594](https://github.com/apiome/apiome/issues/7594) Dark theme flashes: the `.dark` class is applied only after hydration (RCB-15)
- [#7595](https://github.com/apiome/apiome/issues/7595) "Latest" means three different orders: the summary table, the version lists, and REST disagree (RCB-16)
- [#7597](https://github.com/apiome/apiome/issues/7597) Compare page pushes a duplicate history entry, drops `focus`, and re-renders on the server on every load (RCB-18)
- [#7604](https://github.com/apiome/apiome/issues/7604) Try It auth and snippets: cookie apiKey schemes can never be sent, header overwrite is case-sensitive, query placeholders are percent-encoded (RCB-25)
- [#7606](https://github.com/apiome/apiome/issues/7606) Changelog feed and page: control characters break the RSS, severity is matched three ways, feed ETag ignores renderer changes (RCB-27)
- [#7607](https://github.com/apiome/apiome/issues/7607) Small UI bugs: snippet tabs refetch per keystroke, stale date filters, mobile drawer, key handler, smooth scroll, out-of-range MCP page (RCB-28)
- [#7611](https://github.com/apiome/apiome/issues/7611) Spec overview and outline re-derive and re-render everything per keystroke, unvirtualised; operations with two tags get duplicate ids (RCB-32)
- [#7612](https://github.com/apiome/apiome/issues/7612) Compare runs `diffLines` on the main thread and renders every line (RCB-33)
- [#7613](https://github.com/apiome/apiome/issues/7613) DataTable declares components inside render and defeats its own memos (RCB-34)
- [#7614](https://github.com/apiome/apiome/issues/7614) Catalog search: every "All"-tab query expands every changelog payload in scope; snippets and version menus are computed for rows that are never shown (RCB-35)
- [#7616](https://github.com/apiome/apiome/issues/7616) Changelog page recomputes its filter lists from up to 500 payloads on every view (RCB-37)
- [#7617](https://github.com/apiome/apiome/issues/7617) Home and organization pages ship unbounded lists into client props (RCB-38)
- [#7618](https://github.com/apiome/apiome/issues/7618) Small performance items: Monaco schema leak, graph relayout on theme change, per-member badge requests, uncached MCP analytics, sequential loads (RCB-39)
- [#7622](https://github.com/apiome/apiome/issues/7622) Local Docker tooling for Browse is broken or tests nothing: wrong build context, mismatched ports, wrong env lists (RCB-43)
- [#7624](https://github.com/apiome/apiome/issues/7624) Unlayered `globals.css` rules override Tailwind utilities on headings and on every focused element (RCB-45)
- [#7625](https://github.com/apiome/apiome/issues/7625) Dark-mode gaps in code surfaces: compare diff, Code view and Try It editors stay light (RCB-46)
- [#7626](https://github.com/apiome/apiome/issues/7626) Tabs, dialogs, toggles and tables use several different ARIA and keyboard patterns (RCB-47)
- [#7627](https://github.com/apiome/apiome/issues/7627) URL building and REST error handling are done several ways: slug / version encoding, REST base joins, filename parsing, problem details (RCB-48)
- [#7628](https://github.com/apiome/apiome/issues/7628) Duplicated helpers and components that have drifted (RCB-49)
- [#7629](https://github.com/apiome/apiome/issues/7629) Environment documentation drift: `.env.example` states the database precedence backwards; README, compose and roadmap disagree with the code (RCB-50)
- [#7630](https://github.com/apiome/apiome/issues/7630) Test gaps, and tests that pin wrong behaviour (RCB-51)

### MCP (13)

- [#7644](https://github.com/apiome/apiome/issues/7644) Agent results: upstream text is spliced into Apiome-voiced `message` / `hint`; redaction misses split and re-encoded secrets; the method rail ignores `_method` (RCM-13)
- [#7647](https://github.com/apiome/apiome/issues/7647) Agent proxy: request-side failures and client cancellations are reported and audited as `internal_error` (RCM-16)
- [#7648](https://github.com/apiome/apiome/issues/7648) The compiled-toolset cache never notices a changed version source (RCM-17)
- [#7650](https://github.com/apiome/apiome/issues/7650) Wire semantic search to Ollama: embedding writer in apiome-rest and query embedding for `spec.search_semantic` (RCM-19)
- [#7651](https://github.com/apiome/apiome/issues/7651) Agent results: binary responses are returned as replacement-character text; JSON success bodies are sent twice (RCM-20)
- [#7654](https://github.com/apiome/apiome/issues/7654) Spec document generation, size counting and YAML dump run synchronously on the event loop, with no single-flight; `spec.get_openapi` sends the document twice (RCM-23)
- [#7655](https://github.com/apiome/apiome/issues/7655) Agent runtime: no single-flight on toolset compile, the whole canonical model is retained, and validators and tool lists are rebuilt per call (RCM-24)
- [#7656](https://github.com/apiome/apiome/issues/7656) Small performance items: a new httpx client per REST-backed tool call, unbounded per-spec index tools, tag-histogram stampede, high-cardinality metric labels (RCM-25)
- [#7658](https://github.com/apiome/apiome/issues/7658) Tool surface conventions differ between tool families: names, paging envelopes, limits, cursors, annotations, descriptions (RCM-27)
- [#7660](https://github.com/apiome/apiome/issues/7660) README, policy docs and code comments contradict the code (RCM-29)
- [#7661](https://github.com/apiome/apiome/issues/7661) `request_id` and `tool_name` are promised on every log line but never bound per request (RCM-30)
- [#7663](https://github.com/apiome/apiome/issues/7663) `uv sync --frozen` hides a stale lockfile; base images float; `run.sh` does not `exec` (RCM-32)
- [#7664](https://github.com/apiome/apiome/issues/7664) Test gaps, and tests that cannot catch the behaviours found in this review (RCM-33)

### REST (17)

- [#7551](https://github.com/apiome/apiome/issues/7551) Check-then-insert races: tenant cap in `provision_first_tenant`, and forked hash chains in the access / auth audit logs (RCH-28)
- [#7553](https://github.com/apiome/apiome/issues/7553) Document-object GC can delete bytes a concurrent writer just deduplicated onto (RCH-30)
- [#7554](https://github.com/apiome/apiome/issues/7554) `rateLimitPerMinute` on mock provisioning has no upper bound (RCH-31)
- [#7556](https://github.com/apiome/apiome/issues/7556) A project whose slug is `conversions` cannot be fetched by slug (RCH-33)
- [#7557](https://github.com/apiome/apiome/issues/7557) Usage-ingest spec-index cache is mutated from several worker threads without a lock (RCH-34)
- [#7558](https://github.com/apiome/apiome/issues/7558) Conflict and early-return paths leave the thread's connection idle in transaction (RCH-35)
- [#7559](https://github.com/apiome/apiome/issues/7559) Two-factor self-reset guard compares UUID strings case-sensitively (RCH-36)
- [#7561](https://github.com/apiome/apiome/issues/7561) `site_url` on the public `agents.json` / `llms.txt` is reflected into a publicly cacheable manifest (RCH-38)
- [#7566](https://github.com/apiome/apiome/issues/7566) Blocking DB / render calls inside `async def` handlers (overlays, comments, Confluent compatibility, MCP catalog, probes, catalog upload) — and a lint rule to stop new ones (RCH-43)
- [#7568](https://github.com/apiome/apiome/issues/7568) Public Browse versions list recomputes change-report aggregates for up to 2,000 versions to return one page (RCH-45)
- [#7569](https://github.com/apiome/apiome/issues/7569) Anonymous MCP registry listing recomputes trust posture for up to 100 servers per request, on the event loop (RCH-46)
- [#7570](https://github.com/apiome/apiome/issues/7570) Pact `for-verification` (and six other callers) read a provider's entire publication history, unbounded (RCH-47)
- [#7571](https://github.com/apiome/apiome/issues/7571) Anonymous pact badge endpoints sort every publication of a pacticipant, once per bound pacticipant (RCH-48)
- [#7574](https://github.com/apiome/apiome/issues/7574) Small N+1s: type-namespace `resolve` (which also writes under a view permission), MCP SBOM fingerprints, agent invocation export (RCH-51)
- [#7575](https://github.com/apiome/apiome/issues/7575) `asyncio.to_thread` work shares one small default executor with ~25 sweeps, and its threads keep a database connection for the life of the process (RCH-52)
- [#7576](https://github.com/apiome/apiome/issues/7576) Per-request overhead: two `BaseHTTPMiddleware` layers on every request; header and identity work that can be done once (RCH-53)
- [#7578](https://github.com/apiome/apiome/issues/7578) Spike: port the concurrency-bound planes of apiome-rest to Go (assessment and staged plan) (RCH-55)

### Database (13)

- [#7783](https://github.com/apiome/apiome/issues/7783) Unique indexes with nullable columns do not enforce what they appear to: duplicate top-level property names in a class (RDB-14)
- [#7786](https://github.com/apiome/apiome/issues/7786) Summary maintenance races: the MCP project listing loses updates, document object counts can strand objects, publish counts can freeze mid-transaction, guard triggers do not lock what they check (RDB-17)
- [#7788](https://github.com/apiome/apiome/issues/7788) Every service connects as the owning superuser: no roles, grants or row-level security anywhere in the schema (RDB-19)
- [#7789](https://github.com/apiome/apiome/issues/7789) Migration safety conventions: one script takes ACCESS EXCLUSIVE on ~80 hot tables while building 100 indexes; CHECK constraints are re-added with full-table scans (RDB-20)
- [#7790](https://github.com/apiome/apiome/issues/7790) `versions` is the hottest and widest table: one UPDATE writes the row twice, serialises it to JSONB four times, and maintains 25 indexes (RDB-21)
- [#7791](https://github.com/apiome/apiome/issues/7791) Content-stamp "statement" triggers run once per parent row under cascades, with dynamic SQL and catalog lookups each time (RDB-22)
- [#7793](https://github.com/apiome/apiome/issues/7793) plan-check cannot see a fifth of its queries, `known` entries are permanent exemptions, and nothing gates a pull request on plans (RDB-24)
- [#7794](https://github.com/apiome/apiome/issues/7794) Baseline the 490 migrations and test the upgrade path (RDB-25)
- [#7798](https://github.com/apiome/apiome/issues/7798) Schema conventions that have drifted: id defaults, `updated_at` ownership, timestamp types, status columns, id columns stored as text, dead functions (RDB-29)
- [#7800](https://github.com/apiome/apiome/issues/7800) `pact_stub_notify` sends a NOTIFY for every pact write of every tenant, whether or not a stub exists (RDB-31)
- [#7801](https://github.com/apiome/apiome/issues/7801) Agreements: each usage report re-sums the day's whole access log under the agreement's row lock; the consent sweep rescans every grant that ever expired (RDB-32)
- [#7802](https://github.com/apiome/apiome/issues/7802) A project touch rewrites every listed revision, and the project / revision triggers can deadlock each other (RDB-33)
- [#7803](https://github.com/apiome/apiome/issues/7803) Conventions that changed inside the RC10 migrations: `users` FK indexes, tenant-crossing references, sequence and id styles (RDB-34)

### Mock (17)

- [#7737](https://github.com/apiome/apiome/issues/7737) Low-severity leaks and header handling: disabled-vs-missing oracle, CR/LF in `X-Mock-Stub-Reason`, unvalidated header names (RMK-13)
- [#7739](https://github.com/apiome/apiome/issues/7739) The Postgres session store returns 500 where the memory store succeeds, and a Unicode-digit id crashes both (RMK-15)
- [#7741](https://github.com/apiome/apiome/issues/7741) Spec constructs that break mocking: path parameters not matching `\w+`, duplicate or adjacent templates, ECMA-only `pattern`s (RMK-17)
- [#7748](https://github.com/apiome/apiome/issues/7748) Spec cache: one NOTIFY for any version discards every in-flight load, and failed or empty loads are never cached (RMK-24)
- [#7749](https://github.com/apiome/apiome/issues/7749) Session stores: the memory store scans every session per operation under a lock; the Postgres store serialises all session creation on one row (RMK-25)
- [#7750](https://github.com/apiome/apiome/issues/7750) Per-request work that belongs at compile time: routing scans, CRUD resource tables, default bodies, capture redaction (RMK-26)
- [#7751](https://github.com/apiome/apiome/issues/7751) Memory and Postgres session stores behave differently, and the contract test cannot see it (RMK-27)
- [#7752](https://github.com/apiome/apiome/issues/7752) Hosted `serve` logs uvicorn's text access lines — including private capture URL tokens — while portable logs JSON; stable conditions warn on every request (RMK-28)
- [#7754](https://github.com/apiome/apiome/issues/7754) Parity compares a header that does not exist; docstrings promise guarantees the code does not provide; three `$ref` resolvers have drifted (RMK-30)
- [#7757](https://github.com/apiome/apiome/issues/7757) gRPC mock: the route ignores the service name, build failures answer OK with an empty message, reflection never describes mocked services, recursive and well-known types fail (RMK-33)
- [#7761](https://github.com/apiome/apiome/issues/7761) Serverless adapters mistranslate real provider traffic: Azure cookies, ALB query encoding, stage prefixes, non-Latin-1 headers, app exceptions, base64 size (RMK-37)
- [#7762](https://github.com/apiome/apiome/issues/7762) mock-action `conformance: "true"` and `apiome-mock conformance --base-url` can only pass against the packaged petstore bundle (RMK-38)
- [#7763](https://github.com/apiome/apiome/issues/7763) gRPC and GraphQL rebuild per call what belongs on the compiled spec; failed GraphQL schemas are recompiled on every (unthrottled) request (RMK-39)
- [#7764](https://github.com/apiome/apiome/issues/7764) The mock ships and imports the whole apiome-rest service: extract the shared mock engine modules (RMK-40)
- [#7765](https://github.com/apiome/apiome/issues/7765) `__version__` is 0.24.0 while `pyproject.toml`, `package.json` and `uv.lock` say 0.26.2 (RMK-41)
- [#7767](https://github.com/apiome/apiome/issues/7767) Settings vs README vs `.env.example` vs Dockerfile vs CLI: about 28 undocumented settings, gRPC unreachable in the image, protocols missing from the README (RMK-43)
- [#7768](https://github.com/apiome/apiome/issues/7768) The conformance corpus and the tests cannot see most of the defects in this review (RMK-44)

### CLI (22)

- [#7678](https://github.com/apiome/apiome/issues/7678) Control characters from servers and third-party MCP tools are printed raw to the terminal and written into JUnit XML (RCC-13)
- [#7679](https://github.com/apiome/apiome/issues/7679) Secrets on the command line are refused on principle in some commands and required in others (RCC-14)
- [#7692](https://github.com/apiome/apiome/issues/7692) Usage errors exit 1 instead of 2, `--verbose` never shows a traceback, and malformed inputs surface as a generic `Error:` (RCC-27)
- [#7693](https://github.com/apiome/apiome/issues/7693) Prompts and status lines are written to stdout, corrupting piped and `--json` output (RCC-28)
- [#7699](https://github.com/apiome/apiome/issues/7699) `apiome mcp`: `key capabilities set --tool` silently drops the tools in `inherit` mode; `--output` is validated after the mutation; a failed credential PUT leaves an orphan endpoint (RCC-34)
- [#7701](https://github.com/apiome/apiome/issues/7701) `lint suggest` loses suggestions and shows wrong snippets for ordinary JSON files (RCC-36)
- [#7703](https://github.com/apiome/apiome/issues/7703) `repository refresh --path` sees only the first page; `connectors sync` uses the 30 s timeout for a synchronous sync; `catalog refresh set` resets fields the user did not pass (RCC-38)
- [#7704](https://github.com/apiome/apiome/issues/7704) `usage upload` is neither idempotent nor resumable (RCC-39)
- [#7705](https://github.com/apiome/apiome/issues/7705) Path segments and query strings are built without encoding in a dozen places (RCC-40)
- [#7707](https://github.com/apiome/apiome/issues/7707) Small defects: device-login polling, dead stubs that cannot be reached, `types` round trips (RCC-42)
- [#7708](https://github.com/apiome/apiome/issues/7708) A new `httpx.Client` — a new TCP + TLS handshake — for every request, and no retry policy (RCC-43)
- [#7709](https://github.com/apiome/apiome/issues/7709) All command modules and their heavy dependencies are imported for `apiome --version` and `--help` (RCC-44)
- [#7710](https://github.com/apiome/apiome/issues/7710) N+1 request loops: paths and operations, project export, schema suites, delivery profiles (RCC-45)
- [#7711](https://github.com/apiome/apiome/issues/7711) Local processing costs: the OpenAPI preparation copies and walks the document ~25 times; quadratic readers; whole-tree scans (RCC-46)
- [#7713](https://github.com/apiome/apiome/issues/7713) Flag and output conventions differ per command: machine output, destination files, confirmations, `--timeout`, `--tenant`, `--option` (RCC-48)
- [#7715](https://github.com/apiome/apiome/issues/7715) Test gaps, and tests that hide the defects found in this review (RCC-50)
- [#7716](https://github.com/apiome/apiome/issues/7716) Rich markup is parsed in every table cell: bracketed text vanishes and `[/…]` crashes the command (RCC-51)
- [#7717](https://github.com/apiome/apiome/issues/7717) Human tables read fields REST does not return, so columns are blank; the tests feed invented payloads (RCC-52)
- [#7718](https://github.com/apiome/apiome/issues/7718) `paths list --method / --tag` and `operations show --method / --tag` filter nothing; other flags are accepted and ignored (RCC-53)
- [#7721](https://github.com/apiome/apiome/issues/7721) `properties`: the in-use guard on delete is client-only, `update --from-file` skips the breaking-change gate, and examples are coerced by JSON syntax (RCC-56)
- [#7722](https://github.com/apiome/apiome/issues/7722) `versions` and neighbours: invisible tag-copy failures on fork, unpublish-before-precondition on delete, public-by-default publish, replace-all writes without confirmation (RCC-57)
- [#7723](https://github.com/apiome/apiome/issues/7723) README examples that cannot work, and commands missing from the README and AGENTS.md (RCC-58)

Two of them must be fixed before a held-back feature is turned on: [#7857](https://github.com/apiome/apiome/issues/7857) and [#7834](https://github.com/apiome/apiome/issues/7834), with `FEATURE_GITLIKE` (see [NEXT_ROADMAPS](NEXT_ROADMAPS.md)).

## Closed

- [#6565](https://github.com/apiome/apiome/issues/6565): done in the code: every writer uses the shared cookie domain, with tests.
- [#7577](https://github.com/apiome/apiome/issues/7577): superseded by the job system (#7898): #7901, #7902 and #7903 are closed.
