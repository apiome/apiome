-- MCP is read-only: the switches and grants of the two tools that wrote are gone (#8127, REL-25).
--
-- `contract_run_start` and `pact.record_deployment` are no longer MCP tools
-- (docs/decisions/0002-mcp-is-read-only.md). This migration removes what only they used:
--
--   1. `contract_settings.agent_run_start` (V472) and `pact_contract_settings.agent_record` (V457), the
--      switches that let an agent call them.
--   2. Their ids in the MCP tool policies (`tenant_mcp_policy_tools`) and in the tool lists of MCP API keys
--      (`mcp_api_keys.enabled_tools`). An id left there names no tool, so saving the policy or the key again
--      with it would be refused. An explicit key left with no tools stays explicit and may call none; it
--      never falls back to the workspace's defaults.
--
-- Contract runs, deployments and audit rows stay as they are. REST and the CLI start runs and record
-- deployments as before.
--
-- Lock impact: ACCESS EXCLUSIVE on contract_settings and pact_contract_settings, SHARE ROW EXCLUSIVE on
-- mcp_api_keys, each for a moment. The columns are dropped in the catalog only (no rewrite); the policy and
-- key tables are scanned once and hold a few rows per workspace.
--
-- Rollback notes (the switches come back off; the removed policy and key entries do not come back):
--   ALTER TABLE apiome.contract_settings ADD COLUMN agent_run_start BOOLEAN NOT NULL DEFAULT FALSE;
--   ALTER TABLE apiome.pact_contract_settings ADD COLUMN agent_record BOOLEAN NOT NULL DEFAULT FALSE;
--   Then roll apiome-rest, apiome-mcp and apiome-ui back.

SET search_path TO apiome, public;

-- ─── 1. The switches ─────────────────────────────────────────────────────────

ALTER TABLE contract_settings DROP COLUMN IF EXISTS agent_run_start;
ALTER TABLE pact_contract_settings DROP COLUMN IF EXISTS agent_record;

-- ─── 2. The stored tool ids ──────────────────────────────────────────────────

DELETE FROM tenant_mcp_policy_tools
WHERE  tool_id IN ('contract_run_start', 'pact.record_deployment');

-- The ceiling trigger checks a key's whole list again on every change. A list only gets shorter here, and a
-- key whose other tools were taken out of the ceiling since it was saved must not stop the migration.
ALTER TABLE mcp_api_keys DISABLE TRIGGER trg_mcp_api_keys_capability_ceiling;

UPDATE mcp_api_keys
SET    enabled_tools = enabled_tools - 'contract_run_start' - 'pact.record_deployment'
WHERE  enabled_tools ?| ARRAY['contract_run_start', 'pact.record_deployment'];

ALTER TABLE mcp_api_keys ENABLE TRIGGER trg_mcp_api_keys_capability_ceiling;
