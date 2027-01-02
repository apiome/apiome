-- What a workspace did on a day, where nothing else records it (OPS-1.24, #8199).
--
-- The Adoption counts (apiome-rest, app/adoption.py) call a workspace active in a week when it did
-- something on at least two different days. Imports, exports, mock requests and contract runs are read
-- from the tables that hold them. Three things left no record a day could be read from:
--
--   * quality_score: somebody opened a quality report (REST);
--   * library:       somebody listed the projects or the API Library (REST);
--   * mcp_question:  the API Library answered a question over MCP (apiome-mcp).
--
-- workspace_activity_day holds one row for each workspace, UTC day and action, with how many times.
-- The services count in memory and add to the row every few seconds, so no request waits for it.
-- No person, key, project or question is in it. Rows are small (at most three a workspace a day) and
-- are kept: they go with their workspace.
--
-- Grants:
--   * apiome_mcp (V517) may add to the table (an INSERT … ON CONFLICT reads the row it adds to).
--   * apiome_product_use (V525) may read it.
--
-- Lock impact: CREATE TABLE / CREATE INDEX on a new, empty table, and catalog changes. Nothing waits.
--
-- Rollback notes (roll apiome-rest and apiome-mcp back first: both write the table):
--   DROP TABLE IF EXISTS apiome.workspace_activity_day;
--   The days recorded since the release are lost with the table.

SET search_path TO apiome, public;

CREATE TABLE IF NOT EXISTS apiome.workspace_activity_day (
    tenant_id uuid   NOT NULL REFERENCES apiome.tenants(id) ON DELETE CASCADE,
    day       date   NOT NULL,
    action    text   NOT NULL,
    times     bigint NOT NULL DEFAULT 1,
    CONSTRAINT workspace_activity_day_pkey PRIMARY KEY (tenant_id, day, action),
    CONSTRAINT workspace_activity_day_action_ck CHECK (action IN ('quality_score', 'library', 'mcp_question')),
    CONSTRAINT workspace_activity_day_times_ck CHECK (times > 0)
);

-- The counts read a range of days, whatever the workspace.
CREATE INDEX IF NOT EXISTS workspace_activity_day_day_idx
    ON apiome.workspace_activity_day (day);

COMMENT ON TABLE apiome.workspace_activity_day IS
    'OPS-1.24 (#8199): how many times a workspace did one thing on one UTC day, for the Adoption counts. '
    'action is quality_score (a quality report opened), library (the projects or the API Library listed) '
    'or mcp_question (a question answered over MCP). Counts only: no person, key or project.';

GRANT SELECT, INSERT, UPDATE (times) ON apiome.workspace_activity_day TO apiome_mcp;

GRANT SELECT (tenant_id, day, action, times) ON apiome.workspace_activity_day TO apiome_product_use;
