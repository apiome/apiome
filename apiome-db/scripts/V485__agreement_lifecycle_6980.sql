-- Agreement dashboard and lifecycle — CAG-1.6 (#6980): reported breaches, renewal notices and the
-- lifecycle engine's status moves.
--
-- Once an agreement is active, three things happen to it without anybody editing it: it runs out
-- (its end date passes), one of its clauses is breached, and its end date comes near enough that the
-- people behind it should think about renewing. apiome-rest's lifecycle engine
-- (`app.agreement_lifecycle`) checks all three every hour. This script adds what it reads and writes:
--
--   agreement_breach          — a reported breach of one clause of an agreement in effect: which
--                               clause (`term_id`), what was observed, when, and who reported it.
--                               A breach is *open* until somebody resolves it. Nothing in apiome
--                               measures an SLA yet, so a breach is reported by a person or a
--                               monitoring tool over REST; later work (CAG-2.4, CAG-5.3) writes to
--                               the same table.
--   agreement_renewal_notice  — a write-once record that the 90, 60 or 30 day renewal notice for one
--                               end date was sent. The row is the claim: the engine inserts it and
--                               emails only when the insert won, so two replicas never send twice.
--   agreement_event           — three more actions: `expire` (active or violated → expired),
--                               `violate` (active → violated) and `restore` (violated → active).
--
-- Rules kept by the database:
--
--   1. **Nothing crosses a tenant.** Both tables carry `tenant_id` and name their agreement through
--      `(agreement_id, tenant_id)`.
--   2. **A breach is resolved once.** The resolution columns are set together (all or none), and a
--      trigger refuses to change a resolved breach, or what an open one reports — the only UPDATE of
--      an open breach is its resolution. The database's own user column → NULL when a user is
--      deleted is let through.
--   3. **A renewal notice is sent once per end date and threshold**
--      (`PRIMARY KEY (agreement_id, effective_end, days_before)`), so moving an agreement's end date
--      arms its notices again. Notices are never updated.
--
-- Which statuses take a breach, that an open breach makes an active agreement `violated` and that
-- resolving the last one makes it `active` again, is apiome-rest's `app.agreement_lifecycle_store`.
--
-- Online: two new tables, one new partial index on `agreement`, one widened CHECK. No existing row
-- changes.
--
-- Rollback notes (reverse carefully in shared environments; breaches and notice records are lost):
--   DROP TABLE IF EXISTS apiome.agreement_renewal_notice, apiome.agreement_breach;
--   DROP FUNCTION IF EXISTS apiome.agreement_breach_resolve_once();
--   DROP FUNCTION IF EXISTS apiome.agreement_renewal_notice_write_once();
--   DROP INDEX IF EXISTS apiome.idx_agreement_in_effect_end;
--   DELETE is not possible on agreement_event (write-once): leave `expire` / `violate` / `restore`
--   rows and keep the widened CHECK, or drop the trigger first. Agreements the engine moved to
--   `expired` or `violated` keep that status.

SET search_path TO apiome, public;

-- ---------------------------------------------------------------------------------------------------
-- 1. agreement_event — the engine's moves
-- ---------------------------------------------------------------------------------------------------
ALTER TABLE agreement_event DROP CONSTRAINT IF EXISTS agreement_event_action_check;
ALTER TABLE agreement_event
    ADD CONSTRAINT agreement_event_action_check
    CHECK (action IN ('create', 'update', 'submit', 'activate', 'terminate', 'propose', 'approve', 'sign',
                      'expire', 'violate', 'restore'));

COMMENT ON COLUMN agreement_event.action IS
    'create | update | submit | activate | terminate | propose | approve (CAG-1.4, #6978) | sign (CAG-1.5, #6979) | expire | violate | restore (CAG-1.6, #6980)';

-- ---------------------------------------------------------------------------------------------------
-- 2. agreement — the engine's scan of agreements in effect by end date
-- ---------------------------------------------------------------------------------------------------
-- "Which agreements in effect end before / within N days of today" — the expiry and renewal checks,
-- the Expiring soon view and the dashboard counts.
CREATE INDEX IF NOT EXISTS idx_agreement_in_effect_end
    ON agreement (effective_end, tenant_id)
    WHERE status IN ('active', 'violated') AND effective_end IS NOT NULL;

-- ---------------------------------------------------------------------------------------------------
-- 3. agreement_breach — a reported breach of one clause
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agreement_breach (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agreement_id UUID NOT NULL,

    -- The breached clause: a term's `id` in the agreement (`term-<n>`).
    term_id TEXT NOT NULL
        CONSTRAINT agreement_breach_term_id_check CHECK (length(term_id) BETWEEN 1 AND 100),
    -- What was measured, in the unit of the term's target (percent, milliseconds, requests, days).
    observed DOUBLE PRECISION,
    note TEXT
        CONSTRAINT agreement_breach_note_check CHECK (note IS NULL OR length(note) BETWEEN 1 AND 1000),
    -- When the breach happened (the reporter may say; defaults to when it was reported).
    occurred_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    reported_by UUID REFERENCES users(id) ON DELETE SET NULL,
    reported_by_label TEXT,
    reported_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    -- Rule 2: NULL while the breach is open.
    resolved_at TIMESTAMP WITH TIME ZONE,
    resolved_by UUID REFERENCES users(id) ON DELETE SET NULL,
    resolved_by_label TEXT,
    resolution TEXT
        CONSTRAINT agreement_breach_resolution_check
        CHECK (resolution IS NULL OR length(resolution) BETWEEN 1 AND 1000),
    CONSTRAINT agreement_breach_resolved_together_check
        CHECK (resolved_at IS NOT NULL
               OR (resolved_by IS NULL AND resolved_by_label IS NULL AND resolution IS NULL)),

    CONSTRAINT agreement_breach_agreement_fk
        FOREIGN KEY (agreement_id, tenant_id)
        REFERENCES agreement (id, tenant_id) ON DELETE CASCADE
);

-- An agreement's breaches, newest first; also the referential check of the agreement key.
CREATE INDEX IF NOT EXISTS idx_agreement_breach_agreement
    ON agreement_breach (tenant_id, agreement_id, reported_at DESC, id DESC);
-- "Does this agreement have an open breach" — the compliance check, the Violations view, the counts.
CREATE INDEX IF NOT EXISTS idx_agreement_breach_open
    ON agreement_breach (agreement_id, term_id) WHERE resolved_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_agreement_breach_reported_by
    ON agreement_breach (reported_by) WHERE reported_by IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_agreement_breach_resolved_by
    ON agreement_breach (resolved_by) WHERE resolved_by IS NOT NULL;

COMMENT ON TABLE agreement_breach IS
    'A reported breach of one clause of an agreement in effect; open until resolved (CAG-1.6, #6980)';
COMMENT ON COLUMN agreement_breach.term_id IS 'The id of the breached term in the agreement';
COMMENT ON COLUMN agreement_breach.observed IS 'The measured value, in the unit of the term''s target';
COMMENT ON COLUMN agreement_breach.occurred_at IS 'When the breach happened';
COMMENT ON COLUMN agreement_breach.resolved_at IS 'When the breach was resolved; NULL while it is open';
COMMENT ON COLUMN agreement_breach.resolution IS 'What resolved the breach, in words';

-- Rule 2.
CREATE OR REPLACE FUNCTION apiome.agreement_breach_resolve_once()
RETURNS trigger AS $$
DECLARE
    report_columns TEXT[] := ARRAY['resolved_at', 'resolved_by', 'resolved_by_label', 'resolution'];
BEGIN
    -- The database's own change: a user column → NULL when the user is deleted.
    IF (to_jsonb(NEW) - 'reported_by' - 'resolved_by') = (to_jsonb(OLD) - 'reported_by' - 'resolved_by')
       AND (NEW.reported_by IS NULL OR NEW.reported_by = OLD.reported_by)
       AND (NEW.resolved_by IS NULL OR NEW.resolved_by = OLD.resolved_by) THEN
        RETURN NEW;
    END IF;
    -- The one change a caller makes: resolving an open breach, leaving what it reports alone.
    IF OLD.resolved_at IS NULL AND NEW.resolved_at IS NOT NULL
       AND (to_jsonb(NEW) - report_columns) = (to_jsonb(OLD) - report_columns) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'agreement_breach rows change only by being resolved, once (breach %)', OLD.id
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION apiome.agreement_breach_resolve_once() IS
    'Refuses every UPDATE of agreement_breach except resolving an open breach and a user column being nulled by a user delete (CAG-1.6, #6980)';

DROP TRIGGER IF EXISTS trg_agreement_breach_resolve_once ON apiome.agreement_breach;
CREATE TRIGGER trg_agreement_breach_resolve_once
    BEFORE UPDATE ON apiome.agreement_breach
    FOR EACH ROW
    EXECUTE FUNCTION apiome.agreement_breach_resolve_once();

-- ---------------------------------------------------------------------------------------------------
-- 4. agreement_renewal_notice — which renewal notices were sent
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agreement_renewal_notice (
    agreement_id UUID NOT NULL,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    -- The end date the notice was about (rule 3).
    effective_end DATE NOT NULL,
    -- The threshold the notice was sent for.
    days_before INTEGER NOT NULL
        CONSTRAINT agreement_renewal_notice_days_check CHECK (days_before IN (90, 60, 30)),
    sent_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    -- Rule 3.
    CONSTRAINT agreement_renewal_notice_pkey PRIMARY KEY (agreement_id, effective_end, days_before),
    CONSTRAINT agreement_renewal_notice_agreement_fk
        FOREIGN KEY (agreement_id, tenant_id)
        REFERENCES agreement (id, tenant_id) ON DELETE CASCADE
);

-- The referential checks of the tenant and tenant + agreement keys.
CREATE INDEX IF NOT EXISTS idx_agreement_renewal_notice_tenant
    ON agreement_renewal_notice (tenant_id, agreement_id);

COMMENT ON TABLE agreement_renewal_notice IS
    'Write-once record that a 90 / 60 / 30 day renewal notice for an agreement''s end date was sent (CAG-1.6, #6980)';
COMMENT ON COLUMN agreement_renewal_notice.effective_end IS 'The end date the notice was about';
COMMENT ON COLUMN agreement_renewal_notice.days_before IS '90, 60 or 30: the threshold the notice was sent for';

-- Rule 3.
CREATE OR REPLACE FUNCTION apiome.agreement_renewal_notice_write_once()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'agreement_renewal_notice rows are write-once (agreement %)', OLD.agreement_id
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION apiome.agreement_renewal_notice_write_once() IS
    'Refuses every UPDATE of agreement_renewal_notice (CAG-1.6, #6980)';

DROP TRIGGER IF EXISTS trg_agreement_renewal_notice_write_once ON apiome.agreement_renewal_notice;
CREATE TRIGGER trg_agreement_renewal_notice_write_once
    BEFORE UPDATE ON apiome.agreement_renewal_notice
    FOR EACH ROW
    EXECUTE FUNCTION apiome.agreement_renewal_notice_write_once();
