-- Permanent erasure of a deleted workspace, and user deletes that keep evidence (RDB-13, #7782).
--
-- 321 foreign keys cascade from `tenants`, yet `DELETE FROM tenants` fails as soon as one class
-- exists: `classes`, `properties`, `property_templates`, `source_change_audit` and others reference
-- their parent without ON DELETE CASCADE. So there was no way to erase a workspace.
--
-- The deletion model (owner decisions on #7782, 2026-12-05):
--
--   * A workspace is soft-deleted first (`tenants.deleted_at`), can be restored for 30 days, and is
--     then purged. `apiome.purge_tenant(uuid, integer)` is the only supported way to remove it. It
--     refuses a live workspace.
--   * A user is soft-deleted (`apiome.soft_delete_user`, V512). The row stays, so the NOT NULL
--     RESTRICT keys `projects.creator_id` and `versions.creator_id` stay as they are.
--   * The keys that do not cascade stay too. They stop a stray DELETE from taking a workspace's
--     content or its audit rows; the purge deletes in an order that satisfies them.
--
-- This script:
--
--   1. Adds `tenant_purges`, one row per purge (when, and how many rows of each table), which
--      outlives the workspace; and `tenant_purge_steps`, the plan of a purge in progress.
--   2. Adds `plan_tenant_purge(uuid)`. It reads the foreign keys from the catalog, so a table added
--      later is covered without a change here, and lists the workspace's tables with every
--      referencing table before the one it references.
--   3. Adds `purge_tenant(uuid, integer)`: one bounded step. It deletes at most `p_batch` rows from
--      at most 25 tables and returns false; the caller commits and calls again until it returns true.
--      An interrupted purge goes on where it stopped. A transaction per step also keeps the lock
--      table small: the schema has about 2,500 tables and indexes.
--   4. Adds `tenant_purges_due(integer, integer, timestamptz)`: what the daily job purges.
--   5. Refuses to restore a workspace once its purge has begun (trigger on `tenants`).
--   6. `verification_target_probe_consents.approved_by` was ON DELETE CASCADE: deleting a user
--      deleted the evidence of who allowed a probe. It is now nullable and ON DELETE SET NULL, and
--      `approved_by_label` keeps who it was. A trigger fills the label, whoever inserts the row.
--      The other 27 keys that cascade from `users` hold the account's own rows (sessions, sign-ins,
--      memberships, pins, locks, preferences): without the user they mean nothing, and in eight of
--      them the user is part of the primary key.
--
-- Tables with a `tenant_id` and no foreign key to `tenants` are listed, each with its reason, in
-- apiome-db/test/purge-tenant.test.ts. The four `document_*` tables outlive the workspace: the
-- document lifecycle job removes their rows together with the stored files.
--
-- Lock impact:
--   * CREATE TRIGGER on `tenants` takes SHARE ROW EXCLUSIVE until commit: writes to `tenants` wait,
--     reads do not. No scan.
--   * `verification_target_probe_consents` is locked ACCESS EXCLUSIVE until commit and scanned to
--     fill the label and to validate the new key. It holds one row per probe consent granted, so
--     this is short. `users` is locked SHARE ROW EXCLUSIVE for the new key: writes to it wait.
--   * Nothing is purged by this script.
--
-- Rollback: roll back apiome-rest, apiome-ui and the apiome-db CLI first, then
--   DROP TRIGGER IF EXISTS trg_tenants_no_restore_once_purging ON apiome.tenants;
--   DROP FUNCTION IF EXISTS apiome.tenants_no_restore_once_purging();
--   DROP FUNCTION IF EXISTS apiome.tenant_purges_due(INTEGER, INTEGER, TIMESTAMPTZ);
--   DROP FUNCTION IF EXISTS apiome.purge_tenant(UUID, INTEGER);
--   DROP FUNCTION IF EXISTS apiome.plan_tenant_purge(UUID);
--   DROP TABLE IF EXISTS apiome.tenant_purge_steps, apiome.tenant_purges;
--   DROP TRIGGER IF EXISTS trigger_verification_target_probe_consents_label
--     ON apiome.verification_target_probe_consents;
--   DROP FUNCTION IF EXISTS apiome.verification_target_probe_consent_label();
--   Re-create verification_target_probe_consent_guard() from V386, drop `approved_by_label`, and put
--   the key back ON DELETE CASCADE; `approved_by` can be NOT NULL again only if no approver was
--   deleted. A purged workspace cannot be brought back except from a backup.

SET search_path TO apiome, public;

-- ---------------------------------------------------------------------------------------------------
-- The record of each purge, and the plan of one in progress.
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tenant_purges (
    tenant_id          UUID PRIMARY KEY,
    tenant_slug        TEXT NOT NULL,
    tenant_deleted_at  TIMESTAMPTZ NOT NULL,
    started_at         TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    planned_at         TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at       TIMESTAMPTZ,
    rows_deleted       JSONB NOT NULL DEFAULT '{}'::jsonb
);

COMMENT ON TABLE tenant_purges IS
    'One row per workspace whose purge began (RDB-13, #7782). Outlives the workspace, so tenant_id has '
    'no foreign key. completed_at is NULL while the purge is in progress.';
COMMENT ON COLUMN tenant_purges.rows_deleted IS
    'Table name to rows the purge deleted from it. Rows that went with their parent through '
    'ON DELETE CASCADE are not counted.';

CREATE TABLE IF NOT EXISTS tenant_purge_steps (
    tenant_id      UUID NOT NULL REFERENCES tenant_purges(tenant_id) ON DELETE CASCADE,
    table_name     TEXT NOT NULL,
    row_condition  TEXT NOT NULL,
    position       INTEGER,
    done           BOOLEAN NOT NULL DEFAULT false,
    PRIMARY KEY (tenant_id, table_name)
);

COMMENT ON TABLE tenant_purge_steps IS
    'The tables a purge in progress empties, in order, each with the SQL condition that selects the '
    'workspace''s rows ($1 is the workspace). Removed when the purge completes (RDB-13, #7782).';

-- ---------------------------------------------------------------------------------------------------
-- The plan: which rows belong to a workspace, and in which order they can go.
-- ---------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION plan_tenant_purge(p_tenant_id UUID)
RETURNS INTEGER AS $$
DECLARE
    -- Every foreign key between two different tables of the schema, as parallel arrays: the
    -- referencing table, the referenced one, the ON DELETE action, and "(columns) IN (SELECT …".
    v_child TEXT[];
    v_parent TEXT[];
    v_action TEXT[];
    v_match TEXT[];
    v_followed TEXT[];
    v_ignored TEXT[];
    v_position INTEGER := 0;
    v_changed INTEGER;
BEGIN
    SELECT array_agg(f.child), array_agg(f.parent), array_agg(f.action), array_agg(f.match)
      INTO v_child, v_parent, v_action, v_match
      FROM (
        SELECT format('%I.%I', cn.nspname, cc.relname) AS child,
               format('%I.%I', pn.nspname, pc.relname) AS parent,
               k.confdeltype::TEXT AS action,
               format('(%s) IN (SELECT %s FROM %I.%I WHERE ',
                      string_agg(quote_ident(ca.attname), ', ' ORDER BY u.ord),
                      string_agg(quote_ident(pa.attname), ', ' ORDER BY u.ord),
                      pn.nspname, pc.relname) AS match
          FROM pg_constraint k
          CROSS JOIN LATERAL unnest(k.conkey, k.confkey) WITH ORDINALITY AS u(child_col, parent_col, ord)
          JOIN pg_attribute ca ON ca.attrelid = k.conrelid AND ca.attnum = u.child_col
          JOIN pg_attribute pa ON pa.attrelid = k.confrelid AND pa.attnum = u.parent_col
          JOIN pg_class cc ON cc.oid = k.conrelid
          JOIN pg_namespace cn ON cn.oid = cc.relnamespace
          JOIN pg_class pc ON pc.oid = k.confrelid
          JOIN pg_namespace pn ON pn.oid = pc.relnamespace
         WHERE k.contype = 'f' AND k.conrelid <> k.confrelid
           AND cn.nspname = 'apiome' AND pn.nspname = 'apiome'
         GROUP BY k.oid, cn.nspname, cc.relname, pn.nspname, pc.relname, k.confdeltype
      ) f;

    -- `tenants` itself is in the plan while it is made, so that every table is found the same way.
    DELETE FROM apiome.tenant_purge_steps WHERE tenant_id = p_tenant_id;
    INSERT INTO apiome.tenant_purge_steps (tenant_id, table_name, row_condition)
    VALUES (p_tenant_id, 'apiome.tenants', 'id = $1');

    -- Which rows: those that reference a row already selected, one key further out each time. A
    -- table belongs to the workspace through its ON DELETE CASCADE keys ('c'). Only when none leads
    -- there does a key that blocks the delete count (NO ACTION 'a', RESTRICT 'r'). So a row of
    -- another workspace that merely refers to this one is never selected.
    LOOP
        FOREACH v_followed SLICE 1 IN ARRAY ARRAY[['c', 'c'], ['a', 'r']] LOOP
            INSERT INTO apiome.tenant_purge_steps (tenant_id, table_name, row_condition)
            SELECT p_tenant_id, e.child,
                   string_agg(CASE WHEN e.parent = 'apiome.tenants'
                                   THEN replace(e.match, ' IN (SELECT id FROM apiome.tenants WHERE ', ' = $1')
                                   ELSE e.match || p.row_condition || ')' END, ' OR ' ORDER BY e.match)
              FROM unnest(v_child, v_parent, v_action, v_match) AS e(child, parent, action, match)
              JOIN apiome.tenant_purge_steps p ON p.tenant_id = p_tenant_id AND p.table_name = e.parent
             WHERE e.action = ANY (v_followed)
               AND NOT EXISTS (SELECT 1 FROM apiome.tenant_purge_steps s
                                WHERE s.tenant_id = p_tenant_id AND s.table_name = e.child)
             GROUP BY e.child;
            GET DIAGNOSTICS v_changed = ROW_COUNT;
            EXIT WHEN v_changed > 0;
        END LOOP;
        EXIT WHEN v_changed = 0;
    END LOOP;

    -- In which order: a table once every table that references it is placed. Where keys form a
    -- circle, first the SET NULL keys are left out of the rule, then the CASCADE ones: the database
    -- settles those itself. One table at a time then, so that no more keys are left out than needed.
    LOOP
        FOREACH v_ignored SLICE 1 IN ARRAY ARRAY[['-', '-'], ['n', '-'], ['n', 'c']] LOOP
            UPDATE apiome.tenant_purge_steps t
               SET position = v_position + 1
             WHERE t.tenant_id = p_tenant_id
               AND t.table_name IN (
                   SELECT s.table_name
                     FROM apiome.tenant_purge_steps s
                    WHERE s.tenant_id = p_tenant_id AND s.position IS NULL
                      AND NOT EXISTS (
                          SELECT 1
                            FROM unnest(v_child, v_parent, v_action) AS e(child, parent, action)
                            JOIN apiome.tenant_purge_steps c
                              ON c.tenant_id = p_tenant_id AND c.table_name = e.child AND c.position IS NULL
                           WHERE e.parent = s.table_name AND e.action <> ALL (v_ignored))
                    ORDER BY s.table_name
                    LIMIT CASE WHEN v_ignored[1] = '-' THEN NULL ELSE 1 END);
            GET DIAGNOSTICS v_changed = ROW_COUNT;
            EXIT WHEN v_changed > 0;
        END LOOP;
        EXIT WHEN v_changed = 0;
        v_position := v_position + 1;
    END LOOP;

    IF EXISTS (SELECT 1 FROM apiome.tenant_purge_steps WHERE tenant_id = p_tenant_id AND position IS NULL) THEN
        RAISE EXCEPTION 'tables that block each other''s delete cannot be ordered: %',
            (SELECT string_agg(table_name, ', ' ORDER BY table_name) FROM apiome.tenant_purge_steps
              WHERE tenant_id = p_tenant_id AND position IS NULL);
    END IF;

    -- The workspace's own row goes last, and by itself.
    DELETE FROM apiome.tenant_purge_steps WHERE tenant_id = p_tenant_id AND table_name = 'apiome.tenants';
    SELECT count(*) INTO v_changed FROM apiome.tenant_purge_steps WHERE tenant_id = p_tenant_id;
    RETURN v_changed;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION plan_tenant_purge(UUID) IS
    'Write tenant_purge_steps for a workspace: each table that holds its rows, how to select them, and '
    'an order in which they can be deleted, read from the foreign keys. Returns the number of tables. '
    'Called by purge_tenant(); needs its tenant_purges row (RDB-13, #7782).';

-- ---------------------------------------------------------------------------------------------------
-- The purge, one bounded step a call.
-- ---------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION purge_tenant(p_tenant_id UUID, p_batch INTEGER DEFAULT 10000)
RETURNS BOOLEAN AS $$
DECLARE
    v_tenant RECORD;
    v_purge RECORD;
    v_step RECORD;
    v_left INTEGER := GREATEST(p_batch, 1);
    v_rows INTEGER;
    v_visited INTEGER := 0;
    v_deleted JSONB := '{}'::jsonb;
BEGIN
    -- Locked: no second purge, no restore, and no new row that references the workspace meanwhile.
    SELECT t.slug, t.deleted_at INTO v_tenant FROM apiome.tenants t WHERE t.id = p_tenant_id FOR UPDATE;
    IF NOT FOUND THEN
        UPDATE apiome.tenant_purges SET completed_at = COALESCE(completed_at, CURRENT_TIMESTAMP)
         WHERE tenant_id = p_tenant_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'workspace % does not exist', p_tenant_id USING ERRCODE = 'no_data_found';
        END IF;
        RETURN true;
    END IF;
    IF v_tenant.deleted_at IS NULL THEN
        RAISE EXCEPTION 'workspace % is not deleted: only a soft-deleted workspace can be purged', p_tenant_id
            USING ERRCODE = 'object_not_in_prerequisite_state';
    END IF;

    -- The first call only plans. So does one that finds a plan older than a day: an upgrade may have
    -- added or dropped tables since. Tables that are empty by then cost one lookup each.
    SELECT p.planned_at INTO v_purge FROM apiome.tenant_purges p WHERE p.tenant_id = p_tenant_id;
    IF NOT FOUND OR v_purge.planned_at < CURRENT_TIMESTAMP - INTERVAL '1 day' THEN
        INSERT INTO apiome.tenant_purges (tenant_id, tenant_slug, tenant_deleted_at)
        VALUES (p_tenant_id, v_tenant.slug, v_tenant.deleted_at)
        ON CONFLICT (tenant_id) DO UPDATE SET planned_at = CURRENT_TIMESTAMP;
        PERFORM apiome.plan_tenant_purge(p_tenant_id);
        RETURN false;
    END IF;

    FOR v_step IN
        SELECT s.table_name, s.row_condition FROM apiome.tenant_purge_steps s
         WHERE s.tenant_id = p_tenant_id AND NOT s.done
         ORDER BY s.position, s.table_name
         LIMIT 25
    LOOP
        v_visited := v_visited + 1;
        BEGIN
            EXECUTE format('DELETE FROM %1$s WHERE ctid = ANY (ARRAY(SELECT ctid FROM %1$s WHERE %2$s LIMIT $2))',
                           v_step.table_name, v_step.row_condition)
              USING p_tenant_id, v_left;
            GET DIAGNOSTICS v_rows = ROW_COUNT;
        EXCEPTION WHEN restrict_violation OR check_violation THEN
            -- A write-once guard: it lets a row go only with its parent (V504), so it goes then.
            v_rows := 0;
        END;
        IF v_rows > 0 THEN
            v_deleted := v_deleted || jsonb_build_object(v_step.table_name, v_rows);
        END IF;
        EXIT WHEN v_rows = v_left;  -- the batch is used up; the table may hold more
        v_left := v_left - v_rows;
        UPDATE apiome.tenant_purge_steps SET done = true
         WHERE tenant_id = p_tenant_id AND table_name = v_step.table_name;
    END LOOP;

    IF v_visited > 0 THEN
        UPDATE apiome.tenant_purges p
           SET rows_deleted = p.rows_deleted || COALESCE((
                   SELECT jsonb_object_agg(d.key, d.value::BIGINT + COALESCE((p.rows_deleted ->> d.key)::BIGINT, 0))
                     FROM jsonb_each_text(v_deleted) d), '{}'::jsonb)
         WHERE p.tenant_id = p_tenant_id;
        RETURN false;
    END IF;

    DELETE FROM apiome.tenants WHERE id = p_tenant_id;
    DELETE FROM apiome.tenant_purge_steps WHERE tenant_id = p_tenant_id;
    UPDATE apiome.tenant_purges SET completed_at = CURRENT_TIMESTAMP WHERE tenant_id = p_tenant_id;
    RETURN true;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION purge_tenant(UUID, INTEGER) IS
    'Permanently delete a soft-deleted workspace, one bounded step a call: at most p_batch rows of at '
    'most 25 tables. Commit and call again until it returns true. Refuses a live workspace. Recorded in '
    'tenant_purges (RDB-13, #7782).';

-- ---------------------------------------------------------------------------------------------------
-- What the daily job purges.
-- ---------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION tenant_purges_due(
    p_retention_days INTEGER DEFAULT 30,
    p_limit INTEGER DEFAULT 20,
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
)
RETURNS TABLE (tenant_id UUID) AS $$
    SELECT t.id
      FROM apiome.tenants t
      LEFT JOIN apiome.tenant_purges p ON p.tenant_id = t.id
     WHERE t.deleted_at IS NOT NULL
       AND (p.tenant_id IS NOT NULL
            OR t.deleted_at <= p_now - (GREATEST(p_retention_days, 1) * INTERVAL '1 day'))
       -- The settings and credentials of a workspace's own bucket are rows of the workspace: its
       -- files have to go first (document lifecycle job), or nothing could reach them any more.
       AND (NOT EXISTS (SELECT 1 FROM apiome.tenant_document_stores d WHERE d.tenant_id = t.id)
            OR EXISTS (SELECT 1 FROM apiome.document_tenant_purges f WHERE f.tenant_id = t.id))
     ORDER BY t.deleted_at
     LIMIT GREATEST(p_limit, 1);
$$ LANGUAGE sql STABLE;

COMMENT ON FUNCTION tenant_purges_due(INTEGER, INTEGER, TIMESTAMPTZ) IS
    'Workspaces to purge: soft-deleted at least p_retention_days (at least 1) ago, or with a purge '
    'already begun; not one with its own document bucket until its files are deleted. Oldest first '
    '(RDB-13, #7782).';

-- ---------------------------------------------------------------------------------------------------
-- No restore once rows are gone.
-- ---------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION tenants_no_restore_once_purging()
RETURNS TRIGGER AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM apiome.tenant_purges WHERE tenant_id = OLD.id) THEN
        RAISE EXCEPTION 'workspace % cannot be restored: its purge has begun', OLD.id
            USING ERRCODE = 'object_not_in_prerequisite_state';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_tenants_no_restore_once_purging ON tenants;
