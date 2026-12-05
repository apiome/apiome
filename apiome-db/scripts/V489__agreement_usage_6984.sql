-- Agreement data usage monitoring — CAG-2.4 (#6984): usage limits per shared class, the reported
-- access log, the alerts it raised and how long the log is kept.
--
-- CAG-2.1 (V486) says which schema classes an agreement shares and what the receiving party may do
-- with them. This script adds how much it may do, and what it actually did:
--
--   agreement_data_sharing  — one more column, `usage_limits`: the most reads, writes and exports of
--                             the class a day (`{reads_per_day, writes_per_day, exports_per_day}`,
--                             each optional). Saved with the definition, so every version carries it.
--   agreement_usage_event   — new: the access log. A gateway or the provider's service reports each
--                             access to shared data (`POST …/agreements/{id}/usage/events`): the class,
--                             the access type (`read`, `write`, `export`), the accessing party, how
--                             many records or calls it counts for and when it happened. An optional
--                             `external_id` makes a retried report count once.
--   agreement_usage_alert   — new: a write-once claim that one class's daily use of one access type
--                             reached a level (`warning` at 80 % of the limit, `exceeded` at 100 %),
--                             so the participants are emailed once per day, class, type and level. An
--                             `exceeded` alert names the breach it opened (`breach_id`).
--   agreement_usage_config  — new: one optional row per agreement. `archive_days` is how long the
--                             access log is kept after the agreement ends (default 365). No row means
--                             the default.
--
-- Rules kept by the database:
--
--   1. **Nothing crosses a tenant.** Every table carries `tenant_id` and names its agreement through
--      `(agreement_id, tenant_id)`; deleting an agreement deletes its log, alerts and settings.
--   2. **The log is not rewritten.** A trigger refuses every UPDATE of `agreement_usage_event` and
--      `agreement_usage_alert` (the database's own `reported_by` → NULL on a user delete is let
--      through). Rows leave only by the retention purge (DELETE).
--   3. **A retried report counts once**: `UNIQUE (agreement_id, external_id) WHERE external_id IS
--      NOT NULL`.
--   4. **One alert per day, class, access type and level**: the primary key.
--   5. **A class is named by id without a foreign key** (like the consent log): a deleted schema must
--      not delete or rewrite the record of what was accessed; `class_name` keeps its name.
--
-- The levels, which access types a class permits, the evaluation and the retention purge are
-- apiome-rest's `app.agreement_usage_model` / `app.agreement_usage_store`.
--
-- Online: one new column with a constant default, three new tables. No existing row changes.
--
-- Rollback notes (reverse carefully in shared environments; the access log is lost):
--   DROP TABLE IF EXISTS apiome.agreement_usage_alert, apiome.agreement_usage_event,
--                        apiome.agreement_usage_config;
--   DROP FUNCTION IF EXISTS apiome.agreement_usage_write_once();
--   ALTER TABLE apiome.agreement_data_sharing DROP COLUMN IF EXISTS usage_limits;
--   Breaches the usage check opened stay in agreement_breach (term_id `data-sharing/<class id>`).

SET search_path TO apiome, public;

-- ---------------------------------------------------------------------------------------------------
-- 1. agreement_data_sharing — usage limits per shared class
-- ---------------------------------------------------------------------------------------------------
ALTER TABLE agreement_data_sharing
    ADD COLUMN IF NOT EXISTS usage_limits JSONB NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE agreement_data_sharing DROP CONSTRAINT IF EXISTS agreement_data_sharing_usage_limits_check;
ALTER TABLE agreement_data_sharing
    ADD CONSTRAINT agreement_data_sharing_usage_limits_check CHECK (jsonb_typeof(usage_limits) = 'object');

COMMENT ON COLUMN agreement_data_sharing.usage_limits IS
    'The most reads, writes and exports of the class a day: {reads_per_day, writes_per_day, exports_per_day}, each optional (CAG-2.4, #6984)';

-- ---------------------------------------------------------------------------------------------------
-- 2. agreement_usage_event — the access log
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agreement_usage_event (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agreement_id UUID NOT NULL,

    -- The shared class accessed (rule 5: no foreign key), and its name when it was reported.
    class_schema_id UUID NOT NULL,
    class_name TEXT NOT NULL
        CONSTRAINT agreement_usage_event_class_name_check CHECK (length(class_name) BETWEEN 1 AND 200),
    access_type TEXT NOT NULL
        CONSTRAINT agreement_usage_event_access_type_check CHECK (access_type IN ('read', 'write', 'export')),
    -- Who accessed the data: free text, as the reporter names the party.
    party TEXT NOT NULL
        CONSTRAINT agreement_usage_event_party_check CHECK (length(party) BETWEEN 1 AND 200),
    -- How many records or calls the event counts for.
    quantity INTEGER NOT NULL DEFAULT 1
        CONSTRAINT agreement_usage_event_quantity_check CHECK (quantity BETWEEN 1 AND 1000000000),
    -- What was called, as the reporter says (an operation, a query name, an export job).
    detail TEXT
        CONSTRAINT agreement_usage_event_detail_check CHECK (detail IS NULL OR length(detail) BETWEEN 1 AND 300),
    -- The reporter's id for the event (rule 3).
    external_id TEXT
        CONSTRAINT agreement_usage_event_external_id_check
        CHECK (external_id IS NULL OR length(external_id) BETWEEN 1 AND 200),
    occurred_at TIMESTAMP WITH TIME ZONE NOT NULL,

    reported_by UUID REFERENCES users(id) ON DELETE SET NULL,
    reported_by_label TEXT,
    reported_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT agreement_usage_event_agreement_fk
        FOREIGN KEY (agreement_id, tenant_id)
        REFERENCES agreement (id, tenant_id) ON DELETE CASCADE
);

-- The access log page, newest first; also the referential check of the agreement key.
CREATE INDEX IF NOT EXISTS idx_agreement_usage_event_agreement
    ON agreement_usage_event (tenant_id, agreement_id, occurred_at DESC, id DESC);
-- The daily totals of one class and access type (the evaluation and the charts).
CREATE INDEX IF NOT EXISTS idx_agreement_usage_event_class_day
    ON agreement_usage_event (agreement_id, class_schema_id, access_type, occurred_at);
CREATE INDEX IF NOT EXISTS idx_agreement_usage_event_reported_by
    ON agreement_usage_event (reported_by) WHERE reported_by IS NOT NULL;
-- Rule 3.
CREATE UNIQUE INDEX IF NOT EXISTS uq_agreement_usage_event_external_id
    ON agreement_usage_event (agreement_id, external_id) WHERE external_id IS NOT NULL;

COMMENT ON TABLE agreement_usage_event IS
    'A reported access to an agreement''s shared data: class, access type, party, quantity, time (CAG-2.4, #6984)';
COMMENT ON COLUMN agreement_usage_event.class_schema_id IS
    'The shared class accessed; no foreign key, so the record outlives the schema';
COMMENT ON COLUMN agreement_usage_event.access_type IS 'read | write | export';
COMMENT ON COLUMN agreement_usage_event.party IS 'The accessing party, as the reporter names it';
COMMENT ON COLUMN agreement_usage_event.quantity IS 'How many records or calls the event counts for';
COMMENT ON COLUMN agreement_usage_event.external_id IS 'The reporter''s id; a retried report with the same id counts once';

-- ---------------------------------------------------------------------------------------------------
-- 3. agreement_usage_alert — the levels each day's use reached
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agreement_usage_alert (
    agreement_id UUID NOT NULL,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    class_schema_id UUID NOT NULL,
    access_type TEXT NOT NULL
        CONSTRAINT agreement_usage_alert_access_type_check CHECK (access_type IN ('read', 'write', 'export')),
    -- The UTC day the use counts towards.
    day DATE NOT NULL,
    level TEXT NOT NULL
        CONSTRAINT agreement_usage_alert_level_check CHECK (level IN ('warning', 'exceeded')),
    -- What was used and allowed when the level was reached.
    used BIGINT NOT NULL CONSTRAINT agreement_usage_alert_used_check CHECK (used >= 0),
    usage_limit BIGINT NOT NULL CONSTRAINT agreement_usage_alert_limit_check CHECK (usage_limit >= 0),
    -- The breach an `exceeded` alert opened (NULL when one for the class was already open).
    breach_id UUID REFERENCES agreement_breach(id) ON DELETE SET NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    -- Rule 4.
    CONSTRAINT agreement_usage_alert_pkey PRIMARY KEY (agreement_id, class_schema_id, access_type, day, level),
    CONSTRAINT agreement_usage_alert_breach_level_check CHECK (breach_id IS NULL OR level = 'exceeded'),
    CONSTRAINT agreement_usage_alert_agreement_fk
        FOREIGN KEY (agreement_id, tenant_id)
        REFERENCES agreement (id, tenant_id) ON DELETE CASCADE
);

-- The referential checks of the tenant and tenant + agreement keys; the agreement's alerts by day.
CREATE INDEX IF NOT EXISTS idx_agreement_usage_alert_tenant
    ON agreement_usage_alert (tenant_id, agreement_id, day DESC);
CREATE INDEX IF NOT EXISTS idx_agreement_usage_alert_breach
    ON agreement_usage_alert (breach_id) WHERE breach_id IS NOT NULL;

COMMENT ON TABLE agreement_usage_alert IS
    'Write-once claim that a shared class''s daily use of an access type reached warning (80 %) or exceeded (100 %) (CAG-2.4, #6984)';
COMMENT ON COLUMN agreement_usage_alert.day IS 'The UTC day the use counts towards';
COMMENT ON COLUMN agreement_usage_alert.level IS 'warning | exceeded';
COMMENT ON COLUMN agreement_usage_alert.breach_id IS 'The breach an exceeded alert opened';

-- ---------------------------------------------------------------------------------------------------
-- 4. agreement_usage_config — how long the access log is kept
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agreement_usage_config (
    agreement_id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    -- Days the access log is kept after the agreement ends (expires or is terminated).
    archive_days INTEGER NOT NULL DEFAULT 365
        CONSTRAINT agreement_usage_config_archive_days_check CHECK (archive_days BETWEEN 0 AND 3650),
    updated_by UUID REFERENCES users(id) ON DELETE SET NULL,
    updated_by_label TEXT,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT agreement_usage_config_agreement_fk
        FOREIGN KEY (agreement_id, tenant_id)
        REFERENCES agreement (id, tenant_id) ON DELETE CASCADE
);

-- The referential checks of the tenant and tenant + agreement keys.
CREATE INDEX IF NOT EXISTS idx_agreement_usage_config_tenant
    ON agreement_usage_config (tenant_id, agreement_id);
CREATE INDEX IF NOT EXISTS idx_agreement_usage_config_updated_by
    ON agreement_usage_config (updated_by) WHERE updated_by IS NOT NULL;

COMMENT ON TABLE agreement_usage_config IS
    'How long an agreement''s access log is kept after it ends (CAG-2.4, #6984)';
COMMENT ON COLUMN agreement_usage_config.archive_days IS 'Days the access log is kept after the agreement ends';

-- ---------------------------------------------------------------------------------------------------
-- 5. Rule 2 — the log and the alerts are not rewritten
-- ---------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION apiome.agreement_usage_write_once()
RETURNS trigger AS $$
BEGIN
    -- The database's own change: a user column → NULL when the user is deleted (ON DELETE SET NULL).
    IF TG_TABLE_NAME = 'agreement_usage_event'
       AND (to_jsonb(NEW) - 'reported_by') = (to_jsonb(OLD) - 'reported_by')
       AND NEW.reported_by IS NULL THEN
        RETURN NEW;
    END IF;
    IF TG_TABLE_NAME = 'agreement_usage_alert'
       AND (to_jsonb(NEW) - 'breach_id') = (to_jsonb(OLD) - 'breach_id')
       AND NEW.breach_id IS NULL THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION '% rows are write-once', TG_TABLE_NAME
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION apiome.agreement_usage_write_once() IS
    'Refuses every UPDATE of agreement_usage_event / agreement_usage_alert except a referenced row being deleted (CAG-2.4, #6984)';

DROP TRIGGER IF EXISTS trg_agreement_usage_event_write_once ON apiome.agreement_usage_event;
CREATE TRIGGER trg_agreement_usage_event_write_once
    BEFORE UPDATE ON apiome.agreement_usage_event
    FOR EACH ROW
    EXECUTE FUNCTION apiome.agreement_usage_write_once();

DROP TRIGGER IF EXISTS trg_agreement_usage_alert_write_once ON apiome.agreement_usage_alert;
CREATE TRIGGER trg_agreement_usage_alert_write_once
    BEFORE UPDATE ON apiome.agreement_usage_alert
    FOR EACH ROW
    EXECUTE FUNCTION apiome.agreement_usage_write_once();
