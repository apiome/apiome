-- Quality history on the server: a snapshot every time an API is scored (QOT-1.1, #7923).
--
-- A version stores one captured score, grade and report (versions.quality_score / quality_grade /
-- quality_report, V124 + V160), and a re-score overwrites it. The trend the UI drew came from a
-- history kept in each person's browser, so two people saw different trends for the same API and
-- the server never knew a score went down. This script:
--
--   1. Adds apiome.quality_snapshot: one row each time a version is scored, written by apiome-rest
--      beside the versions.quality_* update (Database.set_version_quality_score). A row keeps the
--      score, the grade, the per-axis scores, the finding counts by severity and by rule, the
--      report fingerprint, the style guide (and its revision) and the policy pack it was scored
--      against, who or what scored it (`source`, `actor_id`), and its coverage: the rules that
--      applied, ran, were skipped or errored, and the share of operations, schemas and parameters
--      the rules examined. A snapshot whose rules errored is `incomplete`.
--   2. Backfills one snapshot per live version that has a stored score, from versions.quality_*,
--      with source 'backfill'. The style-guide and policy versions such a score was taken under
--      were never recorded, so `rules_versions_known` is false and `coverage` is NULL on them.
--   3. Adds purge_quality_snapshots(): batched, oldest first, never the newest snapshot of a
--      version, so the latest score and "as of" reads survive retention.
--
-- Snapshots are written once and never updated. A change to a style guide or policy adds no
-- snapshot and changes none on record: the line shows the scores as recorded.
--
-- Lock impact:
--   * CREATE TABLE / CREATE INDEX on a new, empty table take locks nothing else waits on.
--   * The backfill reads apiome.versions and apiome.projects (ACCESS SHARE, no writer blocked) and
--     inserts one row per scored live version into the new table, in one statement. It is
--     idempotent: a version that already has a snapshot is skipped, so a re-run inserts nothing.
--     On a copy of production, time the INSERT before the release: its cost is one sequential read
--     of versions plus one insert per scored version.
--
-- Rollback notes:
--   DROP FUNCTION IF EXISTS apiome.purge_quality_snapshots(INTEGER, INTEGER, TIMESTAMPTZ);
--   DROP TABLE IF EXISTS apiome.quality_snapshot;
--   The history recorded since the release is lost with the table; versions.quality_* are
--   untouched. Roll apiome-rest and apiome-ui back first: this release writes and reads the table.

SET search_path TO apiome, public;

CREATE TABLE IF NOT EXISTS apiome.quality_snapshot (
    id                      uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id               uuid        NOT NULL REFERENCES apiome.tenants (id) ON DELETE CASCADE,
    project_id              uuid        NOT NULL REFERENCES apiome.projects (id) ON DELETE CASCADE,
    version_id              uuid        NOT NULL REFERENCES apiome.versions (id) ON DELETE CASCADE,
    taken_at                timestamptz NOT NULL DEFAULT now(),
    source                  text        NOT NULL,
    actor_id                uuid        REFERENCES apiome.users (id) ON DELETE SET NULL,
    score                   smallint    NOT NULL,
    grade                   text        NOT NULL,
    axis_scores             jsonb       NOT NULL DEFAULT '{}'::jsonb,
    severity_counts         jsonb       NOT NULL DEFAULT '{}'::jsonb,
    rule_counts             jsonb       NOT NULL DEFAULT '{}'::jsonb,
    report_fingerprint      text,
    source_fingerprint      text,
    style_guide_id          uuid,
    style_guide_revision_id uuid,
    policy_version_id       uuid,
    rules_versions_known    boolean     NOT NULL DEFAULT true,
    coverage                jsonb,
    incomplete              boolean     NOT NULL DEFAULT false,
    CONSTRAINT quality_snapshot_source_check
        CHECK (source IN ('import', 'edit', 'publish', 'scheduled', 'ci', 'repository', 'backfill')),
    CONSTRAINT quality_snapshot_score_check CHECK (score BETWEEN 0 AND 100),
    CONSTRAINT quality_snapshot_grade_check CHECK (grade IN ('A', 'B', 'C', 'D', 'F')),
    CONSTRAINT quality_snapshot_axis_scores_object CHECK (jsonb_typeof(axis_scores) = 'object'),
    CONSTRAINT quality_snapshot_severity_counts_object CHECK (jsonb_typeof(severity_counts) = 'object'),
    CONSTRAINT quality_snapshot_rule_counts_object CHECK (jsonb_typeof(rule_counts) = 'object'),
    CONSTRAINT quality_snapshot_coverage_object CHECK (coverage IS NULL OR jsonb_typeof(coverage) = 'object')
);

-- A project's timeline, newest first, keyset-paged on (taken_at, id).
CREATE INDEX IF NOT EXISTS idx_quality_snapshot_project_taken
    ON apiome.quality_snapshot (project_id, taken_at DESC, id DESC);

-- The workspace roll-up, newest first, keyset-paged on (taken_at, id).
CREATE INDEX IF NOT EXISTS idx_quality_snapshot_tenant_taken
    ON apiome.quality_snapshot (tenant_id, taken_at DESC, id DESC);

-- A version's newest snapshot ("as of", the duplicate check on write, the purge's keep-newest rule).
CREATE INDEX IF NOT EXISTS idx_quality_snapshot_version_taken
    ON apiome.quality_snapshot (version_id, taken_at DESC, id DESC);

