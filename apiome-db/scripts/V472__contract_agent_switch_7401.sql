-- Agents may start contract runs — SCT-5.6 (#7401).
--
-- The Contracts MCP tools read contracts and check payloads for any workspace whose key owner has the
-- permission; `contract_run_start` (a run is stored, so it is a write) is refused unless the workspace
-- allows agents to start runs. The switch lives in `contract_settings` beside the run retention and is
-- OFF by default — a workspace with no row, and every existing row, keeps agents from starting runs.
-- The settings route and page (SCT-6.8) expose it; until they ship it is set in the database.
--
-- Online: one column with a constant default.
--
-- Rollback notes:
--   ALTER TABLE apiome.contract_settings DROP COLUMN IF EXISTS agent_run_start;

SET search_path TO apiome, public;

ALTER TABLE contract_settings
    ADD COLUMN IF NOT EXISTS agent_run_start BOOLEAN NOT NULL DEFAULT FALSE;

COMMENT ON COLUMN contract_settings.agent_run_start IS
    'Whether an MCP-connected agent may start a run of a saved contract (contract_run_start). Off by default.';