CREATE TRIGGER trg_tenants_no_restore_once_purging
    BEFORE UPDATE OF deleted_at ON tenants
    FOR EACH ROW
    WHEN (OLD.deleted_at IS NOT NULL AND NEW.deleted_at IS NULL)
    EXECUTE FUNCTION tenants_no_restore_once_purging();

-- ---------------------------------------------------------------------------------------------------
-- Probe consents outlive their approver.
-- ---------------------------------------------------------------------------------------------------
ALTER TABLE verification_target_probe_consents ADD COLUMN IF NOT EXISTS approved_by_label TEXT;

COMMENT ON COLUMN verification_target_probe_consents.approved_by_label IS
    'Who approved, as an e-mail address at the time. Stays when approved_by goes to NULL because the '
    'user was deleted (RDB-13, #7782).';

DROP TRIGGER IF EXISTS trigger_verification_target_probe_consents_guard ON verification_target_probe_consents;

-- A user deleted earlier has a placeholder in `email` and the address in `deleted_email` (V319).
UPDATE verification_target_probe_consents c
   SET approved_by_label = COALESCE(u.deleted_email, u.email)
  FROM users u
 WHERE u.id = c.approved_by AND c.approved_by_label IS NULL;

ALTER TABLE verification_target_probe_consents ALTER COLUMN approved_by DROP NOT NULL;
ALTER TABLE verification_target_probe_consents
    DROP CONSTRAINT IF EXISTS verification_target_probe_consents_approved_by_fkey;
