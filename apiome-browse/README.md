# Apiome Browse

A public-facing enterprise web application for browsing and exploring published OpenAPI specifications from Apiome.

## Features

### Core Features
- **Browse by Organization**: Navigate through tenants, projects, and versions
- **Search**: One query language over the normalized model — operations, parameters, bodies, responses, schemas, properties, version notes, tags, projects and organizations — with operators (`method:`, `path:`, `org:`, `type:`, `format:`, `after:`…), a faceted results page, a ⌘K palette and shareable URLs
- **View Specifications**: Display OpenAPI, Arazzo, and JSON Schema formats
- **Version Comparison**: Side-by-side and unified diff views between versions
- **Public Access**: No authentication required - only displays published public versions

### Enterprise UI/UX
- **Sticky Navigation Bar**: Persistent navigation with quick search
- **Data Tables**: Sortable, searchable, paginated tables for all listings
- **Breadcrumb Navigation**: Visual hierarchy showing current location
- **Theme Support**: Light, Dark, and System themes for the application
- **Code Themes**: 6 color themes for specification viewing (Default, Monokai, GitHub, Dracula, Solarized, Nord)
- **Responsive Design**: Works on desktop and mobile devices

### Specification Viewer
- **Format Switching**: Toggle between OpenAPI, Arazzo, and JSON Schema
- **Line Numbers**: Toggle line number display
- **Word Wrap**: Toggle word wrapping for long lines
- **Copy/Download**: Export specifications easily
- **Theme Selector**: Choose from 6 code color themes

## Architecture

This application follows a clean architecture pattern:

- **Database Access**: Direct SQL queries to PostgreSQL using internal helpers (not exposed as REST endpoints)
- **Specification Retrieval**: Uses the existing apiome-rest API endpoints to fetch OpenAPI, Arazzo, and JSON Schema specifications
- **Server Components**: Leverages Next.js 14+ App Router with React Server Components for optimal performance

## Getting Started

### Prerequisites

- Node.js 26+ (the images and CI use the latest Node release)
- PostgreSQL database with Apiome schema
- apiome-rest service running (for fetching specifications)

### Installation

apiome-browse is a Yarn 4 workspace of the repository root, locked by the root `yarn.lock` (there is no
`package-lock.json`). From the repository root:

```bash
corepack enable          # once: provides the Yarn version the root package.json pins
yarn install --immutable
```

To install only what apiome-browse needs, as the Docker image does: `yarn workspaces focus apiome-browse`.

### Configuration

Create a `.env.local` file based on `.env.example`:

```env
# Database configuration (for browsing tenants/projects/versions). In production, sign in as the
# read-only role apiome_browse_ro: see "The database role" below.
DATABASE_URL=postgresql://postgres:password@localhost:5432/apiome
POSTGRES_USER=postgres
POSTGRES_HOST=localhost
POSTGRES_DB=apiome
POSTGRES_PASSWORD=password
POSTGRES_PORT=5432

# REST API Base URL as visitors' browsers reach it. Required in production: Browse does not start without it.
NEXT_PUBLIC_REST_API_BASE_URL=http://localhost:8000/v1

# REST API Base URL the Browse *server* uses for /tenant/{slug}/agents.json and /llms.txt (optional;
# defaults to NEXT_PUBLIC_REST_API_BASE_URL). Set it when the browser-facing address is not reachable
# from the server, e.g. APIOME_REST_INTERNAL_BASE_URL=http://rest:8000/v1 in a container network.
APIOME_REST_INTERNAL_BASE_URL=

# The share of page views whose browser reports how long the page took to load and to react to a click, from
# 0 (off: the browser sends nothing) to 1 (optional; default 0.1). REST counts them, on a path its public
# address answers 404 for: in production they need APIOME_REST_INTERNAL_BASE_URL.
APIOME_BROWSER_TIMINGS_SAMPLE_RATE=

# Base path for sub-path hosting (optional)
# Example: NEXT_PUBLIC_BASE_PATH=/browse
NEXT_PUBLIC_BASE_PATH=

# The address visitors open, origin plus base path. Required in production: see "Public address" below.
# Example: BROWSE_PUBLIC_URL=https://browse.example.com
BROWSE_PUBLIC_URL=

# Where visitors report a problem (optional; set it in production). See "Contact address" below.
APIOME_CONTACT_EMAIL=

# Extra origins the browser may connect to, besides this site and the REST and mock origins
# (optional; the content security policy's connect-src).
BROWSE_CSP_CONNECT_SRC=
```

