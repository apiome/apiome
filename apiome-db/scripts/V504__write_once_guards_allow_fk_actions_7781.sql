-- Write-once guards let the database's own foreign-key actions through (RDB-12, #7781).
--
-- About forty tables are guarded by BEFORE UPDATE / DELETE triggers that raised on every row change.
-- PostgreSQL runs ON DELETE SET NULL and ON DELETE CASCADE as ordinary UPDATE and DELETE statements
-- on the referencing table, so those triggers also refused the database's own changes. V139 assumed
-- otherwise ("system-driven … unaffected by this row-level guard"); it is not so. As a result:
--
--   * deleting a user failed once the user was named by one of these rows (verification_run.recorded_by,
--     payload_analysis.created_by, style_guide_revisions.actor_user_id, version_overlays.created_by,
--     slate_*_audit.actor_id, …);
--   * permanently deleting a project that is the source or target of a conversion failed
--     (conversion_provenance);
--   * hard-deleting a tenant failed once it had any slate audit, slate provider status,
--     repository_webhook_event or conversion_provenance row;
--   * purge_verification_evidence() and purge_provider_verification_reports() rolled back every time
--     a purged report had a scheduled run pointing at it (verification_schedule_run.report_id is
--     ON DELETE SET NULL so that "the fact that a run happened" survives the report, V253).
--
-- This migration keeps every guard, with its message and SQLSTATE, and lets exactly two changes
-- through, as the later guards already do (api_check_suite_runs_append_only, V267;
-- agreement_history_write_once and agreement_delete_draft_only, V480–V490):
--
--   1. only_columns_nulled(old, new, columns) — an UPDATE whose only change is one or more of the
--      named columns going to NULL: what ON DELETE SET NULL does. A guard names its table's
--      SET NULL foreign-key columns, nothing else.
--   2. cascade_parent_gone(table, old) — a DELETE of a row one of whose ON DELETE CASCADE parents no
--      longer exists: what ON DELETE CASCADE does, after the parent row is deleted. The parents are
--      read from the catalog, so a cascade added later is covered without changing the guards.
--
-- The guards changed:
--
--   * mcp_forbid_row_mutation() (V128, shared by 29 tables) takes its table's SET NULL columns as
--     trigger arguments. The 14 triggers on a table that has such columns are re-created with them;
--     the other 15 tables keep their trigger, with no argument, and refuse every UPDATE as before.
--   * conversion_provenance_forbid_mutation() (V139): SET NULL of created_by, source_project_id,
--     source_version_id or target_version_id; a cascade from its tenant or target project.
--   * repository_webhook_event_append_only() (V227): a cascade from its tenant, repository or
--     subscription.
--   * slate_{cache,function,insight,security,release}_audit_append_only() (V186–V190): SET NULL of
--     actor_id; a cascade from the tenant, environment or release.
--     slate_{preview_audit,provider_status}_append_only() (V197): a cascade from the tenant or preview
--     build.
--   * slate_release_immutability_guard() (V186): actor_id may go to NULL; any other change to it is
--     still refused. Its list of changed columns is now built with array_append(): V186's
--     `text[] || 'literal'` parsed the literal as an array and failed with "malformed array literal"
--     (22P02) instead of the guard's own message (23514).
--   * version_overlays_refuse_update() (V385): SET NULL of created_by.
--
-- A caller can still write the same change the database makes (UPDATE … SET created_by = NULL), as
-- with the guards that already allowed it: it removes a reference, never rewrites what a row says.
-- Everything else — any other UPDATE, a DELETE while every cascade parent exists — is refused as
-- before.
--
-- Lock impact:
--   * CREATE OR REPLACE FUNCTION locks only the function.
--   * Each DROP TRIGGER / CREATE TRIGGER pair takes a SHARE ROW EXCLUSIVE lock on its table (14
--     tables) for a catalog change: writes to that table wait for the migration's transaction;
--     reads do not. No table is scanned or rewritten, and no row is changed.
--
-- Rollback notes:
--   Re-create each guard function from the script that created it (V128, V139, V186–V190, V197,
--   V227, V385). Re-create the 14 triggers listed below without arguments:
--     DROP TRIGGER IF EXISTS trigger_<table>_immutable ON apiome.<table>;
--     CREATE TRIGGER trigger_<table>_immutable BEFORE UPDATE ON apiome.<table>
--       FOR EACH ROW EXECUTE FUNCTION apiome.mcp_forbid_row_mutation();
--   then DROP FUNCTION IF EXISTS apiome.only_columns_nulled(JSONB, JSONB, TEXT[]),
--   apiome.cascade_parent_gone(REGCLASS, JSONB). Deleting a user, project or tenant that holds these
--   rows, and the two verification purges, fail again after a rollback.