-- The purge reads the oldest rows first.
CREATE INDEX IF NOT EXISTS idx_quality_snapshot_taken_at
    ON apiome.quality_snapshot (taken_at);

-- Deleting a user sets actor_id to NULL.
CREATE INDEX IF NOT EXISTS idx_quality_snapshot_actor_id
    ON apiome.quality_snapshot (actor_id)
    WHERE actor_id IS NOT NULL;

COMMENT ON TABLE apiome.quality_snapshot IS
    'One row each time a version is scored (QOT-1.1, #7923): the quality history every member of a '
    'workspace sees. Written once, never updated; a style-guide or policy change adds no row.';
COMMENT ON COLUMN apiome.quality_snapshot.taken_at IS 'When the score was taken';
COMMENT ON COLUMN apiome.quality_snapshot.source IS
    'What scored it: import, edit, publish, scheduled, ci, repository, or backfill (from the score '
    'stored on the version when this table was added)';
COMMENT ON COLUMN apiome.quality_snapshot.actor_id IS 'The user who caused the score, when one did';
COMMENT ON COLUMN apiome.quality_snapshot.score IS 'The 0-100 quality score';
COMMENT ON COLUMN apiome.quality_snapshot.grade IS 'The A-F grade of the score';
COMMENT ON COLUMN apiome.quality_snapshot.axis_scores IS 'Per-axis (category) scores: {"naming": 90, ...}';
COMMENT ON COLUMN apiome.quality_snapshot.severity_counts IS 'Finding counts by severity: {"error": 1, ...}';
COMMENT ON COLUMN apiome.quality_snapshot.rule_counts IS 'Finding counts by rule id';
COMMENT ON COLUMN apiome.quality_snapshot.report_fingerprint IS 'Fingerprint of the scored report';
COMMENT ON COLUMN apiome.quality_snapshot.source_fingerprint IS
    'Fingerprint of the document the report was scored from, when known';
COMMENT ON COLUMN apiome.quality_snapshot.style_guide_id IS
    'The style guide it was scored against; NULL for the built-in fallback guide or when unknown';
COMMENT ON COLUMN apiome.quality_snapshot.style_guide_revision_id IS
    'The immutable style_guide_revisions row it was scored against (GOV-1.6), when resolved';
COMMENT ON COLUMN apiome.quality_snapshot.policy_version_id IS
    'The style_guide_policy_versions pack in force for that guide when it was scored, when one exists';
COMMENT ON COLUMN apiome.quality_snapshot.rules_versions_known IS
    'False when the style-guide and policy versions were not recorded (backfilled snapshots)';
COMMENT ON COLUMN apiome.quality_snapshot.coverage IS
    'How much was checked: rules applicable, ran, skipped and errored, and the share of operations, '
    'schemas and parameters examined. NULL when not recorded';