**Build time or run time.** `NEXT_PUBLIC_BASE_PATH` is the only setting fixed when Browse is built. Everything else,
`NEXT_PUBLIC_REST_API_BASE_URL` and `APIOME_MOCK_PUBLIC_BASE_URL` included, is read when the server runs, so one image
serves every deployment (RCB-29, #7608):

- Server components read the addresses with `publicConfig()` (`lib/publicConfig.ts`) and pass them to client
  components as props. Never read `process.env.NEXT_PUBLIC_…` for an address: Next.js replaces it with the
  value it had at build time. `publicConfig.test.ts` fails on one.
- The `localhost` defaults are for development. A production server without `NEXT_PUBLIC_REST_API_BASE_URL` logs
  why and exits with code `1`.

### Security headers and the editor

Every response carries security headers (`lib/security-headers.ts`, set from `next.config.ts`):
`Content-Security-Policy: frame-ancestors 'none'` and `X-Frame-Options: DENY`, HSTS,
`X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, a
`Permissions-Policy`, and the full policy as `Content-Security-Policy-Report-Only`. `X-Powered-By` is
not sent. Next stores the headers of `next.config.ts` in the build, so the report-only policy, which names
the REST and mock origins, is sent by `src/proxy.ts` with the values Browse was started with.

The Monaco editor (Code view, Try It, response viewer) is served by Browse itself from
`/monaco-editor/<version>/vs/…`, out of the installed `monaco-editor` package
(`lib/monaco/selfHostedMonaco.ts`). Nothing is loaded from a CDN, so it works air-gapped. Load the
editor with `dynamic(() => import('./monaco/SelfHostedMonacoEditor'), { ssr: false })`, never from
`@monaco-editor/react` directly; a test fails otherwise.

### Sub-Path Hosting

To host the application at a sub-path (e.g., `https://example.com/browse/`), set the `NEXT_PUBLIC_BASE_PATH` environment variable:

```env
NEXT_PUBLIC_BASE_PATH=/browse
```

**Important Notes:**
- The path must start with `/` but not end with `/`
- You must rebuild the application after changing this value
- All internal links will automatically use the base path
- Next adds the base path only to `<Link>` and the router. Anything else that names a Browse URL —
  a `fetch` of an `/api/…` route, a plain `<a>` or `<form action>`, a copied link, a metadata URL —
  builds it with `withBasePath()` / `apiPath()` from `lib/basePath.ts`, and images are imported
  statically. `npm run lint` rejects a bare `fetch('/api/…')`.

**Example with Docker:**
```bash
# From the repository root: the image installs from the root yarn.lock
docker build -f apiome-browse/Dockerfile \
  --build-arg NEXT_PUBLIC_BASE_PATH=/browse \
  -t apiome-browse:latest .

# The addresses are given to the container, not to the build
docker run -d -p 3003:3003 \
  -e NEXT_PUBLIC_REST_API_BASE_URL=https://api.example.com/v1 \
  -e BROWSE_PUBLIC_URL=https://example.com/browse \
  -e APIOME_MOCK_PUBLIC_BASE_URL=https://mock.example.com \
  -e DATABASE_URL='postgresql://apiome_browse_ro:<password>@<host>:5432/apiome' \
  apiome-browse:latest
```

The image keeps the base path for its health check. Do not set `NEXT_PUBLIC_BASE_PATH` on the container: the site
keeps the path it was built with, and the health check would ask another one.

**What the image holds:** Next's standalone server (`output: 'standalone'` in `next.config.ts`), which is
`/app/apiome-browse/server.js` and only the packages it uses. A file the code reads by a path it computes, such as
the Monaco editor's, is not found by the build: list it in `outputFileTracingIncludes`. No `.env` file goes into the
build, `.env.production` included; give settings to the container.

**To run Browse in production**, follow [the deploy runbook, §4.8](../docs/runbooks/PRODUCTION_DEPLOY.md#48-browse-the-public-site):
every setting, the proxy, upgrades and rollback. `deploy/check_browse.py` checks the result. A setting added to the code
goes into that section and into the `browse` service of `docker-compose.prod.yml`; `deploy/tests/test_check_browse.py`
fails until it does.

### Health checks

| Route | Answers |
| --- | --- |
| `GET /livez` | `200` while the process is up. Never looks at the database. The image's `HEALTHCHECK` asks here. |
| `GET /readyz` | `200` when pages are being rendered, `503` with a `reason` while `src/proxy.ts` refuses them. Runs no statement. |

`src/proxy.ts` does not run before either (its `matcher` leaves them out), so a busy database never makes `/livez` fail.
Point no probe at a page. Probe settings are in
[Operating Apiome](../apiome-docs/docs/admin/operating-apiome.mdx#browse-site-health-checks).

### Public address

`BROWSE_PUBLIC_URL` is the address visitors open: origin plus base path, for example
`https://example.com/browse`. It is the only source of absolute Browse URLs (`lib/publicUrl.ts`):

- the links in the changelog feeds, `llms.txt` and `agents.json`, and `metadataBase`;
- the origin that portal sign-in, sign-out and feedback posts must come from.

It is read at runtime, so a change needs a restart, not a build. **Set it in production.** Without it a
production server logs an error when it starts, refuses those posts with `403`, writes site-relative links
in the feeds, and leaves the manifests' links to apiome-rest (`APIOME_PUBLIC_BROWSE_URL`). In development
the address the request was sent to is used.

Never build a URL from `request.url`, `request.nextUrl` or `Host`: a client can send any host, and behind a
proxy they hold an internal address (RCB-9, #7588). Use `siteRoot()` or `publicOrigin()`, and `seeOther()`
(`src/app/portal/seeOther.ts`) for a redirect, whose `Location` is relative.

### Contact address

`APIOME_CONTACT_EMAIL` is where visitors report a problem (`lib/contact.ts`). With it, `/.well-known/security.txt`
names the address, and project and version pages have a **Report this API** link that opens an e-mail with the page's
address filled in. Without it, or when it is not one plain e-mail address, there is no link and the file answers `404`.
It is read at runtime. apiome-ui serves the same file from the same setting.

### Development

```bash
yarn workspace apiome-browse dev
```

The application will be available at `http://localhost:3000` (or next available port).

### Production

```bash
yarn workspace apiome-browse build
yarn workspace apiome-browse start
```

`start` needs `NEXT_PUBLIC_REST_API_BASE_URL`, and the `NEXT_PUBLIC_BASE_PATH` the site was built with. It serves the
build in the checkout, and Next warns that the build is a standalone one. A deployment runs the Docker image.

### Page caching

Public pages are rendered once and served to everybody for a short while (RCB-30, #7609): Next's
incremental static regeneration, `revalidate = 60` in `src/app/layout.tsx` and `expireTime` in
`next.config.ts`. The response says `Cache-Control: s-maxage=60, stale-while-revalidate=300`, so a CDN may
keep it too. What an operator needs to know is in
[Operating Apiome](../apiome-docs/docs/admin/operating-apiome.mdx#how-long-a-public-page-is-cached).

Rules for a page that should stay cached:

- **Never read the request.** One `cookies()`, `headers()`, `searchParams`, `noStore()` or
  `dynamic = 'force-dynamic'` anywhere in its tree makes it dynamic. `pageCaching.test.tsx` renders every cached
  page and fails on one; add a new page to it.
- **Export `generateStaticParams` returning `[]`** on a route with parameters. Without it Next renders the
  route for every request.
- **What depends on the visitor is read in the browser**: the signed-in reader through `ReaderProvider` or
  `useReaderEmail` (`GET /api/portal/reader`), a version page's `?tab=` and `?find=` in `VersionClient`.
- **One short, known query parameter can become a path segment**: `/?projects=` and `/mcp?page=` are rewritten to
  `src/app/shared/…` by `lib/cached-routes.ts`. The visitor's URL does not change.
- **Database reads start with `skipDuringBuild()`** (`lib/db/buildPhase.ts`): the build has no database, and must
  not store a page without its data.
- **Link to a cached page from a list with `IntentLink`**, which prefetches when the visitor points at the link.
  A plain `<Link>` makes Next render every page in view.

Pages that read their query (search, compare, changelog, MCP search) are rendered per request and have a
`loading.tsx` (`PageSkeleton`). A page with one answers `200` before its data is read, so a check that must answer
`404` belongs in its layout (`RequirePublicProject`). Never put a `loading.tsx` above a page that can answer `404`.

### Database modules

Every module in `lib/db` starts its imports with `import 'server-only'`, so the build fails when a client
component imports one. Never write `'use server'` there: it does not mean "runs on the server", it makes every
export a Server Action that the browser can call with any arguments. `npm run lint` rejects it. `gates.ts` is the
one exception to the import: it is SQL text only, and modules that client components use import it.

## Project Structure

```
apiome-browse/
├── lib/
│   ├── db/
│   │   ├── db.ts           # Database connection pool
│   │   ├── helper.ts       # Database query functions
│   │   └── search.ts       # Runs the API Library search statement
│   └── search/             # Query language, URL state, SQL builder, anchors, highlighting (pure, tested)
├── src/
│   └── app/
│       ├── components/
│       │   ├── search/            # SearchBox, SearchPalette (⌘K), FacetRail, HitRow
│       │   ├── SpecViewer.tsx     # Specification viewer
│       │   └── CompareViewer.tsx  # Version comparison tool
│       ├── search/
│       │   └── page.tsx           # Search results page
│       ├── tenant/
│       │   └── [tenantSlug]/
│       │       ├── page.tsx                         # Tenant projects list
│       │       └── [projectSlug]/
│       │           ├── page.tsx                     # Project versions list
│       │           ├── compare/
│       │           │   └── page.tsx                 # Version comparison
│       │           └── [versionSlug]/
│       │               └── page.tsx                 # Version details
│       ├── shared/
│       │   ├── home/[rail]/page.tsx   # Home page: `/` is rewritten here (lib/cached-routes.ts)
│       │   └── mcp/[page]/page.tsx    # MCP index: `/mcp` is rewritten here
│       ├── layout.tsx         # Root layout
│       ├── not-found.tsx      # The 404 page
│       └── global-error.tsx   # The error page for a failure in the root layout
└── ...
```

## Features Breakdown

### 1. Tenant Listing
Browse all organizations that have published public specifications.

### 2. Project Listing
View all projects within a tenant that have published versions.

### 3. Version Listing
See all published versions of a project with changelog information.

### 4. Specification Viewer
View specifications in three formats:
- **OpenAPI 3.1.0**: Standard API schema
- **Arazzo 1.0.1**: Workflow specifications
- **JSON Schema**: Data model definitions

Features:
- Copy to clipboard
- Download as JSON
- Syntax highlighting

### 5. Version Comparison
Compare two versions side-by-side or in unified diff mode:
- **Side-by-Side**: View both versions simultaneously
- **Unified Diff**: See additions and deletions inline

### 6. Search
`/search` runs one parameterized SQL statement (`lib/search/sql.ts`) built from the URL
(`lib/search/params.ts`) and the query language (`lib/search/query.ts`):

- Words, quoted phrases and `-exclusions`; filters `type:`, `method:`, `path:`, `org:`, `project:`,
  `version:`, `format:`, `paradigm:`, `tag:`, `severity:`, `after:`, `before:` (rail filters in the
  URL merge with operators typed in the box)
- One union member per kind over each project's latest published public version (or every version
  with `all=1`), ranked exact › prefix › contains plus a per-kind weight, with facet counts and a
  page computed in the same round trip
- Deep links into the version page at the operation (`#op-…`) or schema (`#schema-…`) anchor
- Changelog search (BDX-1.4): the `change` member unnests `version_changelogs.changelog_json`
  entries (one hit per entry, ranked severity first, then text); `severity:` (`breaking`,
  `warning`/`non-breaking`, `info`/`docs-only`, `lib/search/severity.ts`) narrows to it, and a hit
  opens the version's Changes tab (`?tab=changes`)
- Find in one version (BDX-1.3): the version page's find box runs `lib/search/findInVersion.ts`
  in the browser over the loaded spec — same query language, `method:` / `path:` / `type:`, `?find=`
  in the URL, `/` to focus and `↵` to jump to the next match
- `GET /api/search/suggest?q=` feeds the ⌘K palette with the same engine
- Project hits carry the card facts of the version they link to (BDX-2.2): the statement joins
  `lib/cardFacts.ts`'s facts fragment to the page's rows only
- Compare from search (BDX-2.6, `lib/search/compare.ts`): version / operation / schema hits carry a
  *Compare* tick (`c` on the cursor row); two hits of one project in two versions light up the sticky
  bar's link to `/tenant/{t}/{p}/compare?v1=<older>&v2=<newer>`. One follow-up statement
  (`runHitVersionsLookup`) returns each such hit's newest 20 project versions and whether its
  operation or schema exists in each, for the version chip's quick-switch menu; the menu's
  **Show all versions** loads the rest from `GET /api/search/hit-versions`
- Scope and caps (DBP-1.27): `org:` / `project:` are resolved inside the statement's scope, which
  starts from `apiome.browse_public_projects`; each kind is capped at its 1,000 best hits; only
  the kinds a page lists produce rows, and the MCP library is searched on its own tab only
- Paging (RCB-21): 25 hits a page, at most `SEARCH_MAX_PAGE` (40) pages. Every sort ends in `hit_id`,
  so hits that tie keep one order on every page

### Card facts (BDX-2.2)

Project cards, the project and version headers and project search hits show a facts line —
`42 operations · 18 schemas · Grade B · Mock · SDK · OpenAPI 3.1 · updated 3d ago` — for the latest
published public version. `lib/cardFacts.ts` holds the SQL fragment the queries in `lib/db`
splice in (the facts come back in the same statement as the rows), the line's wording and order,
and the sorts: the home rail's
`?projects=versions|operations|grade` and the organization page's **Sort** menu. The SDK flag
follows REST's public-SDK rule (`publicSdkEnabled`, project row over tenant row, default off).
`FactsLine` renders it.

The pure modules under `lib/search/` are unit-tested; `lib/db/search.ts` runs the statement.

## Database Functions

Every page and route handler reads the database through **one loader**, so a route's database cost
is one function (DBP-1.27). The loaders are internal — not exposed as REST endpoints. For a
[cached page](#page-caching) the number is for one render, not one visit:

| Route | Loader | Statements |
|---|---|---|
| `/` | `lib/db/helper.ts` — `getPublicTenants`, `getRecentlyPublishedVersions`, `getMostVersionedProjects`, `getNewestTenants`, `getDirectoryStats` (cached, `BROWSE_CACHE_TTL_SECONDS`) | 5 cold, 0 warm |
| `/tenant/{t}` | `loadTenantPage` | 3 |
| `/tenant/{t}/{p}` | `loadProjectPage` | 2 |
| `/tenant/{t}/{p}/{v}` | `loadVersionPage` (+ `changes.json` when the Changes tab is opened) | 1 (+1) |
| `/tenant/{t}/{p}/changelog` | `loadChangelogPage` | 3 |
| `/tenant/{t}/{p}/compare` | `loadComparePage` | 3 |
| `/tenant/{t}/{p}/changelog.xml` · `.json` | `lib/feed/changelogFeedRoute.ts` — `serveChangelogFeed` | 1 unchanged, 2 otherwise |
| `/tenant/{t}/products/{product}` | `loadProductPage` | 4 |
| `/mcp` | `getPublicMcpEndpointsByHost(page)` | 1 |
| `/mcp/analytics` | `getPublicCatalogInsight` (cached, `BROWSE_CACHE_TTL_SECONDS`) | 1 cold, 0 warm |
| `/mcp/{t}/{endpoint}` | `loadMcpEndpointPage` | 2 |
| `/mcp/{t}/collections/{c}` | `loadMcpCollectionPage` | 2 |
| `POST /api/try-it` | `lib/db/tryIt.ts` — `getTryItVersion` (remembered 30 s) | 1, then 0 |
| `/search` | `lib/db/search.ts` — `runCatalogSearch`, `runHitVersionsLookup` | 2 |
| `GET /api/search/suggest` | `lib/db/search.ts` — `runCatalogSuggest` | 1 |

The `load*` functions are in `lib/db/routeLoaders.ts`. The numbers are in
`lib/db/statementBudgets.json` and enforced by `lib/__tests__/routeBudget.test.ts`, which also fails
when a route runs the same statement twice. A page and its `generateMetadata` share a loader through
React's `cache()`.

A search statement runs through `searchQuery` (`lib/db/searchQuery.ts`), not `dbQuery`, so that slow searches
cannot hold the whole pool (RCB-36): it is stopped after 3 seconds (or `DB_STATEMENT_TIMEOUT_MS` when that is
shorter), at most half of `DB_POOL_MAX` run at once, one beyond that waits up to 3 seconds for its turn, and a
route that passes `request.signal` has its statement cancelled when the visitor's request is dropped. This covers
the search page, the suggestions, the version menus and the MCP search. The transaction around the statement
is not counted in the numbers above.

The library-wide reads use `apiome.browse_public_projects` (migration V431): one row per public
project, kept current by the database when a version is published, unpublished, changed,
deleted or disabled.

All reads filter to only return:
- `published = true`
- `visibility = 'public'`
- `deleted_at IS NULL` and `enabled IS TRUE` (version, project and tenant)

These are the database's `apiome.is_publicly_listed(v, p, t)` (migration V507), written out as
plain columns in `lib/db/gates.ts` so the planner keeps its indexes. apiome-db's
`public-listing-predicate` test checks that the two agree.

### The database role

Browse is public and only reads, so in production it signs in as `apiome_browse_ro`, a role migration
V510 creates. It may read the columns Browse's statements read and nothing else: no writes, no DDL,
no e-mail addresses, no API keys. The role cannot sign in until an operator turns that on and sets its
password ([the deploy runbook](../docs/runbooks/PRODUCTION_DEPLOY.md#the-database-role)). Then:

```env
DATABASE_URL=postgresql://apiome_browse_ro:<password>@<host>:5432/apiome
```

- Whatever the role, the pool opens its sessions with `default_transaction_read_only=on`, so
  PostgreSQL refuses a write from Browse. An `options` parameter in `DATABASE_URL` replaces the pool's
  own session options, this one included: leave it out.
- A production server logs one warning when it starts with a role that can write.
- **A new statement, or a new column in one, needs a grant.** Add it in a new migration;
  `lib/__tests__/readOnlyRole.db.test.ts` runs every statement as the role and fails without it:

  ```bash
  BROWSE_TEST_DATABASE_URL=postgresql://postgres@localhost:5432/<migrated scratch database> \
    yarn workspace apiome-browse test lib/__tests__/readOnlyRole.db.test.ts
  ```

### Requests per visitor

Anyone can call the search routes and "Generate sample", so each address has a budget per route (REL-9, #8097 —
`lib/http/visitorLimit.ts`). It refills evenly over the minute and is counted per Browse process.

| Setting | Default a minute | Route |
| --- | --- | --- |
| `BROWSE_SUGGEST_PER_MINUTE` | 300 | `GET /api/search/suggest` |
| `BROWSE_SEARCH_PER_MINUTE` | 120 | `/search` |
| `BROWSE_HIT_VERSIONS_PER_MINUTE` | 120 | `GET /api/search/hit-versions` |
| `BROWSE_TRY_IT_SAMPLE_PER_MINUTE` | 60 | `POST /api/try-it/sample` |
| `BROWSE_TRY_IT_CLIENT_PER_MINUTE` | 30 | `POST /api/try-it` |

- Over it, the answer is `429` with `Retry-After`. The palette keeps what it shows and asks again after that time.
- `/search` counts in the page and is refused in `src/proxy.ts`: a prefetched link does not run the page, and a
  page cannot set a status. Searches that pass the proxy at the same moment get the page's own **Too many
  searches.**, with status `200`.
- **The address** is the `X-Forwarded-For` entry `APIOME_TRUSTED_PROXY_HOPS` places from the right (default `1`),
  then `X-Real-IP`. A new route that needs it calls `callerAddress` (`lib/http/callerAddress.ts`).
- **No address:** those visitors share one budget, 20 times as large, and Browse logs it once. Next.js would
  fill in the proxy's own address, so `src/instrumentation.ts` marks such a request before Next.js sees it.

### When the database cannot answer

A loader returns `null` only when the thing is not public or does not exist (→ 404). When a
statement fails it throws `DatabaseUnavailableError` (`lib/db/errors.ts`), so a busy database is
never a 404:

- a route handler answers `503` with `Retry-After`;
- a page renders the error boundary (`500`), and is not cached; a page that sent its skeleton first
  (`loading.tsx`) has already answered `200`;
- a search is no exception: "no results" only ever means that nothing matches. The suggestion route
  answers `503`, and the search page renders its own error page (`src/app/search/error.tsx`);
- `src/proxy.ts` answers `503` with `Retry-After` before rendering while the pool is saturated —
  every client checked out and as many requests waiting — or for 5 seconds after a connection
  failure (`lib/db/availability.ts`).

A list on a cached page (the home page's lists, an organization's products) is no exception: an error is not
cached, but a page with an empty list would be, for everybody. An API's lifecycle news decorates the changelog page,
which is rendered per request, so it logs and renders empty. The counts in the top bar are left out when they cannot
be read and none are held from before.

## REST API Integration

The application consumes the following apiome-rest endpoints:

- `GET /v1/schema/{tenant}/{project}/{version}`: OpenAPI specification
- `GET /v1/arazzo/{tenant}/{project}/{version}`: Arazzo workflow
- `GET /v1/json/{tenant}/{project}/{version}`: JSON Schema

These endpoints are called client-side from the browser to fetch specifications.

## Important Notes

### Module Imports

The `lib` directory is at the project root, not in `src`. Use relative imports:

```typescript
// ✅ Correct (from src/app/page.tsx)
import { getPublicTenants } from "../../lib/db/helper";

// ❌ Incorrect (will cause module resolution errors)
import { getPublicTenants } from "@/lib/db/helper";
```

See the archived [TROUBLESHOOTING.md](../docs/archive/apiome-browse/TROUBLESHOOTING.md) for the path reference table.

## Security

- No authentication required (public access)
- Only published public versions are accessible
- Direct database queries filtered by `published=true` and `visibility='public'`
- REST API handles private version access control
- The Try It relay (`POST /api/try-it`) answers only Browse's own pages with the version page's
  token, within per-address, per-version and concurrency limits; custom hosts are off unless
  `BROWSE_TRY_IT_CUSTOM_HOSTS=on` (RCB-3, #7582 — `lib/tryit/relayGuard.ts`, `lib/tryit/relayToken.ts`)
- The relay refuses private and loopback addresses on every hop. The one exception is the first hop
  of a request to the version's own mock, under
  `{APIOME_MOCK_PUBLIC_BASE_URL}/{tenant}/{project}/{version}/`. In production, an unset
  `APIOME_MOCK_PUBLIC_BASE_URL` means the site has no mock (RCB-6, #7585)
- The relay's 10 seconds include DNS, which it asks the DNS servers for itself
  (`lib/tryit/dns.ts`), and a redirect to another origin carries only `Accept`, `Accept-Language`,
  `Content-Type` and `User-Agent` of the composed headers (RCB-7, #7586)
- Routes that take a body read it with `readBodyCapped` (`lib/http/readBodyCapped.ts`), which counts
  bytes as they arrive: a chunked request has no `Content-Length` to check

## Performance

- Server-side rendering with React Server Components
- Public pages cached for a minute and shared by every visitor (see [Page caching](#page-caching))
- A fixed number of statements per route (see [Database Functions](#database-functions))
- The directory's global reads cached in-process (`BROWSE_CACHE_TTL_SECONDS`)
- Long lists bounded: 20 versions per changelog page, 200 versions on a project page, 100 MCP
  servers per index page
- Client-side caching of specifications

## Documentation

- **README.md**: This file - project overview
- **User guide**: [Browse published specs](https://docs.apiome.dev/ship/browse-published-specs) on the documentation site
- The package's older notes (setup, features, troubleshooting, deployment checklist) are archived
  in [`docs/archive/apiome-browse/`](../docs/archive/apiome-browse/) — history, not a description
  of the product as it is (DOCS-1.14)

## Troubleshooting

For common issues and solutions, see the archived [TROUBLESHOOTING.md](../docs/archive/apiome-browse/TROUBLESHOOTING.md).

Quick fixes:
- **Module not found**: Use relative imports for `lib` directory
- **Port in use**: Server will auto-select next available port
- **Database connection**: Verify PostgreSQL is running and credentials are correct
- **Specifications not loading**: Ensure apiome-rest is running

## Future Enhancements

- [ ] Swagger UI integration for interactive API testing
- [ ] Advanced syntax highlighting for JSON/YAML
- [ ] Diff visualization with change summaries
- [ ] Export to multiple formats (YAML, PDF)
- [ ] Version history timeline
- [ ] API changelog generation
- [ ] RSS/Atom feeds for new versions
- [ ] OpenAPI validation and linting

## License

Part of the Apiome project.

