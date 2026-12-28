---
title: "MCP quick-start"
description: "Connect Claude Desktop or an IDE to published specs over MCP."
sidebar_position: 6
tags: [mcp]
---

The Apiome **MCP server** exposes your **published OpenAPI specs** to MCP hosts (Claude Desktop,
IDEs, automation). It is **read-only**: it lists, searches, and returns published documents and
fragments. **Every request needs an MCP API key** — there is no anonymous access. A key reads the
**public** specs and the **in-scope private** specs of its tenant.

Full reference: the [MCP tools](./mcp/tools.md), [resources](./mcp/resources.md) and
[prompts](./mcp/prompts.md) pages.

---

## Why MCP only reads

Every tool here reads, checks or exports. None changes your workspace, and no setting adds one that
does. **Anything that writes goes through the [REST API](./api-reference.md) or the
[CLI](./cli-quickstart.md)**: starting a contract run or recording a deployment, for example.

This is a principle, not a missing feature. A chat bot can be talked into doing harm. Its request then
arrives with a valid key, and a valid key has to be obeyed: Apiome cannot tell it from an honest one.
So MCP offers nothing harmful to obey.

- **Give an agent an MCP key and no other key.** The owner of a key answers for what is done with it,
  and an agent that holds a REST API key can write.
- **Reading has a risk too.** A bot can repeat whatever its key can read. Give it a key that sees no
  more than the people who talk to it may see.

