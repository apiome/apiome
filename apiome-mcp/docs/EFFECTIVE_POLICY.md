# Effective MCP tool policy (MTG-1.4)

Ceiling, tenant defaults, and per-key grants resolve to **one boolean per
tool** via a shared pure function in `apiome-rest`
(`app.mcp_effective_policy`). `apiome-mcp` re-exports the same helpers
from `apiome_mcp.effective_policy` so REST “preview effective” and the
`tools/call` gate (MTG-2.2 / `CapabilityCallGateMiddleware`) cannot disagree.

## Formula

```
effective(tool) =
    tool ∈ registry
    AND tool ∈ tenant.ceiling
    AND (
          key.mode == inherit  → tool ∈ tenant.default_enable_set
          OR key.mode == explicit → tool ∈ key.enabled_tools
        )
```

Precedence is left-to-right AND. Ceiling always wins over an explicit
key grant.

## Tenant `default_mode`

| Mode | Missing tool row | Tool rows present |
|------|------------------|-------------------|
| `all` | Full registry (ceiling + defaults); **rows ignored** | Ignored |
| `inherit_registry` | In ceiling + default-enabled | Use `in_ceiling` / `default_enabled` |
| `explicit` | Out of both sets | Use flags |

Unseeded tenants (`tenant is None`) behave as `default_mode=all`
(legacy default). After MTG-1.5 (V163), every existing tenant is seeded
with `default_mode=all`; missing-policy handling remains for safety.

## Call flow

```mermaid
flowchart TD
  REQ[tools/call tool=T] --> AUTH{Valid MCP API key?}
  AUTH -->|no| REFUSE[Key gate refuses: isError result, MCP API key required]
  AUTH -->|yes| LOAD[Load tenant policy + key grants from DB]
  LOAD --> RES[MTG-1.4 effective resolver]
  RES -->|T enabled| RUN[Execute tool handler]
  RES -->|T disabled| DENY[MCP ToolError capability_disabled + MTG-2.4 audit]
  LIST[tools/list] --> LAUTH{Valid MCP API key?}
  LAUTH -->|no| REFUSE
  LAUTH -->|yes| FULL[Return full registry — MTG-2.1]
```

`LOAD` is **per call** (MTG-2.5): lag budget `0` — no process cache. See
**[POLICY_FRESHNESS.md](POLICY_FRESHNESS.md)**.

`tools/list` stays unfiltered (MTG-2.1) — see **[LIST_ALWAYS.md](LIST_ALWAYS.md)**.
Do not reuse AGX-3.1 list-filtering on this path — **[AGX_COORDINATION.md](AGX_COORDINATION.md)**.
There are no anonymous callers: the key gate (`catalog_key_gate.py`) refuses a
request without a valid key before this resolver runs. The MTG-2.3 anonymous
policy is superseded — **[ANONYMOUS_CALL_POLICY.md](ANONYMOUS_CALL_POLICY.md)**.
Authenticated denials use stable message token `capability_disabled` (tool name +
tenant-admin guidance; no secret key material). Each authenticated denial also
schedules an append-only row in `apiome.mcp_capability_denials` (MTG-2.4 / #4773:
key_id, tenant_id, tool_id, at, transport, DenyReason — never tool arguments).

## API surface

| Helper | Use |
|--------|-----|
| `is_tool_effectively_enabled` | MCP call gate (authenticated) |
| `resolve_tool_anonymous` / `is_tool_anonymously_allowed` | Not used by the MCP server since the key gate (kept for REST parity) |
| `preview_effective_tools` | REST/admin effective table |
| `resolve_tool_effective` | Same decision + first `DenyReason` |
| `tool_in_ceiling` / `tool_in_default_enable_set` / `tool_in_anonymous_enable_set` | Building / debugging sets |

Snapshots: `TenantMcpPolicySnapshot` (includes `allow_anonymous_mcp`),
`KeyCapabilitySnapshot`, `TenantToolFlags` (includes `anonymous_enabled`).