SET search_path TO apiome, public;

-- ---------------------------------------------------------------------------------------------------
-- The two changes a guard lets through.
-- ---------------------------------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION only_columns_nulled(p_old JSONB, p_new JSONB, p_columns TEXT[])
RETURNS BOOLEAN AS $$
    SELECT p_new IS DISTINCT FROM p_old
       AND (p_new - COALESCE(p_columns, '{}'::TEXT[])) = (p_old - COALESCE(p_columns, '{}'::TEXT[]))
       AND NOT EXISTS (
           SELECT 1
           FROM unnest(COALESCE(p_columns, '{}'::TEXT[])) AS c(name)
           WHERE (p_new -> c.name) IS DISTINCT FROM (p_old -> c.name)
             AND (p_new -> c.name) IS DISTINCT FROM 'null'::JSONB
       );
$$ LANGUAGE sql IMMUTABLE;

COMMENT ON FUNCTION only_columns_nulled(JSONB, JSONB, TEXT[]) IS
    'True when a row changed (p_old → p_new, as to_jsonb of the row) and every column that changed is '
    'one of p_columns and is now NULL: the UPDATE an ON DELETE SET NULL foreign key runs. What a '
    'write-once guard lets through on UPDATE (RDB-12, #7781).';

CREATE OR REPLACE FUNCTION cascade_parent_gone(p_table REGCLASS, p_row JSONB)
RETURNS BOOLEAN AS $$
DECLARE
    fk RECORD;
    v_gone BOOLEAN;
BEGIN
    -- Each ON DELETE CASCADE foreign key of the table, as "parent column = this row's value" tests.
    FOR fk IN
        SELECT format('%I.%I', pn.nspname, pc.relname) AS parent,
               string_agg(format('p.%I = ($1 ->> %L)::%s', pa.attname, ca.attname,
                                 format_type(pa.atttypid, pa.atttypmod)), ' AND ' ORDER BY k.ord) AS match,
               bool_or(p_row ->> ca.attname IS NULL) AS has_null
        FROM pg_constraint c
        CROSS JOIN LATERAL unnest(c.conkey, c.confkey) WITH ORDINALITY AS k(child_col, parent_col, ord)
        JOIN pg_attribute ca ON ca.attrelid = c.conrelid AND ca.attnum = k.child_col
        JOIN pg_attribute pa ON pa.attrelid = c.confrelid AND pa.attnum = k.parent_col
        JOIN pg_class pc ON pc.oid = c.confrelid
        JOIN pg_namespace pn ON pn.oid = pc.relnamespace
        WHERE c.conrelid = p_table AND c.contype = 'f' AND c.confdeltype = 'c'
        GROUP BY c.oid, pn.nspname, pc.relname
    LOOP
        -- A NULL reference has no parent to lose.
        CONTINUE WHEN fk.has_null;
        EXECUTE format('SELECT NOT EXISTS (SELECT 1 FROM %s p WHERE %s)', fk.parent, fk.match)
            INTO v_gone USING p_row;
        IF v_gone THEN
            RETURN TRUE;
        END IF;
    END LOOP;
    RETURN FALSE;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION cascade_parent_gone(REGCLASS, JSONB) IS
    'True when p_row (to_jsonb of a row of p_table) references, through an ON DELETE CASCADE foreign '
    'key, a parent row that no longer exists: the DELETE that cascade runs. What a write-once guard '
    'lets through on DELETE (RDB-12, #7781).';

-- ---------------------------------------------------------------------------------------------------
-- mcp_forbid_row_mutation() — the trigger arguments name the table's SET NULL columns.
-- ---------------------------------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION mcp_forbid_row_mutation()
RETURNS TRIGGER AS $$
BEGIN
    -- The database's own change: a referenced row was deleted and ON DELETE SET NULL cleared the
    -- reference. TG_ARGV names the columns that may go to NULL; with no argument nothing may.
    IF TG_OP = 'UPDATE' AND apiome.only_columns_nulled(to_jsonb(OLD), to_jsonb(NEW), TG_ARGV) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'Table %.% is immutable; rows are write-once and cannot be updated',
        TG_TABLE_SCHEMA, TG_TABLE_NAME
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION mcp_forbid_row_mutation() IS
    'Trigger guard that rejects UPDATEs, enforcing write-once immutability (#3653). The trigger '
    'arguments name the ON DELETE SET NULL columns that may go to NULL when their referenced row is '
    'deleted; nothing else may change (RDB-12, #7781).';