**Apiome keeps its own log of what is read, and that is not a write.** Reading a private version adds an
entry to the access audit. Exporting a version (`version.export`) makes temporary files to download and
adds a line to the [export history](../ship/export-studio.mdx#export-history). An agent cannot turn
either log off, or change an API, a setting or a deployment through it. An export over MCP cannot be
delivered anywhere either: the files only go back to the agent.

## 1. Get an MCP API key (required)

A tenant administrator creates MCP keys on **API keys** (`/ade/dashboard/api-keys`): **click
“Create MCP key”**, give it a **Label**, and copy the key when it is shown — it is stored hashed and
shown only once. The same keys are also listed under **Tenants → Manage → Per-key capabilities**.
See [API keys](../workspace/api-keys.mdx).

Without a key a host cannot connect: over HTTP the server refuses the `initialize` handshake too, with
*MCP API key required*. On stdio a host connects, but listing and calling tools is refused the same way.

Over HTTP the server is stateless. It issues no `Mcp-Session-Id` and has no session to expire, so a
host keeps working when the server restarts. A `GET` for a server event stream answers `405`.

Tenant admins also govern **which tools that key may call** (ceiling, defaults, and per-key
capabilities). Listing the API Library is never filtered by those settings — see
[Governed keys: list vs call](#governed-keys-list-vs-call).

## 2. Connect a host

The server speaks two transports. For connecting to an already-running Apiome, **streamable
HTTP** is the simplest.

### Streamable HTTP (recommended)

The server's MCP endpoint is `http://<host>:8765/mcp` (default port **8765**). Point your host at
that URL and send the key as a bearer token on every request:

```
URL:     http://localhost:8765/mcp
Header:  Authorization: Bearer <your-mcp-api-key>
```

Liveness check (no auth, no DB): `GET http://localhost:8765/health`.

### stdio (local / self-hosted)

For hosts that launch the server as a subprocess. The server connects **directly to Postgres**, so
it needs the database URL and an internal secret — and, because a stdio host cannot attach a key to
each request, the MCP key in `APIOME_MCP_API_KEY`:

```jsonc
// Claude Desktop — claude_desktop_config.json
{
  "mcpServers": {
    "apiome": {
      "command": "uv",
      "args": ["run", "apiome-mcp", "serve", "--transport", "stdio"],
      "env": {
        "APIOME_MCP_DATABASE_URL": "postgresql://user:pass@localhost:5432/apiome",
        "APIOME_MCP_INTERNAL_SECRET": "<16+ character secret>",
        "APIOME_MCP_API_KEY": "<your-mcp-api-key>"
      }
    }
  }
}
```

`APIOME_MCP_API_KEY` is read on stdio only — over HTTP every caller sends its own key. A host that
can set per-request metadata may instead pass the key in the JSON-RPC `_meta` (e.g. `api_key`).

## 3. Run the server yourself (for HTTP transport)

```bash
cd apiome-mcp
uv sync
uv run apiome-mcp serve --transport http --host 0.0.0.0 --port 8765
```

Required env (see `apiome-mcp/.env.example`): `APIOME_MCP_DATABASE_URL`,
`APIOME_MCP_INTERNAL_SECRET` (≥16 chars). Host/port default to `127.0.0.1:8765` and can be set
with `APIOME_MCP_HTTP_HOST` / `APIOME_MCP_HTTP_PORT`. Connection pools, session timeouts, key
caching and the batched audit writer have their own settings. They are listed in
[The MCP server's database work per call](../admin/operating-apiome.mdx#the-mcp-servers-database-work-per-call). The local `docker compose up` already
brings the MCP server up on `:8765`.

## Tools available to the host

The server's tools — `ping`, `project.list` and the `spec.*` family for listing, describing,
exporting and searching published specs — are listed with every parameter in the generated
[MCP tools reference](./mcp/tools.md). Semantic search (`spec.search_semantic`) needs
`APIOME_MCP_OPENAI_API_KEY` on the server.

## Governed keys: list vs call

API Library MCP separates **discovery** from **invocation**:

| Operation | Behavior |
|---|---|
| `tools/list` | Needs a valid key, then **always** returns the full live registry. Tenant ceiling, defaults, and per-key enable-sets **never** hide tools from the list. |
| `tools/call` | Needs a valid key, and is allowed only when the tool is enabled for it. That means: tool ∈ tenant ceiling **and** (key inherits tenant defaults **or** tool ∈ the key’s explicit enable-set). |

Seeing a tool in the host’s tool picker does **not** mean the key can invoke it. A denied call returns a
stable `capability_disabled` error (for example: *Tool 'spec.search' is disabled for this API key.
A tenant admin must enable it before it can be called.*) — never secret key material.

### How to request enablement

1. Ask a **tenant administrator** for the tenant that owns the MCP key.
2. The admin opens **Dashboard → Tenants** (`/ade/dashboard/tenants`) and expands **MCP Settings**.
3. There they can raise the tenant **ceiling / defaults** (toolset or per-tool toggles) and, when
   needed, set the key’s capabilities to **inherit** those defaults or an **explicit** enable-set.

Non-admins can browse the same panel read-only; only tenant admins can save changes. For scripted
break-glass flows, use `apiome mcp policy` / `apiome mcp key capabilities` (see
the [CLI reference](./cli/mcp.md)).

Operator-depth ADRs: `LIST_ALWAYS.md`,
`EFFECTIVE_POLICY.md`,
`AGX_COORDINATION.md` (API Library MCP vs agent tools).

A name the server has no tool for is refused with *Tool '…' is not registered*. No administrator can
enable it.

## Verify

Call `ping` from your host — it returns the service version and confirms Postgres reachability. Then
`spec.list` should return the published specs (including the seeded `petstore-sample` if you loaded
the dev seed). This is the same query the [Golden Path](../getting-started/index.mdx) runs at its MCP step.
On a stack with the dev seed, the MCP API key is
`sk_devseed00000000000000000000000000000000000000000000000000000000`, the same secret as the seeded
REST key.

If a later tool call fails with `capability_disabled`, use
[Governed keys: list vs call](#governed-keys-list-vs-call) and **Tenants → MCP Settings** to enable it.

## Related

- [MCP reference](./mcp/index.mdx) — every tool, resource and prompt, generated from the server
- [Publish a version](../ship/publish-a-version.md) — only published specs are visible over MCP
- [Browse published specs](../ship/browse-published-specs.md) — the same API Library, in the UI
- **Tenants → MCP Settings** (`/ade/dashboard/tenants`) — tenant ceiling, defaults, and per-key call grants
