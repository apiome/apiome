---
title: "Browse published specs"
description: "Find and read published versions, public or behind an API key."
sidebar_position: 4
tags: [browse, publish]
---

Browse is the read surface for **published** versions. Public versions are reachable without
authentication; private versions require an in-scope API key. A fresh tenant always has at least one
browsable spec — the seeded, published `petstore-sample` project.

People who read an organization's APIs can **sign in** to its Browse portal with an email link — click
**Sign in** on the **Reader access** chip of the organization's page. A reader needs no workspace seat
and no API key; see [Portal readers](./portal-readers.mdx). Signed-in readers see public versions for
now; private versions for readers are coming next.

---

## In the UI

- Open [Published](./published.mdx) at `/ade/dashboard/published` to see your tenant's published versions.
- The dedicated `apiome-browse` app renders the API Library and each spec's rendered OpenAPI, and
  searches across every published public specification (see [Search the public API Library](#search-the-public-api-library)).

## How current the directory is {#how-current-the-directory-is}

The browse app's top bar counts the **organizations**, **projects** and **versions** in the public
directory, and its home page lists organizations, **Recently published** versions, a rail of
projects and **New organizations**.

Every visitor gets the same copy of a page, which is renewed about once a minute. So after you publish a
version:

- its own page and [search](#search-the-public-api-library) show it at once;
- its project's and your organization's page show it within a minute or two, and never later than 6 minutes;
- the home page's lists and the counts in the top bar can take 2 minutes longer.

If you opened the version's address before you published it, *Not found* can stay for as long as the
project's page takes. Reload after a minute.

The same applies when you unpublish or delete: search drops the item at once, and its page can stay up for
as long as 6 minutes. Whoever runs your Apiome can take it down sooner, and a CDN in front of the site can
add to these times; see
[How long a public page is cached](../admin/operating-apiome.mdx#how-long-a-public-page-is-cached).
The REST API's `GET /v1/browse/tenants` is refreshed every 2 minutes and says so in its `Cache-Control`
header.

## API products {#api-products}

An organization's page lists its [API products](/reference/rest/api-products) under **Products** — bundles of
APIs you can request access to. Only products made visible on the **Portal** and **Published** (or
**Deprecated**) appear.

1. **Open the organization's page** (for example `/tenant/acme-corp`) and **click a product card**
   under **Products**. The product page is `/tenant/<org>/products/<product>`, and you need not sign
   in to read it.
2. **What's included** lists the product's APIs. **Click an API** to open the version page it
   resolves to.
3. **Plans** shows one card per plan: how you authenticate (for example *API key in the `X-Api-Key`
   header*), the limits (*100 requests / minute*), whether a person approves your request, the key
   lifetime, pricing and terms.
4. To ask for a plan, **click "Sign in to request access"** on its card, sign in with the emailed
   link, and you return to the product. Signed in, the card shows **Request access**; it stays
   disabled until requests from the portal open, so contact the API team in the meantime.

A screenshot and the rules for what the page shows are in
[API products › On the portal](/reference/rest/api-products).

## What a card tells you {#what-a-card-tells-you}

Every project card, the project and version page headers, and each **Project** search result carry
a *facts line* about the latest published version, so you can judge an API before you open it:

```text
42 operations · 18 schemas · Grade B · Mock · SDK · OpenAPI 3.1 · updated 3d ago
```

| Fact | What it means | Shown when |
|---|---|---|
| **42 operations** | The operations (method + path) in the version | The version has at least one |
| **18 schemas** | The schemas (models) in the version | The version has at least one |
| **Grade B** | The quality grade, A (best) to F, from [Lint and quality](../build/lint-and-quality.md). Hover it to see the score out of 100 | The version has been scored |
| **Mock** | A public mock server answers this version; see [Mock and try out](./mock-try-out.mdx) | Its mock is switched on |
| **SDK** | The version page offers **Get SDK**: a client kit and code snippets to download | The owner turned on **Public SDK access** in **Export studio** › **SDK & branding**, for the workspace or for this project |
| **OpenAPI 3.1** | The format the version was imported from | The format was recorded |
| **updated 3d ago** | When the version was published | Always |

A fact that does not apply is left out, not shown as *0* or *No*. Surfaces that already say a fact
another way skip it. On the version page, for example, the **Mock available** badge, **Published**
and **Format** already appear in the header.

### Dates and numbers

Browse writes dates and numbers the same way for every visitor, whatever their browser's language
or timezone: dates as `Dec 5, 2026` (the day in UTC) and counts with commas (`1,234`). Relative
times such as *updated 3d ago* refresh every minute while the page is open. Your choices of **Grid**
or **Table** on an organization page and of page and spec themes are kept in this browser and apply
as soon as the page has loaded.

### Sort by size or grade

- **Home** — the project rail has three orders: **Most versions** (*Most active projects*), **Most
  operations** (*Largest APIs*) and **Best grade** (*Best graded APIs*). The choice is kept in the
  URL (`/?projects=operations`, `/?projects=grade`), so you can share it.
- **Organization page** — **Sort** above the project list offers **Name**, **Recently updated**,
  **Most operations** and **Best grade**, in both the grid and the table. The table also has
  **Operations** and **Grade** columns; click a header to sort by it.

**Best grade** puts A before F, and the higher score first within a grade. Projects that have not
been scored come last.

## Report an API {#report-an-api}

Is a password or key visible in a public API, is it somebody else's, or is it offensive? **Click “Report this API”** in the
header of the project or version page. It opens an e-mail to the people who run the site, with the page's address filled
in. Say what is wrong and send it. Do not copy a leaked secret into the e-mail.

No link? The site's operator has not [set an address](../admin/reports-and-erasure.mdx#set-the-address).

## The API changelog

Each project has a **Changelog** page (`/tenant/<org>/<project>/changelog`) that lists the classified
changes of every published version, newest first and breaking first, with **Severity**, **Path
group** and **Since version** filters and a Markdown copy. Open it with **Changelog** next to the
project's **Version history**, or **See the whole changelog →** on a version's **Changes** tab. See
[API changelog](./api-changelog.mdx).

## Search the public API Library

The browse app's **Search** page (`/search`) searches the normalized model of every published public
version, not only names and descriptions: organizations, API products on the portal, projects,
version notes, tags, operations, parameters, request bodies, responses, schemas, schema properties
and the entries of each version's classified changelog. Private and unpublished versions, and
products that are not on the portal, never appear.

Your words are matched against what each of those is *called* and how it is *described*: names,
slugs, paths, operation ids, summaries, descriptions, notes, media types and changelog entries. The
raw JSON stored behind a schema, a property, a parameter or an example is not searched, so a word
that appears only inside a schema's JSON (an `enum` value, a nested field of an inline schema) does
not match. Search for the schema or property by its name instead.

### Where to start a search

| From | How |
|---|---|
| Any page | Press <kbd>⌘</kbd><kbd>K</kbd> (<kbd>Ctrl</kbd><kbd>K</kbd>) or <kbd>/</kbd>, or click the search field in the top bar. A palette suggests matches as you type; <kbd>↑</kbd><kbd>↓</kbd> move, <kbd>↵</kbd> opens, and the first row runs the full search. See [What the palette suggests](#what-the-palette-suggests). |
| Home | The hero search box, the **Try** examples, and the **Browse by** tiles — each tile is a search with a filter already applied. |
| `/search` | The search box, the operator chips under it, and the **Browse everything** tiles. |

### What the palette suggests {#what-the-palette-suggests}

The palette answers on every keystroke, so it looks only at **names**:

| It suggests | Matched on |
|---|---|
| Organizations, API products, projects | Name or slug |
| Operations | Path, summary or operation id |
| Schemas | Name |
| Schema properties | Name |

It does not look at descriptions or notes, and it does not suggest tags, parameters, request
bodies, responses, version notes or changelog entries. **Press <kbd>↵</kbd> on the first row**
(**Search the API Library for "…"**) to run the full search, which covers all of them.

- **A name typed exactly comes first.** `Pet` puts the schema called *Pet* ahead of *PetStore* and
  *CarpetOrder*.
- **Counts ending in `+` are lower bounds.** The palette reads up to 40 matches of each kind, so
  **All operations matching "order"** may show `40+`, and the first row shows the total as
  *name matches* with a `+` when any kind reached that limit. Open the row to see them all, with
  exact counts.
- **A common word shows the newest.** For a word that appears in thousands of names, the palette
  shows matches from the most recently published versions, plus a sample of the rest. The full
  search lists every match.
- **One or two letters** suggest organizations, API products and projects by name, and operations,
  schemas and properties from the most recently published versions. Type a third letter to search
  every name.
- **Filters work here too.** `org:acme order` suggests only from *acme*, and `type:schema`
  suggests only schemas. A `severity:`
  filter applies to changelog entries only, so the palette suggests nothing for it: run the search.

Like the results page, the palette covers each project's most recently published version.

If a search takes longer than the site allows, or the site cannot reach its database, the page says
**This search did not finish.** **Click "Try again"**, or narrow the search with another word or a
filter such as `org:`, `project:` or `type:`. The palette then says **Suggestions are not available
right now.** Neither shows an empty result unless nothing matches.

**Too many searches** means that your network address sent more searches in a minute than the site allows
(120, unless whoever runs it changed that). Wait a moment and search again. The palette waits by itself.

### Query language

Words, phrases and filters go in one box. Every word must match; filters narrow further.

| Write | To get |
|---|---|
| `create order` | Items mentioning both words |
| `"payment intent"` | Items containing that phrase |
| `orders -deprecated` | Items about orders that do not mention *deprecated* |
| `type:operation` | Only one kind — `organization`, `product`, `project`, `version`, `tag`, `operation`, `parameter`, `request_body`, `response`, `schema`, `property`, `change` (aliases such as `endpoint`, `model` and `changelog` work) |
| `type:product` | Only [API products](#api-products) on the portal. A `project:`, `version:`, `format:`, `paradigm:`, `tag:`, `after:` or `before:` filter leaves products out, because those describe versions |
| `type:change` | Only changelog entries — one result per classified change (its summary, JSON Pointer and severity) |
| `severity:breaking` | Changelog entries of that severity — `breaking`, `non-breaking` (or `warning`) and `docs-only` (or `info`). Narrows the results to changelog entries |
| `method:POST` | Operations with that HTTP method |
| `path:/orders` | Operations and their parameters, bodies and responses on paths containing `/orders` |
| `org:acme` · `project:payments` | Published by that organization, or in that project (slug or name) |
| `version:2.1` | In versions whose label contains `2.1` |
| `format:openapi` · `paradigm:rest` | Versions imported from that format or paradigm (the same vocabulary as the directory facets) |
| `tag:stable` | Versions carrying that tag |
| `after:2026-01` · `before:2026-07` | Published on or after, or before, a date (`YYYY`, `YYYY-MM` or `YYYY-MM-DD`) |

Repeating a filter ORs its values (`method:GET method:POST`). An unknown `key:value` is searched as
plain text; an unknown severity (`severity:catastrophic`) is ignored.

An import records the version's format and paradigm. Versions that existed before Apiome recorded
them were tagged once, so the `format:` and `paradigm:` filters find them too:

| Older version | Format | Paradigm |
|---|---|---|
| Its source was kept when it was imported | The imported format (`openapi-3.1`, `swagger-2.0`, `asyncapi-3`, …) | That format's paradigm |
| An Arazzo file imported from a repository | `arazzo` | `rest` |
| Any other version (built in the designer, the `petstore-sample` project, older OpenAPI imports) | `openapi` | `rest` |

### Results page

- **Scope tabs** — *All*, *Operations*, *Schemas*, *Projects & orgs* and *MCP servers* (the public
  MCP library, searched with the same words). Each API tab shows its count; **MCP servers** shows
  its count once you open it. A count ending in **+** means a kind of result has more than 1,000
  matches: narrow the search to see the rest.
- **Filters rail** — latest versions only or every published version, kind, HTTP method, change
  severity, organization, paradigm, format and published-date range, with counts for the current
  results.
  Active filters show as removable chips above the tabs, whether they came from the rail or were
  typed as operators.
- **Results** — grouped by kind or flat; sorted by relevance, newest, oldest or name; 25 a page,
  up to 40 pages. When a search finds more, a line under the pager says so: narrow the search to see the rest.
  Operation results show the method and path; operations and schemas open the version page at that
  item. Change results show the severity pill and the entry's JSON Pointer, and open the version's
  **Changes** tab. The matched words are highlighted.
- **Top projects** — where the matches concentrate, with a link to each project.
- **Keyboard** — <kbd>/</kbd> focuses the box, <kbd>j</kbd>/<kbd>k</kbd> (or the arrows) move
  through the results, <kbd>↵</kbd> opens the selected one, <kbd>c</kbd> ticks or unticks it for
  [compare](#compare-from-search).
- **Share** — the URL carries the whole search (`q`, `scope`, `type`, `org`, `method`, `format`,
  `paradigm`, `severity`, `after`, `before`, `sort`, `all`, `page`), so **Copy link** gives a colleague the same
  view.

By default a search covers each project's most recently published version. Choose **All published**
in the rail (or add `all=1` to the URL) to include older versions; the same item then appears once
per version.

### Compare from search {#compare-from-search}

With **All published** on, the same operation shows once per version. Two controls on **Version**,
**Operation** and **Schema** results turn that into a diff or a jump.

**Compare two versions:**

1. **Choose All published** in the **Versions** section of the rail, and search for the operation
   or schema (for example `method:POST path:/orders`).
2. **Tick Compare** on two results of the same project in different versions — or move to a result
   with <kbd>j</kbd>/<kbd>k</kbd> and press <kbd>c</kbd>. A bar under the results lists the two picks.
3. **Click "▸ Compare v1.0.0 → v2.0.0"** in the bar. The project's compare page opens at those
   versions (`/tenant/<org>/<project>/compare?v1=…&v2=…`), older version first.

The bar keeps your picks while you page or change filters, so the two sides can come from different
searches. It refuses, with a message, a result of a **different project**, a **second result from
the same version**, and a **third** pick. Remove a pick with its **×**, or **Clear** both.

**Switch version from a result:** the version chip on a result (for example **v2.0.0 ⌄**) opens a
menu of the project's other published versions. Each entry opens that version **at the same
operation or schema** when it exists there; an entry marked *not in this version* opens the version
page instead. The menu lists the newest 20 versions. When the project has more, **click "Show all
versions"** at the end of the menu to load the rest.

To diff versions from a terminal or CI, see [Compare published versions](./compare-published-versions.md).

### Search changelogs {#search-changelogs}

Every published version's classified changelog (the list on its **Changes** tab) is searchable, so
a question such as *which APIs removed a field called `status` this year?* is one query:

```text
severity:breaking status after:2026
```

1. Type the query in the search box and press <kbd>↵</kbd>. Each result is one changelog entry,
   with its severity pill, summary and JSON Pointer.
2. To cover older versions too, choose **All published** in the **Versions** section of the rail.
3. Narrow or widen with the **Severity** checkboxes in the rail (or `severity:` in the box).
4. Click a result to open that version's **Changes** tab.

Breaking entries rank first, then non-breaking, then docs-only; within a severity, the better text
match comes first. A version that has no classified changelog yet (a first publication, or one still
being classified) adds no results.

### Find inside a version {#find-inside-a-version}

A version page has its own find box above the specification, for when you have landed on a large
spec and want one operation or schema in it. It searches the spec already open in your browser, so
it answers as you type.

1. **Open a version page** (for example `/tenant/acme-corp/petstore-sample/1.0.0`) on its
   **Specification** tab.
2. **Press <kbd>/</kbd>** or **click the Find in this version box**, and type a query — for example
   `method:DELETE pets`.
3. The **Contents** outline in the sidebar and the **Overview** list only the matching operations
   and schemas, with your words highlighted. The box shows the count (`1 of 42`) and the outline
   reads **Contents (1 of 42)**.
4. **Press <kbd>↵</kbd>** to jump to the next match (<kbd>⇧</kbd><kbd>↵</kbd> for the previous
   one); the jump wraps around. **Press <kbd>Esc</kbd>** or **click Clear find** (×) to show the whole
   version again.

The box reads the same query language as the API Library search:

| Write | To find |
|---|---|
| `pets` | Operations and schemas that mention the word in their path, summary, description, operationId, tags, parameter names or response codes — or, for a schema, its name, title, description or property names |
| `"create a pet"` | The words together, in this order |
| `pet -remove` | Items about pets that do not mention *remove* |
| `method:DELETE` | Operations with that HTTP method |
| `path:{petId}` | Operations whose path contains the text |
| `type:schema` | One kind — `operation` or `schema` (aliases such as `endpoint` and `model` work), or `workflow` on the Arazzo view |

API Library-only filters (`org:`, `project:`, `version:`, …) are ignored here, because everything on the
page is already in that organization, project and version.

When nothing matches, the page says *Nothing in this version matches …* with a **Clear search**
button. The find narrows the **Overview** only; the **Code** and **Visual** views always show the
whole document.

**Share a narrowed page.** The query is kept in the URL as `?find=`, so copying the address gives a
colleague the same narrowed page. A link can carry both the query and an item, such as
`/tenant/acme-corp/petstore-sample/1.0.0?find=method%3ADELETE%20pets#op-delete-pets-petid`, and the
page opens already narrowed and scrolled to that operation.

### Search MCP servers, including the MCP Registry {#search-mcp-servers}

**Browse to `/mcp/search`** in the browse app (the **MCP Library** link in the navbar, then the
search box) to search the tools, resources and prompts of every published public MCP server. Results
are sorted by relevance while you search; choose **Top graded** under **Sort** to lead with the
best-graded servers.

To add servers from the [MCP Registry](https://registry.modelcontextprotocol.io), **tick Include MCP
Registry** next to **Sort**. The page then searches the registry for servers whose names match your
words and lists them after the API Library results:

- **Provenance badges.** Each result is labelled **API Library** (a server published in Apiome) or
  **MCP Registry** (a server listed only in the registry). A registry server that is no longer active
  also shows its status, such as **deprecated**. Registry results show the server name
  (`io.github.acme/weather`), its host, version and transport, and open the server's website when it
  has one.
- **No duplicates.** A registry server that is already published in the API Library is shown once, as the
  API Library result, with an **In MCP Registry** badge. A server counts as the same when its registry
  name matches the one it was imported with, or when one of its remote URLs is the published
  server's URL (ignoring credentials, the query string and a trailing `/`). The note above the results
  says how many registry servers there are and how many were already in the API Library.
- **When the registry is down.** The API Library results still show. The note says the registry could
  not be reached.
- **Share.** The toggle is carried in the URL as `registry=1`.

Operators point the browse app at another registry with `MCP_REGISTRY_SEARCH_URL`, or set it to an
empty value to turn registry search off. Workspaces can run the same federated search over the REST
API — see [Search MCP servers with the registry](../bring-in/mcp-servers.mdx#search-your-api-library-and-the-registry-together).

## Try It {#try-it}

On a public version, every operation has **Try It**: it sends a real request to the API and shows the
response. You need no account.

1. **Open a version page** (for example `/tenant/acme-corp/petstore/1.0.0`) and **click "Try It"** on an
   operation.
2. Under **Server**, **pick where to send it**: the version's mock (`mock: …`, when its mock is on) or one
   of the servers its specification declares.
3. **Fill in the parameters**, the headers and the body, then **click "Send"**.

Requests to another host go through the browse site's relay, because a browser cannot call most APIs
from another site. The relay forwards only to the version's mock and its declared servers, and never
to private or internal addresses. Nothing you type is stored.

**Custom URL.** Where whoever runs your Apiome allows it, **Server** also offers **Custom URL…**: type
the address and **tick "I trust this host"** before sending. It is off unless switched on
(`BROWSE_TRY_IT_CUSTOM_HOSTS=on`; see
[Try It relay limits](../admin/operating-apiome.mdx#try-it-relay-limits)). A version with no mock and no
declared servers then has nowhere to send, and the panel says so.

**Limits.** The relay forwards up to 30 requests a minute from one network address and 300 a minute
to one API, from all readers together. Over a limit, or while the relay is busy, the panel shows **Too
many requests**; wait a moment and **click "Send"** again. **Generate sample** has a limit of its own, 60 a
minute from one address. The panel works for two hours after the page
loaded: after that, **reload the page** to send again.

## Check a payload {#check-a-payload}

On a public version, every operation has **Check a payload**. It tells you whether a request, a
response or both fit the published spec. You need no account, nothing is sent to the API itself, and
nothing you type is stored.

1. **Open a version page** (for example `/tenant/acme-corp/petstore/1.0.0`) and **click "Check
   a payload"** on an operation.
2. Under **Request**, **type the path or URL** (`/pets/1`), and the headers and body if there are any.
   Headers go one per line, as `Name: value`. Leave the side empty to check a response only.
3. Under **Response (optional)**, **type the "Status"** (`200`), and the headers and body.
4. **Click "Check"**.

<Screenshot id="browse-check-a-payload" alt="Check a payload open on an operation of the Payments API: request and response fields, and the Check button" />

The result reads like the one on the workspace's [Check a payload](contracts/check-a-payload.mdx) page:
**Passed**, **Failed** or **Not checked**, then each finding under its part of the exchange, with
**Spec expects** beside **You sent**.

To share an operation with its panel open, add `-check` to its link:
`/tenant/acme-corp/petstore/1.0.0#op-get-pets-petid-check`. The payload is never part of the
link.

### Against a schema {#check-a-payload-schema}

A payload with no request or response around it, such as an event or a stored document, is checked against one
of the version's schemas:

1. **Click "Check a payload"** beside **Schemas**. On an operation's panel, pick **A schema** under **Against**.
2. **Choose a schema**, for example `Pet`.
3. **Type the "Payload (JSON)"**: `{"id": "one"}`.
4. **Click "Check"**.

The result names the schema and lists the findings under **Payload**. A version with no operations has the
button beside **Schemas** too. A version that is not an OpenAPI document answers that its schemas cannot be
checked here. To share a page with this panel open, add `#schemas-check` to its link.

### What it does not do

- It checks **one** exchange or payload at a time. For batches, HAR files, ignore rules and saved contracts, use
  [Contracts](contracts/contracts-overview.mdx) in a workspace.
- **Private** and **unpublished** versions cannot be checked here, and neither can operations marked
  `x-private`.
- It uses the **balanced** profile and the provider's reading, without the workspace's ignore rules.

### Limits {#check-limits}

| Limit | Default | Setting on apiome-rest |
|---|---|---|
| Checks per network address | 10 a minute | `APIOME_CONTRACTS_PUBLIC_CHECK_RATE_LIMIT_PER_MINUTE` |
| Checks per project, all readers together | 120 a minute | `APIOME_CONTRACTS_PUBLIC_CHECK_PROJECT_RATE_LIMIT_PER_MINUTE` |
| Size of the payload | 256 KiB | `APIOME_CONTRACTS_PUBLIC_CHECK_MAX_BYTES` |
| Validation time | 2 seconds | `APIOME_CONTRACTS_PUBLIC_CHECK_TIME_BUDGET_SECONDS` |

Over a limit, the panel says so, and for the first two how long to wait. The address is the one
that connects to apiome-rest, so behind a reverse proxy that hides it, all readers share one budget:
pass the client address through to apiome-rest, or raise the first limit.

### Turn it off for a project {#turn-off-check-a-payload}

It is on by default. To turn it off, **open the project's menu** (**⋯**) on
[Projects](../build/projects.mdx), **click "Edit project"**, **switch off "Check a payload on published
pages"** and **click "Save changes"**. The button disappears from the project's published pages, and the
API route answers `403`. Over REST, send `{"publicPayloadCheck": false}` to
`PUT /v1/projects/{tenant}/{project_id}`.

## Agent manifests: agents.json and llms.txt {#agent-manifests}

Each organization's page in the browse app has two files for agents and crawlers, linked under the
header as **For agents: `agents.json` · `llms.txt`**:

| File | URL in the browse app | What it is |
|---|---|---|
| `agents.json` | `/tenant/{tenant_slug}/agents.json` | A site manifest in the [agents.txt](https://agents-txt.com) `agents.json` shape |
| `llms.txt` | `/tenant/{tenant_slug}/llms.txt` | A Markdown index in the [llms.txt](https://llmstxt.org) shape |

Both list the organization's **published, public** projects only — never a private or draft
version, even when you are signed in. Each project appears once, at its latest published version:

- **Every project** links to that version's page in the browse app, with its paradigm, format and
  version. In `agents.json` they are under `x-apiome-apis`; in `llms.txt`, under `## APIs`.
- **An agent** — a project imported from an A2A Agent Card, an MCP server manifest or an ACP agent
  manifest — is also listed at the address its own source declares, so an agent following the file
  reaches the agent itself:

  | Imported from | Listed under | Address |
  |---|---|---|
  | A2A Agent Card | `a2a` | The card at the agent's well-known address, `https://<agent host>/.well-known/agent-card.json` |
  | MCP server manifest | `mcp` | The server's URL (a server that only runs locally, over stdio, has none) |
  | ACP agent manifest | `acp` | The ACP server's URL |

  In `llms.txt` they are under `## Agents`. An agent whose source names no web address is listed by
  its version page only.

`llms.txt` also links the matching `agents.json` under `## Optional`. Both files can be imported
back as an [Agentic-web site manifest](../bring-in/agents-manifest-import.md). Clients may reuse
them for five minutes.

The links start with the browse app's `BROWSE_PUBLIC_URL`
([setting](../admin/operating-apiome.mdx#browse-site-public-address)).

The browse app builds both files with the REST API, from its server rather than your browser. If the
API's public address is not reachable from that server (inside a container network, for example), set
`APIOME_REST_INTERNAL_BASE_URL` on the browse app to the address that is, such as
`http://rest:8000/v1`.

Next to them, **xRegistry** links the organization's read-only
[xRegistry](./serve-an-xregistry.md): the same public projects as schemas and CloudEvents message
definitions, for xRegistry tools.

## Interactive Swagger UI for a published spec

Every published version has its own hosted Swagger UI:

```
GET /v1/swagger/{tenant_slug}/{project_slug}/{version_slug}
```

Open that URL in a browser (e.g. `http://localhost:8000/v1/swagger/acme-corp/petstore-sample/1.0.0`)
to get a fully interactive API reference for that spec. This is distinct from `/docs`, which
documents the Apiome REST API itself — see [API reference](../reference/api-reference.md).

## With the REST API

```http
GET /v1/browse/tenants/{tenant_slug}/projects                              # public projects
GET /v1/browse/tenants/{tenant_slug}/projects/{project_slug}/versions      # published versions
GET /v1/browse/tenants/{tenant_slug}/projects/{project_slug}/changelog.md  # the changelog as Markdown
GET /v1/browse/tenants/{tenant_slug}/agents.json?site_url=…                # the agents.json
GET /v1/browse/tenants/{tenant_slug}/llms.txt?site_url=…                   # the llms.txt
```

`site_url` is the browse app's address (for example `https://browse.apiome.dev`), which the links in
the two manifests start with. Without it, the server's `APIOME_PUBLIC_BROWSE_URL` setting is used;
without either, the links start at `/tenant/…`. A `site_url` that is not an `http`/`https` address,
or has a query, is refused with `422`; an unknown organization is `404`.

These browse routes serve public content without authentication.

### Check a payload over REST {#check-with-rest}

```bash
curl -X POST http://localhost:8000/v1/browse/tenants/acme-corp/projects/petstore/versions/1.0.0/check \
  -H 'Content-Type: application/json' \
  -d '{"exchange": {"operation": {"method": "GET", "path": "/pets/{petId}"},
       "response": {"status": 200, "body": {"contentType": "application/json", "json": {"id": "one"}}}}}'
```

The answer is the [check report](contracts/check-a-payload.mdx) of that one exchange, without the summary
and coverage. To check a payload against a schema, send `payload` in place of `exchange`. `schema` is a
component schema's name or the JSON Pointer of a schema in the document:

```bash
curl -X POST http://localhost:8000/v1/browse/tenants/acme-corp/projects/petstore/versions/1.0.0/check \
  -H 'Content-Type: application/json' \
  -d '{"payload": {"schema": "Pet", "body": {"json": {"id": "one"}}}}'
```

| Status | `code` | When |
|---|---|---|
| 403 | `contracts-public-check-disabled` | The project's owner turned the check off |
| 404 | `contracts-check-reference-not-found` | No published public version matches. Private, draft and unknown versions look the same |
| 413 | `contracts-check-too-large`, `contracts-check-limit-exceeded`, `contracts-check-over-time-budget` | Over a [limit](#check-limits) |
| 422 | `contracts-check-request-invalid`, `contracts-check-input-unreadable` | The body is not one `exchange` |
| 422 | `contracts-check-spec-unreadable` | The version has no HTTP operations |
| 429 | `contracts-check-rate-limited` | Too many checks; wait for `Retry-After` seconds |

## With the CLI

```bash
apiome projects list                    # projects you can see
apiome versions list --project-id <id>  # versions in a project
```

### Open a page in the browse app

`apiome browse open` takes you from the terminal to the rendered page, as `gh repo view --web`
does for a repository:

```bash
apiome browse open acme-corp                                  # the tenant's public projects
apiome browse open acme-corp/payments-api                     # a project and its versions
apiome browse open acme-corp/payments-api/2.1.0               # one version
apiome browse open 'acme-corp/payments-api/compare?v1=2.0.0&v2=2.1.0'   # two versions side by side
```

```text
→ Opening https://browse.apiome.dev/tenant/acme-corp/payments-api/2.1.0 …
```

The path goes under `/tenant/` in the browse app, and anything after the version is kept, so any
browse page can be opened; quote it when it has a `?`. A path starting with `/` is taken from the
browse app's root instead (`apiome browse open /mcp/search`).

| Flag | What it does |
|---|---|
| `--print-url` | Print the URL and open nothing. Use it in CI or over SSH, where there is no display. |
| `--browser NAME` | Use this browser instead of the default — `firefox`, `chrome`, `safari`, or any name Python's `webbrowser` module knows. An unknown name exits 2. |

**Where the browse app is.** The CLI uses the first of these that is set:

1. the `APIOME_BROWSE_URL` environment variable;
2. `url` in the `[browse]` section of the config file (`~/.config/apiome/config.toml`):

   ```toml
   [browse]
   url = "https://specs.example.com"
   ```

3. the REST base URL (`--base-url` / `APIOME_BASE_URL`) with `api.` changed to `browse.`, so
   `https://api.apiome.dev` gives `https://browse.apiome.dev`. A local API (`localhost`,
   `127.0.0.1`) gives the browse dev server on port **3001**.

If none applies, the command exits 2 and says what to set. If no browser can be launched, it exits
1; run it again with `--print-url`.

## Verify

The version you published in [Publish a version](./publish-a-version.md) appears in the published
list and renders in its Swagger UI.

## Related

- [Export a spec](./export-a-spec.md) — download the raw OpenAPI document
- [Compare published versions](./compare-published-versions.md) — what changed between two of them
- [API changelog](./api-changelog.mdx) — every version's changes on one page
- [MCP quick-start](../reference/mcp-quickstart.md) — query the same published specs from an MCP host