DROP TRIGGER IF EXISTS trigger_conversion_evidence_snapshot_immutable ON conversion_evidence_snapshot;
CREATE TRIGGER trigger_conversion_evidence_snapshot_immutable
    BEFORE UPDATE ON conversion_evidence_snapshot
    FOR EACH ROW EXECUTE FUNCTION mcp_forbid_row_mutation('created_by');

DROP TRIGGER IF EXISTS trigger_import_export_quality_policies_immutable ON import_export_quality_policies;
CREATE TRIGGER trigger_import_export_quality_policies_immutable
    BEFORE UPDATE ON import_export_quality_policies
    FOR EACH ROW EXECUTE FUNCTION mcp_forbid_row_mutation('actor_user_id');

DROP TRIGGER IF EXISTS trigger_intake_secret_scrub_policies_immutable ON intake_secret_scrub_policies;
CREATE TRIGGER trigger_intake_secret_scrub_policies_immutable
    BEFORE UPDATE ON intake_secret_scrub_policies
    FOR EACH ROW EXECUTE FUNCTION mcp_forbid_row_mutation('actor_user_id');

DROP TRIGGER IF EXISTS trigger_lint_finding_decision_events_immutable ON lint_finding_decision_events;
CREATE TRIGGER trigger_lint_finding_decision_events_immutable
    BEFORE UPDATE ON lint_finding_decision_events
    FOR EACH ROW EXECUTE FUNCTION mcp_forbid_row_mutation('actor_user_id', 'policy_version_id');

DROP TRIGGER IF EXISTS trigger_lint_policy_evaluations_immutable ON lint_policy_evaluations;
CREATE TRIGGER trigger_lint_policy_evaluations_immutable
    BEFORE UPDATE ON lint_policy_evaluations
    FOR EACH ROW EXECUTE FUNCTION mcp_forbid_row_mutation('axis_evaluation_id', 'evidence_run_id');

DROP TRIGGER IF EXISTS trigger_payload_analysis_immutable ON payload_analysis;
CREATE TRIGGER trigger_payload_analysis_immutable
    BEFORE UPDATE ON payload_analysis
    FOR EACH ROW EXECUTE FUNCTION mcp_forbid_row_mutation('created_by');

DROP TRIGGER IF EXISTS trigger_provider_verification_report_immutable ON provider_verification_report;
CREATE TRIGGER trigger_provider_verification_report_immutable
    BEFORE UPDATE ON provider_verification_report
    FOR EACH ROW EXECUTE FUNCTION mcp_forbid_row_mutation('created_by', 'target_id');

DROP TRIGGER IF EXISTS trigger_style_guide_policy_versions_immutable ON style_guide_policy_versions;
CREATE TRIGGER trigger_style_guide_policy_versions_immutable
    BEFORE UPDATE ON style_guide_policy_versions
    FOR EACH ROW EXECUTE FUNCTION mcp_forbid_row_mutation('actor_user_id');

DROP TRIGGER IF EXISTS trigger_style_guide_revisions_immutable ON style_guide_revisions;
CREATE TRIGGER trigger_style_guide_revisions_immutable
    BEFORE UPDATE ON style_guide_revisions
    FOR EACH ROW EXECUTE FUNCTION mcp_forbid_row_mutation('actor_user_id');

DROP TRIGGER IF EXISTS trigger_verification_policies_immutable ON verification_policies;
CREATE TRIGGER trigger_verification_policies_immutable
    BEFORE UPDATE ON verification_policies
    FOR EACH ROW EXECUTE FUNCTION mcp_forbid_row_mutation('actor_user_id');

DROP TRIGGER IF EXISTS trigger_verification_policy_evaluations_immutable ON verification_policy_evaluations;
CREATE TRIGGER trigger_verification_policy_evaluations_immutable
    BEFORE UPDATE ON verification_policy_evaluations
    FOR EACH ROW EXECUTE FUNCTION mcp_forbid_row_mutation('actor_user_id', 'policy_version_id');

