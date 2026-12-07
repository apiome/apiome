-- Public Browse: a disabled workspace leaves the public catalog (RCB-2, #7581).
--
-- apiome-rest treats a tenant with enabled = false (suspension, non-payment, an abuse takedown) as
-- not there: get_tenant_row_by_slug, which every /v1/browse/tenants/{slug}/… route uses, requires
-- t.enabled IS TRUE, and the tenant's API keys are refused. apiome.browse_public_projects (V431)
-- gated on tenants.deleted_at only, so a disabled tenant's projects stayed in the summary that
-- apiome-browse reads for its home rails, directory counters, organization pages and search scope.
--
-- 1. apiome.refresh_browse_public_projects(uuid[]) — the same statement as V431, with
--    t.enabled IS TRUE beside t.deleted_at IS NULL: a project of a disabled tenant has no row.
-- 2. trg_tenants_browse_public fires on UPDATE OF deleted_at, enabled (V431: deleted_at only), so
--    disabling a tenant removes its projects' rows and enabling it again restores them. The
--    trigger function is unchanged: it refreshes every project of the tenant.
-- 3. Backfill: the projects of tenants disabled today lose their rows.
--
-- projects.enabled and versions.enabled are not gates: REST's public Browse reads do not filter on
-- them either, so the catalog stays the same on both sides.
--
-- Cost: the backfill refreshes only the projects that have a row and a disabled tenant (none on a
-- database that never disabled one). The trigger change is a catalog update.
--
-- Rollback notes:
--   1. Re-run V431's CREATE OR REPLACE FUNCTION apiome.refresh_browse_public_projects.
--   2. DROP TRIGGER IF EXISTS trg_tenants_browse_public ON apiome.tenants; then re-run V431's
--      CREATE TRIGGER trg_tenants_browse_public (AFTER UPDATE OF deleted_at).
--   3. SELECT apiome.refresh_browse_public_projects(ARRAY(SELECT p.id FROM apiome.projects p
--        JOIN apiome.tenants t ON t.id = p.tenant_id WHERE t.enabled IS NOT TRUE));
--   The previous apiome-browse still runs on this schema: it reads the same table.

SET search_path TO apiome, public;

-- ───────────────────────────── the refresh ─────────────────────────────

CREATE OR REPLACE FUNCTION apiome.refresh_browse_public_projects(p_project_ids uuid[])
RETURNS void
LANGUAGE plpgsql
SET search_path TO apiome, public
AS $$
BEGIN
  IF p_project_ids IS NULL OR cardinality(p_project_ids) = 0 THEN
    RETURN;
  END IF;

  -- One refresh of a project at a time, in id order (no deadlock between two refreshes). The
  -- statement below starts after the lock is held, so it sees what the other refresh committed.
  -- NO KEY UPDATE does not block a version insert's KEY SHARE lock on its project.
  PERFORM 1
     FROM apiome.projects p
    WHERE p.id = ANY (p_project_ids)
    ORDER BY p.id
      FOR NO KEY UPDATE;

  WITH wanted AS (
    SELECT DISTINCT w.project_id FROM unnest(p_project_ids) AS w(project_id) WHERE w.project_id IS NOT NULL
  ),
  rolled AS (
    SELECT p.id AS project_id,
           p.tenant_id,
           COUNT(*)::int AS version_count,
           COALESCE(
             array_agg(DISTINCT NULLIF(LOWER(TRIM(COALESCE(v.protocol, ''))), ''))
               FILTER (WHERE NULLIF(TRIM(COALESCE(v.protocol, '')), '') IS NOT NULL),
             ARRAY[]::text[]) AS protocols,
           COALESCE(
             array_agg(DISTINCT NULLIF(LOWER(TRIM(COALESCE(v.source_format, ''))), ''))
               FILTER (WHERE NULLIF(TRIM(COALESCE(v.source_format, '')), '') IS NOT NULL),
             ARRAY[]::text[]) AS formats
      FROM wanted w
      JOIN apiome.projects p ON p.id = w.project_id AND p.deleted_at IS NULL
      JOIN apiome.tenants t ON t.id = p.tenant_id AND t.deleted_at IS NULL AND t.enabled IS TRUE
      JOIN apiome.versions v ON v.project_id = p.id
     WHERE v.published = true
       AND v.visibility = 'public'
       AND v.deleted_at IS NULL
     GROUP BY p.id, p.tenant_id
  ),
  computed AS (
    SELECT r.project_id, r.tenant_id, r.version_count, lv.id AS latest_version_id,
           lv.published_at AS latest_published_at, r.protocols, r.formats,
           COALESCE(lv.operation_count,
             (SELECT COUNT(*)::int
                FROM apiome.version_path vp
                JOIN apiome.path_operation po ON po.version_path_id = vp.id
               WHERE vp.version_id = lv.id)) AS operation_count,
           COALESCE(lv.schema_count,
             (SELECT COUNT(*)::int
                FROM apiome.classes c
               WHERE c.version_id = lv.id AND c.deleted_at IS NULL)) AS schema_count,
           NULLIF(TRIM(lv.quality_grade), '') AS quality_grade,
           lv.quality_score::int AS quality_score
      FROM rolled r
      JOIN LATERAL (
        SELECT l.id, l.published_at, l.operation_count, l.schema_count, l.quality_grade, l.quality_score
          FROM apiome.versions l
         WHERE l.project_id = r.project_id
           AND l.published = true
           AND l.visibility = 'public'
           AND l.deleted_at IS NULL
         ORDER BY l.published_at DESC NULLS LAST, l.created_at DESC, l.id DESC
         LIMIT 1
      ) lv ON TRUE
  ),
  removed AS (
    DELETE FROM apiome.browse_public_projects b
     USING wanted w
     WHERE b.project_id = w.project_id
       AND NOT EXISTS (SELECT 1 FROM computed c WHERE c.project_id = b.project_id)
  )
  INSERT INTO apiome.browse_public_projects AS b
         (project_id, tenant_id, version_count, latest_version_id, latest_published_at,
          protocols, formats, operation_count, schema_count, quality_grade, quality_score)
  SELECT c.project_id, c.tenant_id, c.version_count, c.latest_version_id, c.latest_published_at,
         c.protocols, c.formats, c.operation_count, c.schema_count, c.quality_grade, c.quality_score
    FROM computed c
  ON CONFLICT (project_id) DO UPDATE
     SET tenant_id = EXCLUDED.tenant_id,
         version_count = EXCLUDED.version_count,
         latest_version_id = EXCLUDED.latest_version_id,
         latest_published_at = EXCLUDED.latest_published_at,
         protocols = EXCLUDED.protocols,
         formats = EXCLUDED.formats,
         operation_count = EXCLUDED.operation_count,
         schema_count = EXCLUDED.schema_count,
         quality_grade = EXCLUDED.quality_grade,
         quality_score = EXCLUDED.quality_score
   WHERE (b.tenant_id, b.version_count, b.latest_version_id, b.latest_published_at, b.protocols,
          b.formats, b.operation_count, b.schema_count, b.quality_grade, b.quality_score)
         IS DISTINCT FROM
         (EXCLUDED.tenant_id, EXCLUDED.version_count, EXCLUDED.latest_version_id,
          EXCLUDED.latest_published_at, EXCLUDED.protocols, EXCLUDED.formats,
          EXCLUDED.operation_count, EXCLUDED.schema_count, EXCLUDED.quality_grade,
          EXCLUDED.quality_score);
END;
$$;

COMMENT ON FUNCTION apiome.refresh_browse_public_projects(uuid[]) IS
  'Recomputes the apiome.browse_public_projects rows of the given projects from their published public versions: inserts, updates only when a value differs, or deletes. A project of a deleted or disabled tenant has no row. Ids of projects that no longer exist are ignored (DBP-1.27, #7210; RCB-2, #7581).';

-- ───────────────────────────── the tenant trigger ─────────────────────────────

COMMENT ON FUNCTION apiome.trg_tenants_browse_public() IS
  'Refreshes the apiome.browse_public_projects rows of a tenant''s projects when the tenant is deleted, restored, disabled or enabled (DBP-1.27, #7210; RCB-2, #7581).';

DROP TRIGGER IF EXISTS trg_tenants_browse_public ON apiome.tenants;
CREATE TRIGGER trg_tenants_browse_public
AFTER UPDATE OF deleted_at, enabled ON apiome.tenants
FOR EACH ROW
WHEN (OLD.deleted_at IS DISTINCT FROM NEW.deleted_at OR OLD.enabled IS DISTINCT FROM NEW.enabled)
EXECUTE FUNCTION apiome.trg_tenants_browse_public();

-- ───────────────────────────── backfill ─────────────────────────────

-- Only the summarized projects of disabled tenants can change: the refresh deletes their rows.
SELECT apiome.refresh_browse_public_projects(ARRAY(
  SELECT b.project_id
    FROM apiome.browse_public_projects b
    JOIN apiome.tenants t ON t.id = b.tenant_id
   WHERE t.enabled IS NOT TRUE));