ALTER TABLE verification_target_probe_consents
    ADD CONSTRAINT verification_target_probe_consents_approved_by_fkey
    FOREIGN KEY (approved_by) REFERENCES users(id) ON DELETE SET NULL;

CREATE OR REPLACE FUNCTION verification_target_probe_consent_label()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.approved_by IS NULL THEN
        RAISE EXCEPTION 'a probe consent must name the user who approves it' USING ERRCODE = 'not_null_violation';
    END IF;
    NEW.approved_by_label := (SELECT u.email FROM apiome.users u WHERE u.id = NEW.approved_by);
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trigger_verification_target_probe_consents_label ON verification_target_probe_consents;
CREATE TRIGGER trigger_verification_target_probe_consents_label
    BEFORE INSERT ON verification_target_probe_consents
    FOR EACH ROW EXECUTE FUNCTION verification_target_probe_consent_label();

-- V386's guard, which now also lets ON DELETE SET NULL clear approved_by, on a revoked row too.
CREATE OR REPLACE FUNCTION verification_target_probe_consent_guard()
RETURNS TRIGGER AS $$
BEGIN
    IF apiome.only_columns_nulled(to_jsonb(OLD), to_jsonb(NEW), ARRAY['approved_by']) THEN
        RETURN NEW;
    END IF;
    IF OLD.revoked_at IS NOT NULL THEN
        RAISE EXCEPTION 'verification_target_probe_consents row % is revoked and immutable', OLD.id
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.revoked_at IS NULL
        OR (to_jsonb(NEW) - 'revoked_at' - 'revoked_by') IS DISTINCT FROM
           (to_jsonb(OLD) - 'revoked_at' - 'revoked_by') THEN
        RAISE EXCEPTION 'verification_target_probe_consents rows may only be revoked, never edited'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trigger_verification_target_probe_consents_guard
    BEFORE UPDATE ON verification_target_probe_consents
    FOR EACH ROW
    EXECUTE FUNCTION verification_target_probe_consent_guard();
