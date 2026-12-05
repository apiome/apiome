-- Agreement consent revocation and data recall — CAG-2.5 (#6985).
--
-- CAG-2.2 (V487) lets anybody with `agreements:edit` revoke a consent grant: a `revoked` entry in
-- the append-only consent log. This script adds what the revocation sets off:
--
--   agreement                — one more status, `partially_active`: the agreement is in effect, but
--                              at least one shared class lost its consent by a revocation and is
--                              suspended. It moves back to `active` when every class has consent again.
--   agreement_event          — the status checks take `partially_active`; two more actions:
--                              `suspend` (active → partially_active) and `reinstate`
--                              (partially_active → active).
--   agreement_recall_notice  — new: one per revoked grant. The consumer parties are told to delete or
--                              return the data shared under the grant by `deadline_at` (default 30 days
--                              after the revocation); a consumer acknowledges the notice and confirms
--                              the deletion. A notice not confirmed by its deadline is escalated: the
--                              workspace administrators are emailed and a breach is opened
--                              (`term_id consent-recall/<notice id>`), which makes the agreement
--                              `violated`.
--
-- Rules kept by the database:
--
--   1. **Nothing crosses a tenant.** The notice carries `tenant_id` and names its agreement through
--      `(agreement_id, tenant_id)`; deleting an agreement deletes its notices.
--   2. **One notice per revoked grant**: `UNIQUE (grant_id)`.
--   3. **A notice is written once per step.** A trigger refuses every UPDATE except filling the
--      acknowledgement, the deletion confirmation and the escalation, each once (all its columns
--      together, from NULL); a filled step is never changed. The database's own user column → NULL
--      on a user delete is let through. A notice is never deleted on its own.
--   4. **A step is complete or absent**: each step's columns are all set or all NULL, and the
--      deletion is confirmed by a named consumer party.
--   5. **A class is named by id without a foreign key** (like the consent log): a deleted schema must
--      not delete or rewrite the record of the recall.
--
-- Which statuses an agreement moves between, the deadline, the escalation and the emails are
-- apiome-rest's `app.agreement_recall_model` / `app.agreement_recall_store`.
--
-- Online: widened CHECKs, one partial index recreated, one new table. No existing row changes.
--
-- Rollback notes (reverse carefully in shared environments; the recall record is lost):
--   Move every `partially_active` agreement to `active` first, then restore the V488 CHECKs.
--   DROP TABLE IF EXISTS apiome.agreement_recall_notice;
--   DROP FUNCTION IF EXISTS apiome.agreement_recall_notice_write_once();
--   DELETE is not possible on agreement_event (write-once): leave `suspend` / `reinstate` rows and
--   keep the widened CHECKs, or drop the trigger first. Breaches the escalation opened stay in
--   agreement_breach (term_id `consent-recall/<notice id>`).

SET search_path TO apiome, public;

-- ---------------------------------------------------------------------------------------------------
-- 1. agreement — the `partially_active` status
-- ---------------------------------------------------------------------------------------------------
ALTER TABLE agreement DROP CONSTRAINT IF EXISTS agreement_status_check;
ALTER TABLE agreement
    ADD CONSTRAINT agreement_status_check
    CHECK (status IN ('draft', 'in_review', 'active', 'expired', 'terminated', 'violated', 'partially_active'));

COMMENT ON COLUMN agreement.status IS
    'draft | in_review | active | expired | terminated | violated | partially_active (CAG-2.5, #6985: in effect with a suspended shared class)';

-- The engine's scan of agreements in effect by end date (V485) covers the new status too.
DROP INDEX IF EXISTS idx_agreement_in_effect_end;
CREATE INDEX IF NOT EXISTS idx_agreement_in_effect_end
    ON agreement (effective_end, tenant_id)
    WHERE status IN ('active', 'violated', 'partially_active') AND effective_end IS NOT NULL;

-- ---------------------------------------------------------------------------------------------------
-- 2. agreement_event — the new status and its moves
-- ---------------------------------------------------------------------------------------------------
ALTER TABLE agreement_event DROP CONSTRAINT IF EXISTS agreement_event_action_check;
ALTER TABLE agreement_event
    ADD CONSTRAINT agreement_event_action_check
    CHECK (action IN ('create', 'update', 'submit', 'activate', 'terminate', 'propose', 'approve', 'sign',
                      'expire', 'violate', 'restore', 'renew', 'opt_out', 'suspend', 'reinstate'));

COMMENT ON COLUMN agreement_event.action IS
    'create | update | submit | activate | terminate | propose | approve (CAG-1.4, #6978) | sign (CAG-1.5, #6979) | expire | violate | restore (CAG-1.6, #6980) | renew | opt_out (CAG-2.3, #6983) | suspend | reinstate (CAG-2.5, #6985)';

ALTER TABLE agreement_event DROP CONSTRAINT IF EXISTS agreement_event_from_status_check;
ALTER TABLE agreement_event
    ADD CONSTRAINT agreement_event_from_status_check
    CHECK (from_status IS NULL
           OR from_status IN ('draft', 'in_review', 'active', 'expired', 'terminated', 'violated', 'partially_active'));

ALTER TABLE agreement_event DROP CONSTRAINT IF EXISTS agreement_event_to_status_check;
ALTER TABLE agreement_event
    ADD CONSTRAINT agreement_event_to_status_check
    CHECK (to_status IN ('draft', 'in_review', 'active', 'expired', 'terminated', 'violated', 'partially_active'));

-- ---------------------------------------------------------------------------------------------------
-- 3. agreement_recall_notice — the data recall a revocation sends
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agreement_recall_notice (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agreement_id UUID NOT NULL,

    -- The revoked grant (rule 2) and the log entry that revoked it. Both live in agreement_consent,
    -- which is append-only, so neither goes away while the agreement exists.
    grant_id UUID NOT NULL
        CONSTRAINT agreement_recall_notice_grant_fk REFERENCES agreement_consent(id) ON DELETE CASCADE,
    revocation_id UUID NOT NULL
        CONSTRAINT agreement_recall_notice_revocation_fk REFERENCES agreement_consent(id) ON DELETE CASCADE,

    -- What the grant covered, copied so the notice reads on its own (rule 5).
    class_schema_id UUID NOT NULL,
    project_slug TEXT NOT NULL,
    version_label TEXT NOT NULL,
    class_name TEXT NOT NULL
        CONSTRAINT agreement_recall_notice_class_name_check CHECK (length(class_name) BETWEEN 1 AND 200),
    granting_party TEXT NOT NULL
        CONSTRAINT agreement_recall_notice_granting_party_check CHECK (length(granting_party) BETWEEN 1 AND 255),
    -- The consumer parties of the agreement when the notice was sent: a JSON array of names.
    consumer_parties JSONB NOT NULL DEFAULT '[]'::jsonb
        CONSTRAINT agreement_recall_notice_consumer_parties_check
        CHECK (jsonb_typeof(consumer_parties) = 'array' AND jsonb_array_length(consumer_parties) <= 50),
    reason TEXT NOT NULL
        CONSTRAINT agreement_recall_notice_reason_check CHECK (length(reason) BETWEEN 1 AND 1000),

    -- The compliance deadline: `deadline_days` after `created_at`.
    deadline_days INTEGER NOT NULL DEFAULT 30
        CONSTRAINT agreement_recall_notice_deadline_days_check CHECK (deadline_days BETWEEN 1 AND 365),
    deadline_at TIMESTAMP WITH TIME ZONE NOT NULL,

    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_by_label TEXT,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    -- Step 1: a consumer party acknowledges the recall.
    acknowledged_at TIMESTAMP WITH TIME ZONE,
    acknowledged_party TEXT
        CONSTRAINT agreement_recall_notice_acknowledged_party_check
        CHECK (acknowledged_party IS NULL OR length(acknowledged_party) BETWEEN 1 AND 200),
    acknowledged_by UUID REFERENCES users(id) ON DELETE SET NULL,
    acknowledged_by_label TEXT,
    acknowledged_note TEXT
        CONSTRAINT agreement_recall_notice_acknowledged_note_check
        CHECK (acknowledged_note IS NULL OR length(acknowledged_note) BETWEEN 1 AND 1000),

    -- Step 2: a consumer party confirms the data is deleted or returned.
    deletion_confirmed_at TIMESTAMP WITH TIME ZONE,
    deletion_party TEXT
        CONSTRAINT agreement_recall_notice_deletion_party_check
        CHECK (deletion_party IS NULL OR length(deletion_party) BETWEEN 1 AND 200),
    deletion_confirmed_by UUID REFERENCES users(id) ON DELETE SET NULL,
    deletion_confirmed_by_label TEXT,
    deletion_note TEXT
        CONSTRAINT agreement_recall_notice_deletion_note_check
        CHECK (deletion_note IS NULL OR length(deletion_note) BETWEEN 1 AND 1000),
    deletion_evidence_url TEXT
        CONSTRAINT agreement_recall_notice_deletion_evidence_check
        CHECK (deletion_evidence_url IS NULL OR length(deletion_evidence_url) BETWEEN 1 AND 2048),

    -- Escalation: the deadline passed without a deletion confirmation.
    escalated_at TIMESTAMP WITH TIME ZONE,
    breach_id UUID REFERENCES agreement_breach(id) ON DELETE SET NULL,

    -- Rule 4.
    CONSTRAINT agreement_recall_notice_deadline_check CHECK (deadline_at > created_at),
    CONSTRAINT agreement_recall_notice_acknowledged_check
        CHECK ((acknowledged_at IS NULL) = (acknowledged_party IS NULL)),
    CONSTRAINT agreement_recall_notice_deletion_check
        CHECK ((deletion_confirmed_at IS NULL) = (deletion_party IS NULL)),
    CONSTRAINT agreement_recall_notice_deletion_after_ack_check
        CHECK (deletion_confirmed_at IS NULL OR acknowledged_at IS NOT NULL),
    CONSTRAINT agreement_recall_notice_breach_check CHECK (breach_id IS NULL OR escalated_at IS NOT NULL),
    -- Rule 2.
    CONSTRAINT uq_agreement_recall_notice_grant UNIQUE (grant_id),
    -- Rule 1.
    CONSTRAINT agreement_recall_notice_agreement_fk
        FOREIGN KEY (agreement_id, tenant_id)
        REFERENCES agreement (id, tenant_id) ON DELETE CASCADE
);

-- The agreement's notices, newest first; also the referential check of the agreement key.
CREATE INDEX IF NOT EXISTS idx_agreement_recall_notice_agreement
    ON agreement_recall_notice (tenant_id, agreement_id, created_at DESC, id DESC);
-- The engine's scan of open notices by deadline.
CREATE INDEX IF NOT EXISTS idx_agreement_recall_notice_due
    ON agreement_recall_notice (deadline_at)
    WHERE deletion_confirmed_at IS NULL AND escalated_at IS NULL;
-- The referential checks of the other keys.
CREATE INDEX IF NOT EXISTS idx_agreement_recall_notice_revocation
    ON agreement_recall_notice (revocation_id);
CREATE INDEX IF NOT EXISTS idx_agreement_recall_notice_breach
    ON agreement_recall_notice (breach_id) WHERE breach_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_agreement_recall_notice_created_by
    ON agreement_recall_notice (created_by) WHERE created_by IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_agreement_recall_notice_acknowledged_by
    ON agreement_recall_notice (acknowledged_by) WHERE acknowledged_by IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_agreement_recall_notice_deletion_confirmed_by
    ON agreement_recall_notice (deletion_confirmed_by) WHERE deletion_confirmed_by IS NOT NULL;

COMMENT ON TABLE agreement_recall_notice IS
    'The data recall a consent revocation sends to the consumer parties: deadline, acknowledgement, deletion confirmation, escalation (CAG-2.5, #6985)';
COMMENT ON COLUMN agreement_recall_notice.grant_id IS 'The revoked consent grant; one notice per grant';
COMMENT ON COLUMN agreement_recall_notice.revocation_id IS 'The `revoked` entry of the consent log';
COMMENT ON COLUMN agreement_recall_notice.class_schema_id IS
    'The shared class the grant covered; no foreign key, so the record outlives the schema';
COMMENT ON COLUMN agreement_recall_notice.consumer_parties IS
    'The agreement''s consumer parties when the notice was sent (JSON array of names)';
COMMENT ON COLUMN agreement_recall_notice.deadline_at IS
    'When the deletion must be confirmed by: deadline_days after the revocation (default 30)';
COMMENT ON COLUMN agreement_recall_notice.escalated_at IS
    'When the lifecycle engine escalated the notice: deadline passed without a deletion confirmation';
COMMENT ON COLUMN agreement_recall_notice.breach_id IS 'The breach the escalation opened (term_id consent-recall/<id>)';

-- ---------------------------------------------------------------------------------------------------
-- 4. Rule 3 — each step is written once
-- ---------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION apiome.agreement_recall_notice_write_once()
RETURNS trigger AS $$
DECLARE
    kept JSONB;
    old_row JSONB := to_jsonb(OLD);
    new_row JSONB := to_jsonb(NEW);
    user_columns TEXT[] := ARRAY['created_by', 'acknowledged_by', 'deletion_confirmed_by'];
    step_columns TEXT[] := ARRAY[
        'acknowledged_at', 'acknowledged_party', 'acknowledged_by', 'acknowledged_by_label', 'acknowledged_note',
        'deletion_confirmed_at', 'deletion_party', 'deletion_confirmed_by', 'deletion_confirmed_by_label',
        'deletion_note', 'deletion_evidence_url', 'escalated_at', 'breach_id'];
    col TEXT;
BEGIN
    -- What a notice says when it is sent never changes.
    kept := old_row - step_columns - user_columns;
    IF kept IS DISTINCT FROM (new_row - step_columns - user_columns) THEN
        RAISE EXCEPTION 'agreement_recall_notice is write-once: a sent notice is not changed'
            USING ERRCODE = 'check_violation';
    END IF;
    -- A user column may only go to NULL (ON DELETE SET NULL) once it is set.
    FOREACH col IN ARRAY user_columns LOOP
        IF old_row ->> col IS NOT NULL AND new_row ->> col IS NOT NULL
           AND old_row ->> col IS DISTINCT FROM new_row ->> col THEN
            RAISE EXCEPTION 'agreement_recall_notice is write-once: % is not changed', col
                USING ERRCODE = 'check_violation';
        END IF;
    END LOOP;
    -- A step is filled once: a set column keeps its value (the breach link may go to NULL when the
    -- breach is deleted with ON DELETE SET NULL).
    FOREACH col IN ARRAY step_columns LOOP
        CONTINUE WHEN col = ANY(user_columns);
        IF old_row ->> col IS NOT NULL AND old_row ->> col IS DISTINCT FROM new_row ->> col
           AND NOT (col = 'breach_id' AND new_row ->> col IS NULL) THEN
            RAISE EXCEPTION 'agreement_recall_notice is write-once: % is already set', col
                USING ERRCODE = 'check_violation';
        END IF;
    END LOOP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_agreement_recall_notice_write_once ON apiome.agreement_recall_notice;
CREATE TRIGGER trg_agreement_recall_notice_write_once
    BEFORE UPDATE ON apiome.agreement_recall_notice
    FOR EACH ROW
    EXECUTE FUNCTION apiome.agreement_recall_notice_write_once();
