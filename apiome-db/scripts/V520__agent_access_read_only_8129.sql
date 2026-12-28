-- Agent access is read-only: a toolset never exposes a write operation (#8129, REL-26).
--
-- docs/decisions/0002-mcp-is-read-only.md covers Agent access too, where an agent calls a customer's own API
-- through Apiome's MCP endpoint. Until now a write operation was off at first, and anyone who may manage the
-- toolset could confirm it and switch it on (V270, rule 4). This migration:
--
--   1. switches off every write operation that is on. **Agent calls to those tools stop working.** The rows
--      stay, so the screen can still list the operations;
--   2. drops the confirmation (`write_confirmed_by`, `write_confirmed_at`) with its CHECK: there is nothing
--      left to confirm. Who confirmed what, and when, stays in `access_audit`
--      (`agent.toolset.tool.update`);
--   3. adds `agent_toolset_tools_read_only_ck`, so no statement can switch a write operation on again.
--
-- Read operations, agent keys, their allowlists, limits and usage are not touched. A key whose allowlist names
-- a write tool keeps the name; it never grants anything the toolset does not enable.
--
-- Lock impact: ACCESS EXCLUSIVE on agent_toolset_tools for a moment. The table is scanned twice and holds one
-- row per operation of a version with Agent Access; the columns are dropped in the catalog only.
--
-- Rollback notes (the operations switched off here do not come back on):
--   ALTER TABLE apiome.agent_toolset_tools DROP CONSTRAINT agent_toolset_tools_read_only_ck;
--   ALTER TABLE apiome.agent_toolset_tools
--     ADD COLUMN write_confirmed_by UUID REFERENCES apiome.users(id) ON DELETE SET NULL,
--     ADD COLUMN write_confirmed_at TIMESTAMPTZ;
--   Then add V270's agent_toolset_tools_write_confirmed_ck and roll apiome-rest, apiome-mcp and apiome-ui back.

SET search_path TO apiome, public;

-- ─── 1. Every write operation that is on goes off ────────────────────────────

UPDATE agent_toolset_tools
SET    enabled = false,
       write_confirmed_by = NULL,
       write_confirmed_at = NULL,
       updated_at = CURRENT_TIMESTAMP
WHERE  write_op AND enabled;

-- ─── 2. The confirmation ─────────────────────────────────────────────────────

ALTER TABLE agent_toolset_tools DROP CONSTRAINT IF EXISTS agent_toolset_tools_write_confirmed_ck;
ALTER TABLE agent_toolset_tools
    DROP COLUMN IF EXISTS write_confirmed_by,
    DROP COLUMN IF EXISTS write_confirmed_at;

-- ─── 3. No way back on ───────────────────────────────────────────────────────

ALTER TABLE agent_toolset_tools DROP CONSTRAINT IF EXISTS agent_toolset_tools_read_only_ck;
ALTER TABLE agent_toolset_tools
    ADD CONSTRAINT agent_toolset_tools_read_only_ck CHECK (NOT (write_op AND enabled));

COMMENT ON TABLE agent_toolset_tools IS
    'AGX-1.2 (#4530): one row per callable operation of a toolset''s version — whether it is '
    'exposed to agents. Only a read operation can be (#8129).';

COMMENT ON COLUMN agent_toolset_tools.write_op IS
    'True for an operation that is not shown to be a read (not GET/HEAD, not a GraphQL query). '
    'Never exposed to agents: agent_toolset_tools_read_only_ck.';
