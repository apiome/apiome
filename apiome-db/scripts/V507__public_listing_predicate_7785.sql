-- One definition of "publicly listed" for every anonymous surface (RDB-16, #7785).
--
-- The database had three. The MCP read model (mcp_v_public_specs V095, versions.mcp_listed_at and
-- mcp_project_listing V428, mcp_v_public_endpoints V134 / V431) checked the version and the
-- project but not the workspace, and nothing fired when a tenant was disabled or soft-deleted, so
-- its public revisions stayed in anonymous spec.list, spec.search and project.list. The Browse
-- summary (browse_public_projects V431 / V492) checked the tenant but not versions.enabled or
-- projects.enabled. apiome-mcp, apiome-mock and apiome-browse each restated a fourth copy.
--
-- Owner decision (2026-12-05, on #7785): a disabled version, project or workspace leaves every
-- anonymous surface, the same as a soft-deleted one.
--
-- 1. The predicate, once. Four inlinable SQL functions over whole rows:
--
--      apiome.is_live_tenant(t)            t.enabled IS TRUE AND t.deleted_at IS NULL
--      apiome.is_live_owner(p, t)          the same for the project, and is_live_tenant(t)
--      apiome.is_listed(v, p, t)           v published, enabled, not deleted, and is_live_owner(p, t)
--                                          — what the MCP catalog can list, any visibility
--      apiome.is_publicly_listed(v, p, t)  is_listed(v, p, t) AND v.visibility = 'public'
--
--    Each also requires the rows to belong together (v.project_id = p.id, p.tenant_id = t.id), so a
--    caller that joins the wrong tenant gets false rather than another workspace's state.
--    They are IMMUTABLE single-expression SQL functions with no SET clause, so the planner inlines
--    them: (v).enabled on a whole-row reference becomes the plain column, and partial indexes such
--    as idx_versions_mcp_public_listed are still matched. Every name in their bodies is
--    schema-qualified for that reason (a SET search_path would stop the inlining).
--
-- 2. Its users in the database:
--      * apiome.mcp_v_public_specs              joins tenants; is_publicly_listed(v, p, t)
--      * apiome.mcp_v_public_endpoints          joins tenants; is_live_tenant(t) beside the
--                                               endpoint's own gates (same columns, same order)
--      * apiome.compute_mcp_listed_at_for_version   is_listed(v, p, t)
--      * apiome.compute_mcp_public_doc_tsv_for_version   is_publicly_listed(v, p, t)
--      * apiome.refresh_browse_public_projects  is_publicly_listed(v, p, t), for the counts and for
--                                               the latest version
--
-- 3. Triggers:
--      * tenants  — new trg_tenants_mcp_listing, AFTER UPDATE OF deleted_at, enabled: recomputes
--                   mcp_public_doc_tsv and mcp_listed_at of the tenant's revisions and the
--                   mcp_project_listing rows of its projects. (trg_tenants_browse_public already
--                   fires on both columns since V492.)
--      * projects — trg_projects_browse_public fires on enabled as well (V431: deleted_at,
--                   tenant_id). The MCP project trigger already fires on enabled and tenant_id;
--                   its function now recomputes the project's revisions on a tenant_id change too
--                   (moving a project into or out of a disabled workspace).
--      * versions — trg_versions_browse_public compares versions.enabled too, so enabling or
--                   disabling a published public version refreshes its project's summary row.
--
-- 4. Backfill, in this migration:
--      * MCP: the revisions of tenants that are disabled or deleted lose mcp_listed_at and their
--        search document; their projects' rollup rows are recomputed.
--      * Browse: projects with a summary row that are disabled, or that have a disabled published
--        public version, are refreshed.
--    Both touch only rows that can change (none on a database that never disabled anything).
--
-- Lock impact: CREATE OR REPLACE VIEW / FUNCTION take brief locks on the two views. The trigger
-- statements take SHARE ROW EXCLUSIVE on tenants and projects for an instant (catalog changes,
-- no table rewrite). The backfill UPDATE writes only the affected revisions (row locks); the
-- columns it names have no column trigger and the content stamp ignores them.
--
-- Rollback notes:
--   1. DROP TRIGGER IF EXISTS trg_tenants_mcp_listing ON apiome.tenants;
--      DROP FUNCTION IF EXISTS apiome.trg_tenants_mcp_listing();
--   2. Re-run V431's DROP TRIGGER / CREATE TRIGGER trg_projects_browse_public (deleted_at,
--      tenant_id) and its CREATE OR REPLACE FUNCTION apiome.trg_versions_browse_public(), and
--      V428's CREATE OR REPLACE FUNCTION apiome.trg_projects_touch_versions_mcp_public_doc_tsv().
--   3. Re-run V492's CREATE OR REPLACE FUNCTION apiome.refresh_browse_public_projects, V428's
--      CREATE OR REPLACE FUNCTION apiome.compute_mcp_listed_at_for_version, V101's
--      CREATE OR REPLACE FUNCTION apiome.compute_mcp_public_doc_tsv_for_version, V095's
--      CREATE OR REPLACE VIEW apiome.mcp_v_public_specs and V431's CREATE OR REPLACE VIEW
--      apiome.mcp_v_public_endpoints. CREATE OR REPLACE VIEW accepts another FROM clause as long
--      as the columns stay the same, and these keep theirs, so the re-run is enough.
--   4. Only then DROP FUNCTION apiome.is_publicly_listed(apiome.versions, apiome.projects, apiome.tenants),
--      apiome.is_listed(…), apiome.is_live_owner(apiome.projects, apiome.tenants),
--      apiome.is_live_tenant(apiome.tenants) — and deploy the previous apiome-mcp and apiome-mock
--      first: their point reads call is_listed / is_publicly_listed.
--   5. The backfilled rows need no reversal: the old definitions recompute them on the next write.

SET search_path TO apiome, public;

-- ───────────────────────────── the predicate ─────────────────────────────

CREATE OR REPLACE FUNCTION apiome.is_live_tenant(p_tenant apiome.tenants)
RETURNS boolean
LANGUAGE sql
IMMUTABLE
PARALLEL SAFE
AS $$
  SELECT p_tenant.enabled IS TRUE AND p_tenant.deleted_at IS NULL
$$;

COMMENT ON FUNCTION apiome.is_live_tenant(apiome.tenants) IS
  'A workspace is live: enabled and not soft-deleted. The tenant half of the one public-listing predicate (RDB-16, #7785). Inlined by the planner: no SET clause, names schema-qualified.';

CREATE OR REPLACE FUNCTION apiome.is_live_owner(p_project apiome.projects, p_tenant apiome.tenants)
RETURNS boolean
LANGUAGE sql
IMMUTABLE
PARALLEL SAFE
AS $$
  SELECT p_project.tenant_id = p_tenant.id
     AND p_project.enabled IS TRUE
     AND p_project.deleted_at IS NULL
     AND apiome.is_live_tenant(p_tenant)
$$;

COMMENT ON FUNCTION apiome.is_live_owner(apiome.projects, apiome.tenants) IS
  'A project and its workspace are both live: enabled and not soft-deleted, and the project belongs to the tenant (RDB-16, #7785).';

CREATE OR REPLACE FUNCTION apiome.is_listed(p_version apiome.versions, p_project apiome.projects, p_tenant apiome.tenants)
RETURNS boolean
LANGUAGE sql
IMMUTABLE
PARALLEL SAFE
AS $$
  SELECT p_version.project_id = p_project.id
     AND p_version.published IS TRUE
     AND p_version.enabled IS TRUE
     AND p_version.deleted_at IS NULL
     AND apiome.is_live_owner(p_project, p_tenant)
$$;

COMMENT ON FUNCTION apiome.is_listed(apiome.versions, apiome.projects, apiome.tenants) IS
  'A revision the MCP catalog can list, whatever its visibility: published, enabled and not deleted, in a live project of a live workspace (RDB-16, #7785). versions.mcp_listed_at is NOT NULL exactly when this holds.';

CREATE OR REPLACE FUNCTION apiome.is_publicly_listed(p_version apiome.versions, p_project apiome.projects, p_tenant apiome.tenants)
RETURNS boolean
LANGUAGE sql
IMMUTABLE
PARALLEL SAFE
AS $$
  SELECT p_version.visibility = 'public'::apiome.visibility_type
     AND apiome.is_listed(p_version, p_project, p_tenant)
$$;

COMMENT ON FUNCTION apiome.is_publicly_listed(apiome.versions, apiome.projects, apiome.tenants) IS
  'The one definition of a public revision (RDB-16, #7785): is_listed and visibility = ''public''. Used by mcp_v_public_specs, the MCP search document, the Browse summary and the apiome-mcp / apiome-mock point reads.';

-- ───────────────────────────── the MCP views ─────────────────────────────

-- Same columns, names and order as V095.
CREATE OR REPLACE VIEW apiome.mcp_v_public_specs AS
SELECT
  v.id,
  p.tenant_id,
  v.project_id,
  p.name AS title,
  v.version_id AS version,
  v.description,
  COALESCE(tg.tags, ARRAY[]::TEXT[]) AS tags,
  GREATEST(v.updated_at, p.updated_at, COALESCE(tg.max_tag_updated_at, '-infinity'::timestamptz)) AS updated_at
FROM apiome.versions v
INNER JOIN apiome.projects p ON p.id = v.project_id
INNER JOIN apiome.tenants t ON t.id = p.tenant_id
LEFT JOIN LATERAL (
  SELECT
    array_agg(vt.name ORDER BY vt.name) AS tags,
    max(vt.updated_at) AS max_tag_updated_at
  FROM apiome.version_tags vt
  WHERE vt.version_id = v.id
    AND vt.project_id = v.project_id
) tg ON TRUE
WHERE apiome.is_publicly_listed(v, p, t);

COMMENT ON VIEW apiome.mcp_v_public_specs IS
  'MCP spec discovery: one row per schema revision (versions.id) that apiome.is_publicly_listed admits — published, public, enabled and not deleted, in a live project of a live workspace (#3004; tenant state since RDB-16, #7785).';

-- Same columns, names and order as V431; the endpoint's own gates are written as the V431 partial
-- indexes write them, so the planner keeps using those indexes through the view.
CREATE OR REPLACE VIEW apiome.mcp_v_public_endpoints AS
SELECT
  e.id,
  e.tenant_id,
  e.name,
  e.slug,
  e.category,
  e.transport,
  e.description,
  e.current_version_id,
  e.host,
  s.score,
  s.grade,
  s.scored_at,
  e.last_discovered_at,
  e.updated_at
FROM apiome.mcp_endpoints e
INNER JOIN apiome.tenants t ON t.id = e.tenant_id
LEFT JOIN apiome.mcp_version_scores s ON s.version_id = e.current_version_id
WHERE e.deleted_at IS NULL
  AND e.enabled IS TRUE
  AND e.published IS TRUE
  AND e.visibility = 'public'::apiome.visibility_type
  AND apiome.is_live_tenant(t);

COMMENT ON VIEW apiome.mcp_v_public_endpoints IS
  'MCP catalog discovery: one row per endpoint that is enabled, published and public-visible, of a live workspace (#3671; tenant state since RDB-16, #7785). Credential-free (host only, no endpoint_url); current-version quality score/grade joined. Backs apiome-browse public MCP pages (MCAT-9.6/9.7).';

-- ───────────────────────────── the MCP derived columns ─────────────────────────────

CREATE OR REPLACE FUNCTION apiome.compute_mcp_listed_at_for_version(p_version_id uuid)
RETURNS timestamptz
LANGUAGE sql
STABLE
SET search_path TO apiome, public
AS $$
  SELECT CASE
    WHEN apiome.is_listed(v, p, t)
    THEN GREATEST(
      v.updated_at,
      p.updated_at,
      COALESCE(
        (SELECT max(vt.updated_at)
           FROM apiome.version_tags vt
          WHERE vt.version_id = v.id AND vt.project_id = v.project_id),
        '-infinity'::timestamptz
      )
    )
    ELSE NULL
  END
  FROM apiome.versions v
  INNER JOIN apiome.projects p ON p.id = v.project_id
  INNER JOIN apiome.tenants t ON t.id = p.tenant_id
  WHERE v.id = p_version_id;
$$;

COMMENT ON FUNCTION apiome.compute_mcp_listed_at_for_version(uuid) IS
  'The value versions.mcp_listed_at should hold for a revision: the updated_at expression of apiome.mcp_v_public_specs, or NULL when apiome.is_listed does not admit it (DBP-1.22, #7205; tenant state since RDB-16, #7785).';

COMMENT ON COLUMN apiome.versions.mcp_listed_at IS
  'MCP catalog list order (DBP-1.22, #7205): GREATEST of versions.updated_at, projects.updated_at and the newest version_tags.updated_at of this revision — the updated_at of apiome.mcp_v_public_specs, stored. NOT NULL exactly when apiome.is_listed holds: published, enabled and not deleted, in a live project of a live workspace (public or private; RDB-16, #7785). Maintained by the mcp_public_doc_tsv triggers and trg_tenants_mcp_listing.';

CREATE OR REPLACE FUNCTION apiome.compute_mcp_public_doc_tsv_for_version(p_version_id uuid)
RETURNS tsvector
LANGUAGE sql
STABLE
SET search_path TO apiome, public
AS $$
  SELECT CASE
    WHEN apiome.is_publicly_listed(v, p, t)
    THEN to_tsvector(
      'english',
      coalesce(p.name, '') || ' ' ||
      coalesce(v.description, '') || ' ' ||
      coalesce(v.version_id, '') || ' ' ||
      coalesce(tag_txt.tags_blob, '')
    )
    ELSE NULL
  END
  FROM apiome.versions v
  INNER JOIN apiome.projects p ON p.id = v.project_id
  INNER JOIN apiome.tenants t ON t.id = p.tenant_id
  LEFT JOIN LATERAL (
    SELECT string_agg(vt.name, ' ' ORDER BY vt.name) AS tags_blob
    FROM apiome.version_tags vt
    WHERE vt.version_id = v.id AND vt.project_id = v.project_id
  ) tag_txt ON TRUE
  WHERE v.id = p_version_id;
$$;

COMMENT ON FUNCTION apiome.compute_mcp_public_doc_tsv_for_version(uuid) IS
  'The MCP spec.search document of a revision, or NULL when apiome.is_publicly_listed does not admit it (V101; tenant state since RDB-16, #7785).';

-- ───────────────────────────── the MCP tenant trigger ─────────────────────────────

CREATE OR REPLACE FUNCTION apiome.trg_tenants_mcp_listing()
RETURNS trigger
LANGUAGE plpgsql
SET search_path TO apiome, public
AS $$
BEGIN
  -- Every revision of the tenant's projects may enter or leave the catalog. The UPDATE names the
  -- two derived columns only: no column trigger fires and the content stamp ignores them.
  UPDATE apiome.versions v
     SET mcp_public_doc_tsv = n.doc_tsv,
         mcp_listed_at = n.listed_at
    FROM apiome.versions s
    JOIN apiome.projects p ON p.id = s.project_id
   CROSS JOIN LATERAL (
     SELECT apiome.compute_mcp_public_doc_tsv_for_version(s.id) AS doc_tsv,
            apiome.compute_mcp_listed_at_for_version(s.id) AS listed_at
   ) n
   WHERE p.tenant_id = NEW.id
     AND v.id = s.id
     AND (v.mcp_public_doc_tsv IS DISTINCT FROM n.doc_tsv OR v.mcp_listed_at IS DISTINCT FROM n.listed_at);

  PERFORM apiome.refresh_mcp_project_listing(p.id)
     FROM apiome.projects p
    WHERE p.tenant_id = NEW.id
    ORDER BY p.id;
  RETURN NULL;
END;
$$;

COMMENT ON FUNCTION apiome.trg_tenants_mcp_listing() IS
  'Recomputes the MCP search documents, mcp_listed_at and mcp_project_listing rows of a tenant''s projects when the tenant is deleted, restored, disabled or enabled (RDB-16, #7785).';

DROP TRIGGER IF EXISTS trg_tenants_mcp_listing ON apiome.tenants;
CREATE TRIGGER trg_tenants_mcp_listing
AFTER UPDATE OF deleted_at, enabled ON apiome.tenants
FOR EACH ROW
WHEN (OLD.deleted_at IS DISTINCT FROM NEW.deleted_at OR OLD.enabled IS DISTINCT FROM NEW.enabled)
EXECUTE FUNCTION apiome.trg_tenants_mcp_listing();

-- ───────────────────────────── the MCP project trigger ─────────────────────────────

-- V428's function, with tenant_id among the changes that recompute every revision of the project:
-- the listing now depends on the tenant, so moving a project to a disabled workspace (or out of
-- one) changes it. The trigger already fires on tenant_id (V428); nothing else changes.
CREATE OR REPLACE FUNCTION apiome.trg_projects_touch_versions_mcp_public_doc_tsv()
RETURNS trigger
LANGUAGE plpgsql
SET search_path TO apiome, public
AS $$
BEGIN
  IF NEW.name IS DISTINCT FROM OLD.name
     OR NEW.enabled IS DISTINCT FROM OLD.enabled
     OR NEW.deleted_at IS DISTINCT FROM OLD.deleted_at
     OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id THEN
    -- The search document or the listed state of every revision of the project may change.
    UPDATE apiome.versions v
       SET mcp_public_doc_tsv = n.doc_tsv,
           mcp_listed_at = n.listed_at
      FROM apiome.versions s
     CROSS JOIN LATERAL (
       SELECT apiome.compute_mcp_public_doc_tsv_for_version(s.id) AS doc_tsv,
              apiome.compute_mcp_listed_at_for_version(s.id) AS listed_at
     ) n
     WHERE s.project_id = NEW.id
       AND v.id = s.id
       AND (v.mcp_public_doc_tsv IS DISTINCT FROM n.doc_tsv OR v.mcp_listed_at IS DISTINCT FROM n.listed_at);
  ELSIF NEW.updated_at IS DISTINCT FROM OLD.updated_at THEN
    -- Only the timestamp moved: listed revisions follow it, nothing else changes.
    UPDATE apiome.versions v
       SET mcp_listed_at = apiome.compute_mcp_listed_at_for_version(v.id)
     WHERE v.project_id = NEW.id
       AND v.mcp_listed_at IS NOT NULL
       AND v.mcp_listed_at IS DISTINCT FROM apiome.compute_mcp_listed_at_for_version(v.id);
  END IF;
  PERFORM apiome.refresh_mcp_project_listing(NEW.id);
  RETURN NEW;
END;
$$;

-- ───────────────────────────── the Browse summary ─────────────────────────────

-- V492's statement with apiome.is_publicly_listed in place of its inline gates, for the rollup and
-- for the latest version; nothing else changes.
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
      JOIN apiome.projects p ON p.id = w.project_id
      JOIN apiome.tenants t ON t.id = p.tenant_id
      JOIN apiome.versions v ON v.project_id = p.id
     WHERE apiome.is_publicly_listed(v, p, t)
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
          JOIN apiome.projects lp ON lp.id = l.project_id
          JOIN apiome.tenants lt ON lt.id = lp.tenant_id
         WHERE l.project_id = r.project_id
           AND apiome.is_publicly_listed(l, lp, lt)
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
  'Recomputes the apiome.browse_public_projects rows of the given projects from the versions apiome.is_publicly_listed admits: inserts, updates only when a value differs, or deletes. A disabled or deleted version, project or tenant counts as absent. Ids of projects that no longer exist are ignored (DBP-1.27, #7210; RCB-2, #7581; RDB-16, #7785).';

COMMENT ON TABLE apiome.browse_public_projects IS
  'One row per project with at least one version apiome.is_publicly_listed admits — published, public, enabled and not deleted, in an enabled project and workspace that are not deleted (DBP-1.27, #7210; RDB-16, #7785). Derived data: rebuilt from versions by apiome.refresh_browse_public_projects.';

-- V431's statement trigger, with versions.enabled among the summarized columns: enabling or
-- disabling a published public version refreshes its project. The candidate test (is or was
-- published, public and not deleted) does not name enabled, so it admits both sides of the change.
CREATE OR REPLACE FUNCTION apiome.trg_versions_browse_public()
RETURNS trigger
LANGUAGE plpgsql
SET search_path TO apiome, public
AS $$
DECLARE
  v_projects uuid[];
BEGIN
  IF TG_OP = 'INSERT' THEN
    SELECT array_agg(DISTINCT n.project_id) INTO v_projects
      FROM new_rows n
     WHERE n.published AND n.visibility = 'public' AND n.deleted_at IS NULL;
  ELSIF TG_OP = 'DELETE' THEN
    SELECT array_agg(DISTINCT o.project_id) INTO v_projects
      FROM old_rows o
     WHERE o.published AND o.visibility = 'public' AND o.deleted_at IS NULL;
  ELSE
    SELECT array_agg(DISTINCT x.project_id) INTO v_projects
      FROM old_rows o
      JOIN new_rows n ON n.id = o.id
      CROSS JOIN LATERAL (VALUES (o.project_id), (n.project_id)) AS x(project_id)
     WHERE ((o.published AND o.visibility = 'public' AND o.deleted_at IS NULL)
         OR (n.published AND n.visibility = 'public' AND n.deleted_at IS NULL))
       AND (o.published, o.visibility, o.deleted_at, o.enabled, o.project_id, o.published_at,
            o.created_at, o.protocol, o.source_format, o.operation_count, o.schema_count,
            o.quality_grade, o.quality_score)
           IS DISTINCT FROM
           (n.published, n.visibility, n.deleted_at, n.enabled, n.project_id, n.published_at,
            n.created_at, n.protocol, n.source_format, n.operation_count, n.schema_count,
            n.quality_grade, n.quality_score);
  END IF;

  PERFORM apiome.refresh_browse_public_projects(v_projects);
  RETURN NULL;
END;
$$;

COMMENT ON FUNCTION apiome.trg_versions_browse_public() IS
  'Statement trigger on versions: refreshes apiome.browse_public_projects for the projects whose published public versions the statement changed, enabled included (DBP-1.27, #7210; RDB-16, #7785).';

COMMENT ON FUNCTION apiome.trg_projects_browse_public() IS
  'Refreshes a project''s apiome.browse_public_projects row when the project is deleted, restored, disabled, enabled or moved to another tenant (DBP-1.27, #7210; RDB-16, #7785).';

DROP TRIGGER IF EXISTS trg_projects_browse_public ON apiome.projects;
CREATE TRIGGER trg_projects_browse_public
AFTER UPDATE OF deleted_at, enabled, tenant_id ON apiome.projects
FOR EACH ROW
WHEN (OLD.deleted_at IS DISTINCT FROM NEW.deleted_at
      OR OLD.enabled IS DISTINCT FROM NEW.enabled
      OR OLD.tenant_id IS DISTINCT FROM NEW.tenant_id)
EXECUTE FUNCTION apiome.trg_projects_browse_public();

-- ───────────────────────────── backfill ─────────────────────────────

-- MCP: revisions of a disabled or deleted tenant that still carry a listing timestamp or a search
-- document. One pass, the same statement as the tenant trigger.
UPDATE apiome.versions v
   SET mcp_public_doc_tsv = n.doc_tsv,
       mcp_listed_at = n.listed_at
  FROM apiome.versions s
  JOIN apiome.projects p ON p.id = s.project_id
  JOIN apiome.tenants t ON t.id = p.tenant_id
 CROSS JOIN LATERAL (
   SELECT apiome.compute_mcp_public_doc_tsv_for_version(s.id) AS doc_tsv,
          apiome.compute_mcp_listed_at_for_version(s.id) AS listed_at
 ) n
 WHERE NOT apiome.is_live_tenant(t)
   AND (s.mcp_listed_at IS NOT NULL OR s.mcp_public_doc_tsv IS NOT NULL)
   AND v.id = s.id
   AND (v.mcp_public_doc_tsv IS DISTINCT FROM n.doc_tsv OR v.mcp_listed_at IS DISTINCT FROM n.listed_at);

-- … and the rollup rows of their projects that still show a timestamp.
SELECT apiome.refresh_mcp_project_listing(l.project_id)
  FROM apiome.mcp_project_listing l
  JOIN apiome.tenants t ON t.id = l.tenant_id
 WHERE NOT apiome.is_live_tenant(t)
   AND (l.public_listed_at IS NOT NULL OR l.listed_at IS NOT NULL)
 ORDER BY l.project_id;

-- Browse: summarized projects that are disabled, or that count a disabled version.
SELECT apiome.refresh_browse_public_projects(ARRAY(
  SELECT b.project_id
    FROM apiome.browse_public_projects b
    JOIN apiome.projects p ON p.id = b.project_id
   WHERE p.enabled IS NOT TRUE
      OR EXISTS (SELECT 1
                   FROM apiome.versions v
                  WHERE v.project_id = b.project_id
                    AND v.enabled IS NOT TRUE
                    AND v.published = true
                    AND v.visibility = 'public'
                    AND v.deleted_at IS NULL)));