DROP TRIGGER IF EXISTS trigger_verification_run_immutable ON verification_run;
CREATE TRIGGER trigger_verification_run_immutable
    BEFORE UPDATE ON verification_run
    FOR EACH ROW EXECUTE FUNCTION mcp_forbid_row_mutation('recorded_by', 'target_id');

DROP TRIGGER IF EXISTS trigger_verification_schedule_run_immutable ON verification_schedule_run;
CREATE TRIGGER trigger_verification_schedule_run_immutable
    BEFORE UPDATE ON verification_schedule_run
    FOR EACH ROW EXECUTE FUNCTION mcp_forbid_row_mutation('report_id');

DROP TRIGGER IF EXISTS trigger_verification_target_audit_immutable ON verification_target_audit;
CREATE TRIGGER trigger_verification_target_audit_immutable
    BEFORE UPDATE ON verification_target_audit
    FOR EACH ROW EXECUTE FUNCTION mcp_forbid_row_mutation('actor_id', 'target_id');

-- ---------------------------------------------------------------------------------------------------
-- conversion_provenance (V139).
-- ---------------------------------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION conversion_provenance_forbid_mutation()
RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND apiome.only_columns_nulled(to_jsonb(OLD), to_jsonb(NEW),
            ARRAY['created_by', 'source_project_id', 'source_version_id', 'target_version_id']) THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' AND apiome.cascade_parent_gone(TG_RELID, to_jsonb(OLD)) THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION
        'apiome.conversion_provenance is append-only (row %): conversion provenance is an immutable '
        'audit record; a re-convert appends a new row rather than mutating an existing one',
        OLD.id
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION conversion_provenance_forbid_mutation() IS
    'Append-only guard for conversion_provenance (#4006): refuses UPDATE and DELETE, except the '
    'database''s own ON DELETE SET NULL of a deleted user, project or version and ON DELETE CASCADE '
    'from a deleted tenant or target project (RDB-12, #7781).';

-- ---------------------------------------------------------------------------------------------------
-- repository_webhook_event (V227).
-- ---------------------------------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION repository_webhook_event_append_only()
RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'DELETE' AND apiome.cascade_parent_gone(TG_RELID, to_jsonb(OLD)) THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION
        'repository_webhook_event is append-only: % is not permitted', TG_OP
        USING ERRCODE = '23514';
END;
$$ LANGUAGE plpgsql;

-- ---------------------------------------------------------------------------------------------------
-- Slate audit ledgers (V186–V190, V197). Five name a user in actor_id; two name none.
-- ---------------------------------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION slate_cache_audit_append_only()
RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND apiome.only_columns_nulled(to_jsonb(OLD), to_jsonb(NEW), ARRAY['actor_id']) THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' AND apiome.cascade_parent_gone(TG_RELID, to_jsonb(OLD)) THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION
        'slate_cache_audit is append-only: % is not permitted', TG_OP
        USING ERRCODE = '23514';
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION slate_function_audit_append_only()
RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND apiome.only_columns_nulled(to_jsonb(OLD), to_jsonb(NEW), ARRAY['actor_id']) THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' AND apiome.cascade_parent_gone(TG_RELID, to_jsonb(OLD)) THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION
        'slate_function_audit is append-only: % is not permitted', TG_OP
        USING ERRCODE = '23514';
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION slate_insight_audit_append_only()
RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND apiome.only_columns_nulled(to_jsonb(OLD), to_jsonb(NEW), ARRAY['actor_id']) THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' AND apiome.cascade_parent_gone(TG_RELID, to_jsonb(OLD)) THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION
        'slate_insight_audit is append-only: % is not permitted', TG_OP
        USING ERRCODE = '23514';
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION slate_security_audit_append_only()
RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND apiome.only_columns_nulled(to_jsonb(OLD), to_jsonb(NEW), ARRAY['actor_id']) THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' AND apiome.cascade_parent_gone(TG_RELID, to_jsonb(OLD)) THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION
        'slate_security_audit is append-only: % is not permitted', TG_OP
        USING ERRCODE = '23514';
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION slate_release_audit_append_only()
RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND apiome.only_columns_nulled(to_jsonb(OLD), to_jsonb(NEW), ARRAY['actor_id']) THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' AND apiome.cascade_parent_gone(TG_RELID, to_jsonb(OLD)) THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION
        'slate_release_audit is append-only: % is not permitted', TG_OP
        USING ERRCODE = '23514';
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION slate_preview_audit_append_only()
RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'DELETE' AND apiome.cascade_parent_gone(TG_RELID, to_jsonb(OLD)) THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION
        'slate_preview_audit is append-only: % is not permitted', TG_OP
        USING ERRCODE = '23514';
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION slate_provider_status_append_only()
RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'DELETE' AND apiome.cascade_parent_gone(TG_RELID, to_jsonb(OLD)) THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION
        'slate_provider_status_deliveries is append-only: % is not permitted', TG_OP
        USING ERRCODE = '23514';
