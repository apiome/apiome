-- Agreement expiration and renewal — CAG-2.3 (#6983): renewal settings, the renewal history and the
-- configurable notice lead times.
--
-- CAG-1.6 (V485) expires an agreement the day after its `effective_end` and emails fixed 90 / 60 / 30
-- day renewal notices. This script lets each agreement say how it renews, and keeps what happened:
--
--   agreement_renewal_config  — new: one optional row per agreement. `mode` is `manual` (somebody
--                               renews it explicitly) or `auto` (the lifecycle engine renews it with
--                               identical terms for the next period). `notice_days` are the lead
--                               times of the renewal notices (default 90, 60, 30 and 7 days before
--                               the end), `decision_days` how many days before the end the renewal
--                               decision is due — for `auto`, the day the renewal is scheduled and
--                               its 14-day opt-out window opens. No row means the defaults.
--   agreement_renewal         — new: the renewal history. An `auto` renewal stays on the same
--                               agreement (`new_agreement_id` NULL; the next version moves the dates
--                               on by one period): `scheduled` → `renewed`, or `opted_out` when a
--                               party opts out within the window. A `manual` renewal is a successor
--                               draft (`new_agreement_id`) copied from the agreement: `pending` until
--                               the successor is activated (`renewed`). Either kind is `cancelled`
--                               when the agreement stops being in effect before it completes.
--   agreement_renewal_notice  — the `days_before` CHECK widens from (90, 60, 30) to 1–365, since the
--                               lead times are now configurable.
--   agreement_event           — two more actions: `renew` (the engine applied an auto-renewal: a new
--                               version with the next period's dates) and `opt_out` (a party opted
--                               out of a scheduled or coming auto-renewal).
--
-- Rules kept by the database:
--
--   1. **Nothing crosses a tenant.** Both tables carry `tenant_id` and name their agreements through
--      `(agreement_id, tenant_id)` (and `(new_agreement_id, tenant_id)`); deleting an agreement
--      deletes its settings and its renewals, and deleting a successor draft deletes the pending
--      renewal it stood for.
--   2. **One renewal in progress per agreement**: `UNIQUE (agreement_id) WHERE status IN
--      ('scheduled', 'pending')`.
--   3. **One auto-renewal decision per end date**: `UNIQUE (agreement_id, previous_end) WHERE
--      renewal_type = 'auto'`, so the engine schedules once and an opt-out holds for that end date.
--   4. **A successor renews one agreement**: `UNIQUE (new_agreement_id)`.
--   5. **The kinds keep their shape**: an auto-renewal has no successor and has an opt-out deadline;
--      a manual one has no opt-out deadline; `scheduled` is auto-only and `pending` manual-only.
--
-- Which statuses renew, the length of the next period, the 14-day window and the notices are
-- apiome-rest's `app.agreement_renewal_model` / `app.agreement_renewal_store`.
--
-- Online: two new tables, two widened CHECKs. No existing row changes.
--
-- Rollback notes (reverse carefully in shared environments; renewal settings and history are lost):
--   DROP TABLE IF EXISTS apiome.agreement_renewal, apiome.agreement_renewal_config;
--   Narrowing agreement_renewal_notice.days_before back to (90, 60, 30) needs the 7-day (and any
--   custom) notice rows deleted first. DELETE is not possible on agreement_event (write-once): leave
--   `renew` / `opt_out` rows and keep the widened CHECK, or drop the trigger first.

SET search_path TO apiome, public;

-- ---------------------------------------------------------------------------------------------------
-- 1. agreement_event — renewals and opt-outs
-- ---------------------------------------------------------------------------------------------------
ALTER TABLE agreement_event DROP CONSTRAINT IF EXISTS agreement_event_action_check;
ALTER TABLE agreement_event
    ADD CONSTRAINT agreement_event_action_check
    CHECK (action IN ('create', 'update', 'submit', 'activate', 'terminate', 'propose', 'approve', 'sign',
                      'expire', 'violate', 'restore', 'renew', 'opt_out'));

COMMENT ON COLUMN agreement_event.action IS
    'create | update | submit | activate | terminate | propose | approve (CAG-1.4, #6978) | sign (CAG-1.5, #6979) | expire | violate | restore (CAG-1.6, #6980) | renew | opt_out (CAG-2.3, #6983)';

-- ---------------------------------------------------------------------------------------------------
-- 2. agreement_renewal_notice — configurable lead times
-- ---------------------------------------------------------------------------------------------------
ALTER TABLE agreement_renewal_notice DROP CONSTRAINT IF EXISTS agreement_renewal_notice_days_check;
ALTER TABLE agreement_renewal_notice
    ADD CONSTRAINT agreement_renewal_notice_days_check CHECK (days_before BETWEEN 1 AND 365);

COMMENT ON COLUMN agreement_renewal_notice.days_before IS
    'The lead time the notice was sent for: one of the agreement''s notice_days (default 90, 60, 30, 7)';

-- ---------------------------------------------------------------------------------------------------
-- 3. agreement_renewal_config — how an agreement renews
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agreement_renewal_config (
    agreement_id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    mode TEXT NOT NULL DEFAULT 'manual'
        CONSTRAINT agreement_renewal_config_mode_check CHECK (mode IN ('manual', 'auto')),
    -- Days before the end date the renewal notices go out: 1 to 6 lead times of 1–365 days.
    notice_days INTEGER[] NOT NULL DEFAULT '{90,60,30,7}'
        CONSTRAINT agreement_renewal_config_notice_days_check
        CHECK (cardinality(notice_days) BETWEEN 1 AND 6
               AND 1 <= ALL (notice_days) AND 365 >= ALL (notice_days)
               AND array_position(notice_days, NULL) IS NULL),
    -- Days before the end date the renewal decision is due (an auto-renewal is scheduled that day).
    decision_days INTEGER NOT NULL DEFAULT 30
        CONSTRAINT agreement_renewal_config_decision_days_check CHECK (decision_days BETWEEN 1 AND 365),
    updated_by UUID REFERENCES users(id) ON DELETE SET NULL,
    updated_by_label TEXT,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT agreement_renewal_config_agreement_fk
        FOREIGN KEY (agreement_id, tenant_id)
        REFERENCES agreement (id, tenant_id) ON DELETE CASCADE
);

-- The referential checks of the tenant and tenant + agreement keys.
CREATE INDEX IF NOT EXISTS idx_agreement_renewal_config_tenant
    ON agreement_renewal_config (tenant_id, agreement_id);
CREATE INDEX IF NOT EXISTS idx_agreement_renewal_config_updated_by
    ON agreement_renewal_config (updated_by) WHERE updated_by IS NOT NULL;
-- The engine's scan: agreements that renew on their own.
CREATE INDEX IF NOT EXISTS idx_agreement_renewal_config_auto
    ON agreement_renewal_config (agreement_id) WHERE mode = 'auto';

COMMENT ON TABLE agreement_renewal_config IS
    'How an agreement renews: manual or auto, the notice lead times and the decision deadline (CAG-2.3, #6983)';
COMMENT ON COLUMN agreement_renewal_config.mode IS 'manual | auto';
COMMENT ON COLUMN agreement_renewal_config.notice_days IS 'Days before the end date the renewal notices are sent';
COMMENT ON COLUMN agreement_renewal_config.decision_days IS
    'Days before the end date the renewal decision is due; an auto-renewal is scheduled that day';

-- ---------------------------------------------------------------------------------------------------
-- 4. agreement_renewal — the renewal history
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agreement_renewal (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    -- The agreement renewed.
    agreement_id UUID NOT NULL,
    -- A manual renewal's successor draft; NULL for an auto-renewal (it stays on the same agreement).
    new_agreement_id UUID,
    renewal_type TEXT NOT NULL
        CONSTRAINT agreement_renewal_type_check CHECK (renewal_type IN ('auto', 'manual')),
    status TEXT NOT NULL
        CONSTRAINT agreement_renewal_status_check
        CHECK (status IN ('scheduled', 'pending', 'renewed', 'opted_out', 'cancelled')),

    -- The agreement's end date and version when the renewal began (rule 3 keys on the end date).
    previous_end DATE,
    old_version INTEGER NOT NULL
        CONSTRAINT agreement_renewal_old_version_check CHECK (old_version >= 1),
    -- The next period, and the version that carries it once renewed (auto: the same agreement's next
    -- version; manual: the successor's activated version).
    new_effective_start DATE,
    new_effective_end DATE,
    new_version INTEGER
        CONSTRAINT agreement_renewal_new_version_check CHECK (new_version IS NULL OR new_version >= 1),
    -- An auto-renewal's last day to opt out (inclusive); it is applied the day after.
    opt_out_until DATE,

    -- Who started it (a person, or the lifecycle engine for an auto-renewal).
    requested_by UUID REFERENCES users(id) ON DELETE SET NULL,
    requested_by_label TEXT,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    -- How it ended: renewed, opted out (by whom, for which party, why) or cancelled.
    renewed_at TIMESTAMP WITH TIME ZONE,
    ended_at TIMESTAMP WITH TIME ZONE,
    decided_by UUID REFERENCES users(id) ON DELETE SET NULL,
    decided_by_label TEXT,
    opted_out_party TEXT
        CONSTRAINT agreement_renewal_opted_out_party_check
        CHECK (opted_out_party IS NULL OR length(opted_out_party) BETWEEN 1 AND 200),
    reason TEXT
        CONSTRAINT agreement_renewal_reason_check CHECK (reason IS NULL OR length(reason) BETWEEN 1 AND 1000),

    -- Rule 5.
    CONSTRAINT agreement_renewal_kind_check
        CHECK ((renewal_type = 'auto' AND new_agreement_id IS NULL AND previous_end IS NOT NULL
                AND opt_out_until IS NOT NULL AND status <> 'pending')
            OR (renewal_type = 'manual' AND opt_out_until IS NULL AND status NOT IN ('scheduled', 'opted_out'))),
    CONSTRAINT agreement_renewal_period_check
        CHECK (new_effective_start IS NULL OR new_effective_end IS NULL OR new_effective_end >= new_effective_start),
    CONSTRAINT agreement_renewal_renewed_check CHECK ((status = 'renewed') = (renewed_at IS NOT NULL)),
    CONSTRAINT agreement_renewal_agreement_fk
        FOREIGN KEY (agreement_id, tenant_id)
        REFERENCES agreement (id, tenant_id) ON DELETE CASCADE,
    CONSTRAINT agreement_renewal_new_agreement_fk
        FOREIGN KEY (new_agreement_id, tenant_id)
        REFERENCES agreement (id, tenant_id) ON DELETE CASCADE
);

-- Rule 2.
CREATE UNIQUE INDEX IF NOT EXISTS uq_agreement_renewal_open
    ON agreement_renewal (agreement_id) WHERE status IN ('scheduled', 'pending');
-- Rule 3.
CREATE UNIQUE INDEX IF NOT EXISTS uq_agreement_renewal_auto_end
    ON agreement_renewal (agreement_id, previous_end) WHERE renewal_type = 'auto';
-- Rule 4; also the referential check of the successor key.
CREATE UNIQUE INDEX IF NOT EXISTS uq_agreement_renewal_successor
    ON agreement_renewal (new_agreement_id, tenant_id) WHERE new_agreement_id IS NOT NULL;
-- An agreement's history, newest first; also the referential check of the tenant + agreement key.
CREATE INDEX IF NOT EXISTS idx_agreement_renewal_agreement
    ON agreement_renewal (tenant_id, agreement_id, created_at DESC, id DESC);
-- The engine's scan: scheduled auto-renewals by the end of their window.
CREATE INDEX IF NOT EXISTS idx_agreement_renewal_scheduled
    ON agreement_renewal (opt_out_until) WHERE status = 'scheduled';
CREATE INDEX IF NOT EXISTS idx_agreement_renewal_requested_by
    ON agreement_renewal (requested_by) WHERE requested_by IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_agreement_renewal_decided_by
    ON agreement_renewal (decided_by) WHERE decided_by IS NOT NULL;

COMMENT ON TABLE agreement_renewal IS
    'Renewal history of agreements: auto-renewals of the same agreement and manual successor drafts (CAG-2.3, #6983)';
COMMENT ON COLUMN agreement_renewal.new_agreement_id IS 'A manual renewal''s successor agreement; NULL for auto';
COMMENT ON COLUMN agreement_renewal.renewal_type IS 'auto | manual';
COMMENT ON COLUMN agreement_renewal.status IS 'scheduled (auto) | pending (manual) | renewed | opted_out | cancelled';
COMMENT ON COLUMN agreement_renewal.previous_end IS 'The agreement''s end date when the renewal began';
COMMENT ON COLUMN agreement_renewal.old_version IS 'The agreement''s version when the renewal began';
COMMENT ON COLUMN agreement_renewal.new_version IS 'The version that carries the next period once renewed';
COMMENT ON COLUMN agreement_renewal.opt_out_until IS 'An auto-renewal''s last day to opt out; applied the day after';
COMMENT ON COLUMN agreement_renewal.opted_out_party IS 'The party an opt-out was recorded for';
