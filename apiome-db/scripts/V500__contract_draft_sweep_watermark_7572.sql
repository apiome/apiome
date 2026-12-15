-- A change-driven draft sweep for automatic contracts (#7572).
--
-- SCT-3.4 (#7388, V470) queues a contract run when a draft's content stamp moves. Its selection
-- joined every `latest-published` / `every-version` contract to every unpublished version of its
-- project, probed `contract_run_queue` once per pair, and only then dropped the pairs whose stamp
-- had not moved. Its cost grew with automatic contracts × drafts on every tick, even when nothing
-- had changed. apiome-rest now only looks at the pairs that can be due
-- (`app.contract_automation.enqueue_draft_changes`):
--
--   * revisions whose content changed since the sweep's watermark — this script records when;
--   * automatic contracts created or edited since the watermark (their drafts get a baseline).
--
-- Three changes:
--
--   version_content_changes — when each revision was created or its `content_stamp` (COA-5.2,
--                             V403 / V427) last moved. An AFTER INSERT / UPDATE trigger on
--                             `versions` keeps it. It is a table of its own, not a `versions`
--                             column, so `versions` and its content-stamp trigger are left as they
--                             are. Revisions not changed since this script have no row; the sweep
--                             saw all of them before.
--   contract_draft_sweep    — one row: the sweep's watermark. The sweep looks at changes from
--                             LEAST(watermark, now − debounce − look-back), so a change whose
--                             transaction committed late, or a pair held back by the debounce, is
--                             still looked at. It moves only after a pass its batch limit did not
--                             cut short.
--   idx_contract_automatic_updated_at — automatic contracts by `updated_at`.
--
-- Online: two new tables (empty) and one partial index; `versions` is not altered or rewritten. The
-- first pass looks at every pair once, as before, and sets the watermark.
--
-- Lock impact: CREATE TRIGGER takes a SHARE ROW EXCLUSIVE lock on apiome.versions for an instant.
-- CREATE INDEX takes a SHARE lock on apiome.contract for the build, blocking writes to it for that
-- time; the index is partial and holds the automatic contracts only. On a large deployment build
-- it ahead with
--   CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_contract_automatic_updated_at
--     ON apiome.contract (updated_at)
--     WHERE deleted_at IS NULL AND version_policy IN ('latest-published', 'every-version');
-- and this script then finds it in place. Every revision write that moves the content stamp now
-- also upserts one row of version_content_changes (once per revision per transaction, as the stamp).
--
-- Rollback notes: apiome-rest of this release reads both tables, so roll it back first.
--   DROP TRIGGER IF EXISTS trg_versions_content_changed ON apiome.versions;
--   DROP FUNCTION IF EXISTS apiome.record_version_content_change();
--   DROP INDEX IF EXISTS apiome.idx_contract_automatic_updated_at;
--   DROP TABLE IF EXISTS apiome.contract_draft_sweep, apiome.version_content_changes;

SET search_path TO apiome, public;

-- ---------------------------------------------------------------------------------------------------
-- 1. version_content_changes — when a revision's content last changed
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS apiome.version_content_changes (
    version_id UUID PRIMARY KEY REFERENCES apiome.versions(id) ON DELETE CASCADE,
    changed_at TIMESTAMP WITH TIME ZONE NOT NULL
);

-- The sweep's read: revisions changed since a point in time.
CREATE INDEX IF NOT EXISTS idx_version_content_changes_changed_at
    ON apiome.version_content_changes (changed_at);

COMMENT ON TABLE apiome.version_content_changes IS
    'When each revision was created or its content_stamp last moved (#7572); no row when unchanged since V500. Drives the contract draft sweep.';
COMMENT ON COLUMN apiome.version_content_changes.changed_at IS
    'clock_timestamp() of the write that created the revision or moved its content_stamp';

-- clock_timestamp(), not now(): a long transaction records the change when it happens, so the time
-- a change waits for its commit stays short next to the sweep's look-back.
CREATE OR REPLACE FUNCTION apiome.record_version_content_change()
RETURNS trigger
LANGUAGE plpgsql
AS $fn$
BEGIN
    INSERT INTO apiome.version_content_changes (version_id, changed_at)
    VALUES (NEW.id, clock_timestamp())
    ON CONFLICT (version_id) DO UPDATE SET changed_at = EXCLUDED.changed_at;
    RETURN NULL;
END
$fn$;

COMMENT ON FUNCTION apiome.record_version_content_change() IS
    'Records in version_content_changes when a revision is created or its content_stamp moves (#7572).';

-- An AFTER trigger sees the row as stored, after `trg_content_stamp` (BEFORE UPDATE) moved the
-- stamp. The UPDATE's WHEN skips every write that leaves the stamp alone.
DROP TRIGGER IF EXISTS trg_versions_content_changed ON apiome.versions;
CREATE TRIGGER trg_versions_content_changed
    AFTER UPDATE ON apiome.versions
    FOR EACH ROW
    WHEN (NEW.content_stamp IS DISTINCT FROM OLD.content_stamp)
    EXECUTE FUNCTION apiome.record_version_content_change();
DROP TRIGGER IF EXISTS trg_versions_content_created ON apiome.versions;
CREATE TRIGGER trg_versions_content_created
    AFTER INSERT ON apiome.versions
    FOR EACH ROW
    EXECUTE FUNCTION apiome.record_version_content_change();

-- ---------------------------------------------------------------------------------------------------
-- 2. The sweep's second source: automatic contracts created or edited since the watermark
-- ---------------------------------------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_contract_automatic_updated_at
    ON apiome.contract (updated_at)
    WHERE deleted_at IS NULL AND version_policy IN ('latest-published', 'every-version');

COMMENT ON INDEX apiome.idx_contract_automatic_updated_at IS
    'Live automatic contracts by last edit: the contract draft sweep baselines their drafts (#7572)';

-- ---------------------------------------------------------------------------------------------------
-- 3. contract_draft_sweep — the sweep's watermark (one row)
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS apiome.contract_draft_sweep (
    -- Always true: the table holds one row.
    id BOOLEAN PRIMARY KEY DEFAULT TRUE
        CONSTRAINT contract_draft_sweep_one_row CHECK (id),
    -- Changes from here on (less the look-back) are looked at by the next pass.
    watermark TIMESTAMP WITH TIME ZONE NOT NULL,
    swept_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);

COMMENT ON TABLE apiome.contract_draft_sweep IS
    'The contract draft sweep''s watermark: one row, moved after each pass that was not cut short (#7572)';
COMMENT ON COLUMN apiome.contract_draft_sweep.watermark IS
    'When the last complete pass started; the next pass looks at drafts and contracts changed since (less its look-back)';