END;
$$ LANGUAGE plpgsql;

-- ---------------------------------------------------------------------------------------------------
-- slate_releases (V186): the actor may go to NULL when the user is deleted.
-- ---------------------------------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION slate_release_immutability_guard()
RETURNS TRIGGER AS $$
DECLARE
    v_changed TEXT[] := ARRAY[]::TEXT[];
BEGIN
    IF NEW.id             IS DISTINCT FROM OLD.id             THEN v_changed := array_append(v_changed, 'id');             END IF;
    IF NEW.tenant_id      IS DISTINCT FROM OLD.tenant_id      THEN v_changed := array_append(v_changed, 'tenant_id');      END IF;
    IF NEW.site_id        IS DISTINCT FROM OLD.site_id        THEN v_changed := array_append(v_changed, 'site_id');        END IF;
    IF NEW.environment_id IS DISTINCT FROM OLD.environment_id THEN v_changed := array_append(v_changed, 'environment_id'); END IF;
    IF NEW.release_ref    IS DISTINCT FROM OLD.release_ref    THEN v_changed := array_append(v_changed, 'release_ref');    END IF;
    IF NEW.source_commit  IS DISTINCT FROM OLD.source_commit  THEN v_changed := array_append(v_changed, 'source_commit');  END IF;
    IF NEW.source_ref     IS DISTINCT FROM OLD.source_ref     THEN v_changed := array_append(v_changed, 'source_ref');     END IF;
    IF NEW.source_message IS DISTINCT FROM OLD.source_message THEN v_changed := array_append(v_changed, 'source_message'); END IF;
    -- ON DELETE SET NULL clears the actor when the user is deleted; actor_name keeps who it was.
    IF NEW.actor_id IS DISTINCT FROM OLD.actor_id AND NEW.actor_id IS NOT NULL THEN
        v_changed := array_append(v_changed, 'actor_id');
    END IF;
    IF NEW.actor_name     IS DISTINCT FROM OLD.actor_name     THEN v_changed := array_append(v_changed, 'actor_name');     END IF;
    IF NEW.actor_kind     IS DISTINCT FROM OLD.actor_kind     THEN v_changed := array_append(v_changed, 'actor_kind');     END IF;
    IF NEW.impact         IS DISTINCT FROM OLD.impact         THEN v_changed := array_append(v_changed, 'impact');         END IF;
    IF NEW.created_at     IS DISTINCT FROM OLD.created_at     THEN v_changed := array_append(v_changed, 'created_at');     END IF;

    -- The artifact may be attached exactly once, when the build that produced it finishes.
    -- Re-pointing an existing release at different bytes is the supply-chain failure this whole
    -- table exists to prevent: it would let approved-and-audited history serve something else.
    IF OLD.artifact_id IS NOT NULL AND NEW.artifact_id IS DISTINCT FROM OLD.artifact_id THEN
        v_changed := array_append(v_changed, 'artifact_id');
    END IF;

    IF array_length(v_changed, 1) > 0 THEN
        RAISE EXCEPTION
            'slate_releases is immutable: % cannot change after the release is created',
            array_to_string(v_changed, ', ')
            USING ERRCODE = '23514';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- ---------------------------------------------------------------------------------------------------
-- version_overlays (V385).
-- ---------------------------------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION version_overlays_refuse_update()
RETURNS TRIGGER AS $$
BEGIN
    IF apiome.only_columns_nulled(to_jsonb(OLD), to_jsonb(NEW), ARRAY['created_by']) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'version_overlays rows are write-once; replace with DELETE + INSERT'
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;
