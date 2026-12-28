# apiome-mcp

Python [**FastMCP**](https://github.com/jlowin/fastmcp) service that exposes Apiome **published OpenAPI** specifications to MCP hosts (IDEs, Claude Desktop, automation, etc.) over **stdio** or **streamable HTTP**. The server is **read-only**, by design: it lists, searches, checks and returns documents and fragments from **PostgreSQL** using SQL views and scoped API keys—no Redis or other infrastructure.

---

## Architecture

MCP hosts talk to a single async Python process. That process keeps one shared **`psycopg`** async connection pool for all tools; authentication and visibility rules are enforced in SQL and Python helpers (`scope` ∩ revision visibility).

```
┌────────────┐   stdio / streamable HTTP   ┌─────────────────────────┐
│  MCP host  │ ──────────────────────────▶ │   apiome-mcp       │
│ (Claude,   │                             │   FastMCP service       │
│  IDE, …)   │ ◀────────────────────────── │   (Python, async)       │
└────────────┘                             └────────────┬────────────┘
                                                        │ psycopg async pool
                                                        ▼
                                            ┌─────────────────────────┐
                                            │       Postgres          │
                                            │  (Apiome schema +  │
                                            │   mcp_api_keys,         │
                                            │   mcp_access_audit,     │
                                            │   mcp_v_public_specs)   │
                                            └─────────────────────────┘
```

- **Datastore:** Postgres only (Apiome migrations applied). Pool opens at startup; failed `SELECT 1` probe logs a warning but the server still runs.
- **A key on every request:** Every API Library request except protocol `ping` (and the `initialize` handshake on stdio) needs a valid **MCP API key** (hashed in `apiome.mcp_api_keys`) — `tools/list` and every `tools/call`, on HTTP and stdio. There is no anonymous access; see [Authentication](#authentication).
- **What a key reads:** In-scope **public** published revisions (SQL views such as `apiome.mcp_v_public_specs`) plus in-scope **private** published revisions for the key’s tenant.
- **Observability:** Structured JSON logs on stderr (`structlog`). HTTP exposes **`GET /health`** (liveness, no DB).

Canonical planning doc: [**Planned Roadmap — MCP Server**](../docs/PLANNED_ROADMAP_MCP.md).

---

## Transports

| Transport | Entry | Notes |
|-----------|--------|--------|
| **stdio** | `uv run apiome-mcp serve --transport stdio` | For local hosts (Claude Desktop, MCP Inspector). Set **`APIOME_MCP_API_KEY`** to the host's MCP key — stdio hosts cannot send one per request (see [Authentication](#authentication)). |
| **Streamable HTTP** | `uv run apiome-mcp serve --transport http` | API Library MCP at **`http://<host>:<port>/mcp`** and the AGX-2.1 agent runtime at **`http://<host>:<port>/agent/mcp`** (bind with **`APIOME_MCP_HTTP_HOST`** / **`APIOME_MCP_HTTP_PORT`** or **`--host`** / **`--port`**). Bearer tokens are read from **`Authorization`** per request. |

Running **`uv run apiome-mcp serve`** without **`--transport`** loads settings and exits—useful to validate **`.env`**.

---

## MCP tools

| Tool | Summary |
|------|---------|
| **`ping`** | Service id, package version, UTC timestamp, Postgres reachability (`db_ok` / `db_error`). |
| **`spec.list`** | Cursor-paginated list of published specs. Merges in-scope public rows and in-scope **private** revisions for the key’s tenant. Optional **`tenant_id`** / **`project_id`**, **`limit`** (default 50, max 100), **`cursor`** / **`next_cursor`**. |
| **`project.list`** | Cursor-paginated distinct projects (**`tenant_id`**, **`project_id`**, **`title`**, latest **`updated_at`**) visible to the key; same merge rules as **`spec.list`**. Optional filters and pagination match **`spec.list`**. |
| **`spec.list_my_specs`** | Same response shape as **`spec.list`**. Optional audit logging for private reads. |
| **`spec.describe`** | Metadata for one revision UUID (`id`, `title`, `version`, `description`, `owner`, `tags`, `updated_at`). Includes in-scope private revisions for the key’s tenant. |
| **`spec.search`** | Postgres **full-text** search (`plainto_tsquery`) over **public** specs (title, description, version label, tags via `mcp_public_doc_tsv`). Requires non-empty **`q`**; ranked via `ts_rank_cd`; cursor pagination. |
| **`spec.search_semantic`** | Cosine similarity (`pgvector`) over **public** specs with **`mcp_public_embedding`** set. Embeds **`q`** via OpenAI-compatible **`APIOME_MCP_OPENAI_API_KEY`**; same pagination shape as **`spec.search`**. Served from the HNSW index: the **200** nearest specs at most (`has_more` is false on the page that reaches them). Rows without embeddings are skipped until backfilled. |
| **`spec.list_tags`** | Distinct public tag names with spec counts; sorted by count then tag; cursor pagination (**`limit`** default 50, max 100, **`next_cursor`**). Counts are cached for **`APIOME_MCP_SPEC_TAG_HISTOGRAM_CACHE_SECONDS`** (45 s). |
| **`spec.get_openapi`** | Full generated OpenAPI **JSON** for a revision UUID (same visibility rules as describe). Size capped by **`APIOME_MCP_OPENAPI_MAX_JSON_BYTES`**. Built in a fixed number of statements and kept in memory until the revision changes (**`APIOME_MCP_OPENAPI_DOCUMENT_CACHE_BYTES`**); the other spec tools share that document. |
| **`spec.export_yaml`** | Same as **`spec.get_openapi`** but **YAML** text field; same cap semantics. |
| **`spec.list_operations`** | Compact index of HTTP operations (`path`, `method`, `operation_id`, summary, tags). |
| **`spec.describe_operation`** | Fragments for one operation: `parameters`, `requestBody`, `responses`, `security`; internal `$ref` expanded. |
| **`spec.list_components`** | Component keys grouped by kind (`schemas`, `parameters`, `responses`, `securitySchemes`). |
| **`spec.describe_component`** | Single component definition by **`kind`** + **`name`**; internal `$ref` expanded. |
| **`pact.list`** | PFX-4.5: latest pact of every consumer → provider integration with its latest verification; **`provider`** / **`consumer`** filters; cursor pages (**`limit`** ≤ 100). |
| **`pact.matrix`** | PFX-4.5: Pact Broker matrix query from structured **`selectors`**, a destination, **`latestby`**, **`ignore`**; verdict + at most **`max_rows`** rows (≤ 100) with **`rowsTotal`** / **`rowsTruncated`**. |
| **`pact.can_i_deploy`** | PFX-4.5: one **`pacticipant`** **`version`** to **`to_environment`** or **`to_tag`**; same bounded answer as **`pact.matrix`**. |
| **`contract_check`** | SCT-5.6: check recorded exchanges (`exchange`, or raw `input`: HAR, HTTP messages, curl) against a `spec` version; verdict + findings; at most **`max_entries`** (≤ 100) entries, failures first. Stores nothing. |
| **`contract_trace_check`** | SCT-5.6: check a recorded Arazzo workflow (`trace` or `input`) step by step. Stores nothing. |
| **`contract_schema_check`** | SCT-9.11: check one payload (`payload`, or raw `payload_text`) against one **`schema`** reference, or a **`pointer`** inside a version; verdict + at most **`max_findings`** (≤ 100) findings, errors first. Stores nothing. |
| **`contract_list`** / **`contract_get`** | SCT-5.6: saved contracts (filters, cursor pages) and one contract with a payload-free summary of its cases. |
| **`contract_run_get`** | SCT-5.6: one run of a saved contract and its bounded report. |

**Read-only, always.** Every tool is annotated `readOnlyHint: true`, and `tests/test_tools_are_read_only.py` fails
for one that is not. A chat bot can be talked into doing harm and a valid key has to be obeyed, so MCP offers
nothing harmful to obey: a principle, not a missing feature
([decision 0002](../docs/decisions/0002-mcp-is-read-only.md)). Starting a contract run and recording a deployment
go through REST or the CLI. Give an agent an MCP key and no other key: the owner of a key answers for what is done
with it, and a bot can repeat whatever its key can read. Apiome's own log of a read is not a write in this sense:
`mcp_access_audit` for a private revision, and the export history for `version.export`, which cannot deliver its
files anywhere.

**Contract tools (SCT-5.6, SCT-9.11):** the six `contract_*` tools call apiome-rest's internal
`/v1/internal/mcp/contracts/*` routes (same `APIOME_MCP_REST_INTERNAL_URL` /
`APIOME_MCP_REST_INTERNAL_SERVICE_TOKEN` as the pact tools); the key must not be limited to projects, and
apiome-rest applies the key creator's role (`versions:view` for the checks, `types:view` for the schema check, `contracts:view` for the reads).
Implementation: `src/apiome_mcp/contract_tools.py`.

**Pact tools (PFX-4.5):** the three `pact.*` tools call apiome-rest's internal
`/v1/internal/mcp/pacts/*` routes (same `APIOME_MCP_REST_INTERNAL_URL` /
`APIOME_MCP_REST_INTERNAL_SERVICE_TOKEN` as the export tools). The key must not be project-limited
(pacts are workspace-wide); apiome-rest applies the key creator's `pacts:view`. Unknown
selector keys, wrongly typed values and out-of-range limits are refused with the reason, never
dropped or clamped. Implementation: `src/apiome_mcp/pact_tools.py`.

**Tool & toolset registry (MTG-1.1):** Stable ids, descriptions, and toolset membership
(`health`, `catalog`, `search`, `document`, `structure`) live in
``apiome-rest`` ``app.mcp_tool_registry`` and are exposed as
``GET /api-keys/mcp-tools``. CI fails if a registered FastMCP tool is missing from
that API Library. Unknown tool names fail closed on ``tools/call`` until registered.
Capability ids ``spec.mcp`` / ``spec.catalog`` apply to the API Library only (governance toggles)
until implemented as handlers.

**Effective policy resolver (MTG-1.4):** Ceiling, defaults, and per-key grants resolve
to one boolean per tool via ``app.mcp_effective_policy`` (re-exported as
``apiome_mcp.effective_policy``). See **[docs/EFFECTIVE_POLICY.md](docs/EFFECTIVE_POLICY.md)**.

**Call gate (MTG-2.2):** Authenticated ``tools/call`` runs the MTG-1.4 resolver after
auth resolve; disabled tools raise a FastMCP ``ToolError`` whose message starts with
stable code ``capability_disabled`` (tool name + tenant-admin enable guidance; no key
secrets). Every authenticated denial also appends a row to ``mcp_capability_denials``
(MTG-2.4 / #4773; no tool arguments).

**Key required (supersedes MTG-2.3's anonymous policy):** ``McpKeyRequiredMiddleware``
(``catalog_key_gate.py``) refuses every request but ``ping`` (and a stdio ``initialize``) without a valid
MCP API key, as JSON-RPC error ``-32001`` (an ``isError`` result on ``tools/call``). ``APIOME_MCP_ANONYMOUS_POLICY_TENANT_ID`` and the
tenant's anonymous flags are no longer read. See
**[docs/ANONYMOUS_CALL_POLICY.md](docs/ANONYMOUS_CALL_POLICY.md)**.

**Policy freshness (MTG-2.5):** Tenant policy and key grants are loaded from Postgres
on **every** authenticated ``tools/call`` (lag budget ``0``) — an admin disable takes
effect on the next call without restarting the MCP process. See
**[docs/POLICY_FRESHNESS.md](docs/POLICY_FRESHNESS.md)**.

**List-always (MTG-2.1):** ``tools/list`` always returns the full live registry —
never filtered by tenant/key enable-set (contrast AGX-3.1). See
**[docs/LIST_ALWAYS.md](docs/LIST_ALWAYS.md)**. API Library vs agent-invocation contracts
and shared-code guards: **[docs/AGX_COORDINATION.md](docs/AGX_COORDINATION.md)**
(MTG-5.5 / #4789).

**Mock-target mode (AGX-2.4):** an agent toolset with ``target: mock`` routes its
``tools/call`` traffic to the hosted SIM mock for that version
(``{mock root}/{tenant}/{project}/{version}``) instead of the production upstream, with
the upstream credential vault skipped entirely and the invocation audit labelled
``mock``. Switching a toolset between ``mock`` and ``prod`` needs no recompile. Resolver:
``apiome_mcp.mock_target``; see **[docs/MOCK_TARGET.md](docs/MOCK_TARGET.md)** (#4536).

**Operation→tool compiler (AGX-1.1):** a published version's operations compile into a
deterministic, MCP-valid toolset (tool name from `operationId`, description with the 2xx
output, merged `inputSchema`) via ``apiome_mcp.tool_compiler`` — a re-export of
``app.mcp_tool_mapping`` shared with SDK-4.5 and MFX-32.1. It does not change the API Library
``tools/list``; see **[docs/TOOL_COMPILER.md](docs/TOOL_COMPILER.md)** (#4529).

**Tool-schema regression corpus (AGX-1.4):** every examples-corpus spec's compiled toolset
is checked in under ``tests/golden/toolsets/``. CI fails when a recompile drifts from its
golden or a stored tool is not MCP-valid. Regenerate with
``uv run pytest tests/test_toolset_goldens.py --update-golden``; see
**[docs/TOOLSET_GOLDENS.md](docs/TOOLSET_GOLDENS.md)** (#4532).

**Agent access (AGX-3.1):** ``apiome_mcp.agent_access.AgentAccessMiddleware`` authenticates
**agent keys** (``api_keys`` rows with ``kind = 'agent'``, minted by apiome-rest's
``/v1/tenants/{t}/agent-keys``) on every request of the *agent* surface. It then narrows
``tools/list`` and ``tools/call`` to the toolset's enabled tools ∩ the key's allowlist. A
non-permitted call is indistinguishable from an unknown tool, a write operation is never served (#8129), and a revoked or expired key is
refused on its next request with a coded MCP error. It is for the AGX runtime only; the API Library
server never mounts it. The enabled tools come from AGX-1.2 (#4530) toolset curation, and an
unavailable toolset fails closed. See
**[docs/AGENT_ACCESS.md](docs/AGENT_ACCESS.md)** (#4537).

**Agent quotas (AGX-3.2):** ``apiome_mcp.agent_quotas.AgentQuotaMiddleware``, added after the access
middleware, limits each agent key to its license tier's calls per second and calls per UTC day
(Free 2 / 1,000, Paid 20 / 100,000, Sponsor 100 / 1,000,000). A call over either limit gets an
``isError`` result with a 429-style retry hint and is recorded as a ``quota_rejected``
invocation (at most one per key per second). apiome-rest reports usage against the caps at
``GET /v1/tenants/{t}/agent-keys/{id}/usage``. See **[docs/AGENT_QUOTAS.md](docs/AGENT_QUOTAS.md)**
(#4538).

**Agent invocation proxy (AGX-2.1):** ``/agent/mcp`` serves an agent key's toolset (the same
compiled view apiome-rest shows at ``…/agent-toolsets/{id}/compiled``) and turns each ``tools/call``
into one upstream HTTP request: arguments validated against the ``inputSchema`` (failures never
reach the upstream), path/query/header/body built per the spec's serialization rules, routed to the
SIM mock or the spec's server, the AGX-2.2 upstream credential injected server-side, sent within a
timeout and retry budget, and mapped to a result (the body, or an ``isError`` result with a reason
code and a hint). Every call writes one AGX-3.3 invocation row. See
**[docs/AGENT_INVOCATION_PROXY.md](docs/AGENT_INVOCATION_PROXY.md)** (#4533).

Tool implementations live in `src/apiome_mcp/server.py` and sibling `*_tool.py` modules.

---

## Authentication

Every request but protocol `ping` must carry a valid MCP API key; the rest are refused with JSON-RPC error **`-32001`** (or **`-32603`** when the key cannot be verified, e.g. Postgres is down — the gate fails closed). On `tools/call` the MCP SDK turns that error into an `isError: true` tool result: the client gets the message without the code, and the tool does not run. On stdio the `initialize` handshake passes too: the host connects before it can send a key.

- **HTTP:** **`Authorization: Bearer <secret>`** on every request, `initialize` included (parsed by ASGI middleware). A missing or non-Bearer header is refused.
- **stdio:** Set **`APIOME_MCP_API_KEY`** in the host's server config — stdio hosts such as Claude Desktop cannot attach a key to each request. It is read on stdio only, never over HTTP.
- **Per request (either transport):** a request's **`params._meta`** may carry the secret instead (`authorization`, `apiome_authorization`, `apiome_api_key`, or `api_key`), as documented in `mcp_auth.py`.
- **No HTTP sessions:** `/mcp` and `/agent/mcp` are stateless. The server issues no `Mcp-Session-Id` (one a client sends is ignored), keeps nothing between requests, and answers `GET` with `405`.
- **Storage:** Keys live in **`apiome.mcp_api_keys`**; secrets are verified with **SHA-256 then bcrypt**, once per request by the gate, then reused by every tool's **`Depends(require_mcp_auth)`**. Scope is JSON (`tenants`, `projects` UUID lists) parsed into **`Scope`**.
- **Scopes:** **`Scope.allows(tenant_id, project_id)`** combines with revision visibility (`authorize_spec` / SQL predicates). Details: [API key read scope](#api-key-read-scope) below and [**CONFIGURATION.md**](docs/CONFIGURATION.md).

---

## Deployment

### Local (uv)

Use **[uv](https://docs.astral.sh/uv/)** with **Python ≥ 3.11**. Env files are read from **`.env`** in the **current working directory**—run from **`apiome-mcp/`**.

**Database**

- **Option A — Docker from repo root** (Postgres + migrations only):

  ```bash
  docker compose up -d postgres && docker compose run --rm migrate
  ```

  With default compose credentials, set **`APIOME_MCP_DATABASE_URL`** to  
  `postgresql://postgres:apiome_local_dev@localhost:5432/apiome`

- **Option B:** Any Postgres URI that already has Apiome migrations applied.

**Install and run**

```bash
cd apiome-mcp
uv sync
cp .env.example .env
```

Edit **`.env`**: **`APIOME_MCP_DATABASE_URL`**, **`APIOME_MCP_INTERNAL_SECRET`** (minimum **16** characters). All **`APIOME_MCP_*`** variables are documented in **[docs/CONFIGURATION.md](docs/CONFIGURATION.md)**.

```bash
uv run apiome-mcp serve --transport stdio
# or
uv run apiome-mcp serve --transport http
```

Stop with **Ctrl+C** or **`SIGTERM`** (HTTP shuts down gracefully).

### Docker Compose (Postgres + migrations + MCP image)

From the **repository root**, **`docker compose up --build --wait`** starts Postgres 16 (persistent volume), runs **`migrate`** once, then the MCP service on port **`8765`** by default. Overrides: [**`docker-compose.env.example`**](../docker-compose.env.example).

### Container image

Multi-stage **`Dockerfile`** in this directory: build from repo root with  
**`docker build -f apiome-mcp/Dockerfile .`**. Includes non-root user, **`GET /health`**, and **`HEALTHCHECK`**.

CI (**`.github/workflows/apiome-mcp.yml`**) builds the image on every pull request and smoke-tests it against a migrated
database: **`scripts/image_smoke.py`** seeds an MCP API key with the image's own code, then sends **`initialize`** and
**`tools/list`**. Pushes to **`main`** publish **`:<version>`**, **`:latest`** and **`:<sha>`**; pushes to **`develop`**
publish **`:develop`**, **`:<version>-dev.<sha12>`** and **`:<sha>`**.

### Tests

**`uv run pytest`** from **`apiome-mcp/`**. Tests marked **`requires_database`** (**`tests/test_spec_tools_db.py`**,
**`tests/test_ci_postgres_service.py`**) need **`APIOME_MCP_TEST_DATABASE_URL`** to name a migrated, disposable database
with **`pgvector`**, and skip without it:

```bash
createdb apiome_mcp_test
node ../apiome-db/dist/cli.js migrate --database-url postgresql://localhost/apiome_mcp_test
APIOME_MCP_TEST_DATABASE_URL=postgresql://localhost/apiome_mcp_test uv run pytest
```

CI runs the suite on Python 3.11 and 3.12 (the image's) against such a database, with
**`APIOME_MCP_DB_TESTS_REQUIRED=1`**: a skipped **`requires_database`** test fails the run.

---

## Configuration

Full reference: **[docs/CONFIGURATION.md](docs/CONFIGURATION.md)** (defaults, bounds, required variables)—aligned with **`apiome_mcp.settings.Settings`**.

---

## API key read scope

`apiome.mcp_api_keys.scope_json` stores **`{"tenants": [...], "projects": [...]}`** (UUID strings). The Python type is **`apiome_mcp.scope.Scope`**: empty **`tenants`** means any tenant; empty **`projects`** means any project within the tenant constraint; **`Scope.allows(tenant_id, project_id)`** gates reads. Parse payloads with **`parse_scope_json`**.

---

## Logging

Logs go to **stderr** as one JSON object per line (**structlog**): **`timestamp`** (UTC ISO-8601), **`level`**, **`event`**, **`request_id`**, **`tool_name`**. Verbosity: **`APIOME_MCP_LOG_LEVEL`** (`DEBUG` … `CRITICAL`).

---

## Roadmap documentation

Links below are relative to this directory (`apiome-mcp/`).

### MCP planning

- [Planned Roadmap — MCP Server (FastMCP + Postgres)](../docs/PLANNED_ROADMAP_MCP.md)
- [Model Context Protocol (MCP) Server Roadmap](../docs/PLANNED_FEATURE_ROADMAP_MCP.md)
- [Planned Feature Roadmap — AI](../docs/PLANNED_FEATURE_ROADMAP_AI.md)

### Product hubs

- [Current Roadmap](../docs/CURRENT_ROADMAP.md)
- [Feature Roadmap](../docs/FEATURE_ROADMAP.md)
- [Roadmap offerings inventory](../docs/ROADMAP_OFFERINGS_INVENTORY.md)
- [Planned features](../docs/PLANNED_FEATURES.md)

### Finished / archived roadmap

- [Planned Feature Roadmap — Versioning (finished)](../docs/finished/PLANNED_FEATURE_ROADMAP_VERSIONING.md)

### Package-specific

- [apiome-ui — Planned Feature Roadmap — Paths](../docs/archive/apiome-ui/PLANNED_FEATURE_ROADMAP_PATHS.md)
- [apiome-browse — Feature Roadmap](../apiome-browse/FEATURE_ROADMAP.md)

### Future themed roadmaps (`docs/`)

- [Future — Academy](../docs/FUTURE_FEATURE_ROADMAP_ACADEMY.md)
- [Future — AI](../docs/FUTURE_FEATURE_ROADMAP_AI.md)
- [Future — Analytics](../docs/FUTURE_FEATURE_ROADMAP_ANALYTICS.md)
- [Future — API keys](../docs/FUTURE_FEATURE_ROADMAP_API_KEYS.md)
- [Future — Architect](../docs/FUTURE_FEATURE_ROADMAP_ARCHITECT.md)
- [Future — Automation](../docs/FUTURE_FEATURE_ROADMAP_AUTOMATION.md)
- [Future — Browser](../docs/FUTURE_FEATURE_ROADMAP_BROWSER.md)
- [Future — Canvas](../docs/FUTURE_FEATURE_ROADMAP_CANVAS.md)
- [Future — Code generation](../docs/FUTURE_FEATURE_ROADMAP_CODE_GENERATION.md)
- [Future — Collaboration](../docs/FUTURE_FEATURE_ROADMAP_COLLABORATION.md)
- [Future — Contracts](../docs/FUTURE_FEATURE_ROADMAP_CONTRACTS.md)
- [Future — Copilot](../docs/FUTURE_FEATURE_ROADMAP_COPILOT.md)
- [Future — Dashboard](../docs/FUTURE_FEATURE_ROADMAP_DASHBOARD.md)
- [Future — Database](../docs/FUTURE_FEATURE_ROADMAP_DATABASE.md)
- [Future — DevEx](../docs/FUTURE_FEATURE_ROADMAP_DEVEX.md)
- [Future — Diff](../docs/FUTURE_FEATURE_ROADMAP_DIFF.md)
- [Future — Enterprise hub](../docs/FUTURE_FEATURE_ROADMAP_ENTERPRISE_HUB.md)
- [Future — Gateway](../docs/FUTURE_FEATURE_ROADMAP_GATEWAY.md)
- [Future — Git-like](../docs/FUTURE_FEATURE_ROADMAP_GITLIKE.md)
- [Future — Git-like improvements](../docs/FUTURE_FEATURE_ROADMAP_GITLIKE_IMPROVEMENTS.md)
- [Future — Governance](../docs/FUTURE_FEATURE_ROADMAP_GOVERNANCE.md)
- [Future — Import](../docs/FUTURE_FEATURE_ROADMAP_IMPORT.md)
- [Future — Insights](../docs/FUTURE_FEATURE_ROADMAP_INSIGHTS.md)
- [Future — Integrations](../docs/FUTURE_FEATURE_ROADMAP_INTEGRATIONS.md)
- [Future — Linting](../docs/FUTURE_FEATURE_ROADMAP_LINTING.md)
- [Future — Localization](../docs/FUTURE_FEATURE_ROADMAP_LOCALIZATION.md)
- [Future — Mock server](../docs/FUTURE_FEATURE_ROADMAP_MOCK_SERVER.md)
- [Future — Monetization](../docs/FUTURE_FEATURE_ROADMAP_MONETIZATION.md)
- [Future — Monitoring](../docs/FUTURE_FEATURE_ROADMAP_MONITORING.md)
- [Future — Mobile SDK](../docs/FUTURE_FEATURE_ROADMAP_MOBILE_SDK.md)
- [Future — Multi-protocol](../docs/FUTURE_FEATURE_ROADMAP_MULTI_PROTOCOL.md)
- [Future — Nginx](../docs/FUTURE_FEATURE_ROADMAP_NGINX.md)
- [Future — Offline](../docs/FUTURE_FEATURE_ROADMAP_OFFLINE.md)
- [Future — Package manager](../docs/FUTURE_FEATURE_ROADMAP_PACKAGE_MANAGER.md)
- [Future — Paths first](../docs/FUTURE_FEATURE_ROADMAP_PATHS_FIRST.md)
- [Future — Paths second](../docs/FUTURE_FEATURE_ROADMAP_PATHS_SECOND.md)
- [Future — Playground](../docs/FUTURE_FEATURE_ROADMAP_PLAYGROUND.md)
- [Future — Portal](../docs/FUTURE_FEATURE_ROADMAP_PORTAL.md)
- [Future — Predict](../docs/FUTURE_FEATURE_ROADMAP_PREDICT.md)
- [Future — Profile](../docs/FUTURE_FEATURE_ROADMAP_PROFILE.md)
- [Future — Roles](../docs/FUTURE_FEATURE_ROADMAP_ROLES.md)
- [Future — Schema showcase](../docs/FUTURE_FEATURE_ROADMAP_SCHEMA_SHOWCASE.md)
- [Future — Security](../docs/FUTURE_FEATURE_ROADMAP_SECURITY.md)
- [Future — Shield](../docs/FUTURE_FEATURE_ROADMAP_SHIELD.md)
- [Future — Template marketplace](../docs/FUTURE_FEATURE_ROADMAP_TEMPLATE_MARKETPLACE.md)
- [Future — Templates](../docs/FUTURE_FEATURE_ROADMAP_TEMPLATES.md)
- [Future — Tenancy](../docs/FUTURE_FEATURE_ROADMAP_TENANCY.md)
- [Future — Test lab](../docs/FUTURE_FEATURE_ROADMAP_TEST_LAB.md)
- [Future — Testing](../docs/FUTURE_FEATURE_ROADMAP_TESTING.md)
- [Future — UI](../docs/FUTURE_FEATURE_ROADMAP_UI.md)
- [Future — Validation](../docs/FUTURE_FEATURE_ROADMAP_VALIDATION.md)