COMMENT ON COLUMN apiome.quality_snapshot.incomplete IS
    'True when a rule errored: the score is not a complete one';

-- ---------------------------------------------------------------------------------------------------
-- Backfill: one snapshot per live version with a stored score. Idempotent.
-- ---------------------------------------------------------------------------------------------------
INSERT INTO apiome.quality_snapshot (
    tenant_id, project_id, version_id, taken_at, source, score, grade,
    axis_scores, severity_counts, rule_counts, report_fingerprint, source_fingerprint,
    style_guide_id, rules_versions_known, coverage, incomplete
)
SELECT
    p.tenant_id,
    v.project_id,
    v.id,
    COALESCE(v.updated_at, v.created_at, now()),
    'backfill',
    LEAST(GREATEST(v.quality_score, 0), 100),
    CASE
        WHEN v.quality_grade IN ('A', 'B', 'C', 'D', 'F') THEN v.quality_grade
        WHEN v.quality_score >= 90 THEN 'A'
        WHEN v.quality_score >= 80 THEN 'B'
        WHEN v.quality_score >= 70 THEN 'C'
        WHEN v.quality_score >= 60 THEN 'D'
        ELSE 'F'
    END,
    COALESCE((
        SELECT jsonb_object_agg(c ->> 'name', c -> 'score')
        FROM jsonb_array_elements(
            CASE WHEN jsonb_typeof(v.quality_report -> 'categories') = 'array'
                 THEN v.quality_report -> 'categories' ELSE '[]'::jsonb END
        ) AS c
        WHERE jsonb_typeof(c) = 'object'
          AND jsonb_typeof(c -> 'name') = 'string'
          AND jsonb_typeof(c -> 'score') = 'number'
    ), '{}'::jsonb),
    CASE WHEN jsonb_typeof(v.quality_report -> 'severity_counts') = 'object'
         THEN v.quality_report -> 'severity_counts' ELSE '{}'::jsonb END,
    CASE WHEN jsonb_typeof(v.quality_report -> 'rule_hits') = 'object'
         THEN v.quality_report -> 'rule_hits' ELSE '{}'::jsonb END,
    v.quality_report_fingerprint,
    NULLIF(v.quality_report ->> 'source_fingerprint', ''),
    CASE WHEN (v.quality_report ->> 'guide_id') ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
         THEN (v.quality_report ->> 'guide_id')::uuid END,
    false,
    NULL,
    false
FROM apiome.versions v
JOIN apiome.projects p ON p.id = v.project_id
WHERE v.quality_score IS NOT NULL
  AND v.deleted_at IS NULL
  AND NOT EXISTS (SELECT 1 FROM apiome.quality_snapshot s WHERE s.version_id = v.id);

-- ---------------------------------------------------------------------------------------------------
-- Retention: batched, oldest first, and never a version's newest snapshot.
-- ---------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION purge_quality_snapshots(
    p_retention_days INTEGER DEFAULT 730,
    p_batch INTEGER DEFAULT 10000,
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
)
RETURNS INTEGER AS $$
DECLARE
    v_purged INTEGER;
    v_cutoff TIMESTAMPTZ := p_now - (GREATEST(p_retention_days, 1) * INTERVAL '1 day');
BEGIN
    DELETE FROM apiome.quality_snapshot
    WHERE id = ANY (ARRAY(
        SELECT s.id FROM apiome.quality_snapshot s
        WHERE s.taken_at < v_cutoff
          AND EXISTS (
                SELECT 1
                FROM apiome.quality_snapshot newer
                WHERE newer.version_id = s.version_id
                  AND (newer.taken_at, newer.id) > (s.taken_at, s.id)
          )
        ORDER BY s.taken_at
        LIMIT GREATEST(p_batch, 1)
    ));
    GET DIAGNOSTICS v_purged = ROW_COUNT;
    RETURN v_purged;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION purge_quality_snapshots(INTEGER, INTEGER, TIMESTAMPTZ) IS
    'Delete up to p_batch quality snapshots taken more than p_retention_days (at least 1) ago, oldest '
    'first, keeping each version''s newest snapshot. Returns the rows deleted (QOT-1.1, #7923).';
