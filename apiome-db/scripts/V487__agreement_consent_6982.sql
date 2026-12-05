-- Agreement consent — CAG-2.2 (#6982): an append-only log of consent grants for an agreement's
-- data sharing.
--
-- A data-sharing agreement (CAG-2.1, V486) names the schema classes one organization shares with
-- another. Before the data flows, somebody has to agree to it: a data subject, or an organization on
-- their behalf. This script adds the record of that consent, kept as a log nobody rewrites:
--
--   agreement_consent         — new: one row per consent *entry*. A grant is recorded once (status
--                               `active`; its `grant_id` is its own `id`). It ends with at most one
--                               more entry for the same `grant_id`: `revoked` when somebody revokes
--                               it, `expired` when the lifecycle engine finds its `expires_at` has
--                               passed. Every entry repeats what the grant covered — the shared class
--                               (`class_schema_id` and its address), the granting party, the
--                               collection method, the grant and expiry times and the evidence URLs —
--                               so each row reads on its own in an exported audit trail.
--   agreement_consent_notice  — new: a write-once record that the 30-day expiry notice of a grant was
--                               sent. The row is the claim, as for `agreement_renewal_notice` (V485):
--                               the engine inserts it and emails only when the insert won.
--
-- Rules kept by the database:
--
--   1. **Nothing crosses a tenant.** Both tables carry `tenant_id` and name their agreement through
--      `(agreement_id, tenant_id)`; deleting the agreement deletes its log.
--   2. **The log is append-only.** `agreement_consent` rows are never updated (the V480 write-once
--      trigger, `apiome.agreement_history_write_once`, which lets only the database null `actor_id`
--      when a user is deleted). A revocation or an expiry is a new row.
--   3. **A grant ends once.** `UNIQUE (grant_id) WHERE status <> 'active'`: one `revoked` or `expired`
--      entry per grant, so a replica racing a person cannot end it twice. The grant entry is the only
--      `active` one (`status = 'active'` exactly when `grant_id = id`).
--   4. **No dangling schema key.** `class_schema_id` is a plain UUID, not a foreign key: a deleted
--      project version must not rewrite an append-only row. The address columns keep what it was.
--
-- Which agreement statuses take consent (`in_review`, `active`, `violated`), that the class is one the
-- agreement shares, and the aggregate status are apiome-rest's `app.agreement_consent_store`.
--
-- Online: two new tables. No existing row changes.
--
-- Rollback notes (reverse carefully in shared environments; the consent log is lost):
--   DROP TABLE IF EXISTS apiome.agreement_consent_notice, apiome.agreement_consent;
--   DROP FUNCTION IF EXISTS apiome.agreement_consent_notice_write_once();

SET search_path TO apiome, public;

-- ---------------------------------------------------------------------------------------------------
-- 1. agreement_consent — the consent log
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agreement_consent (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agreement_id UUID NOT NULL,
    -- The grant this entry belongs to: its own id on the grant entry (rule 3).
    grant_id UUID NOT NULL,
    status TEXT NOT NULL
        CONSTRAINT agreement_consent_status_check CHECK (status IN ('active', 'revoked', 'expired')),

    -- Rule 4: the shared class the consent covers, and its address when the grant was recorded.
    class_schema_id UUID NOT NULL,
    project_slug TEXT NOT NULL
        CONSTRAINT agreement_consent_project_slug_check CHECK (length(project_slug) BETWEEN 1 AND 255),
    version_label TEXT NOT NULL
        CONSTRAINT agreement_consent_version_label_check CHECK (length(version_label) BETWEEN 1 AND 255),
    class_name TEXT NOT NULL
        CONSTRAINT agreement_consent_class_name_check CHECK (length(class_name) BETWEEN 1 AND 255),

    -- Who granted it: a data subject or an organization, by name, with an optional outside reference.
    granting_party TEXT NOT NULL
        CONSTRAINT agreement_consent_granting_party_check CHECK (length(granting_party) BETWEEN 1 AND 255),
    granting_party_kind TEXT NOT NULL
        CONSTRAINT agreement_consent_granting_party_kind_check
        CHECK (granting_party_kind IN ('organization', 'data_subject')),
    granting_party_reference TEXT
        CONSTRAINT agreement_consent_granting_party_reference_check
        CHECK (granting_party_reference IS NULL OR length(granting_party_reference) BETWEEN 1 AND 255),

    collection_method TEXT NOT NULL
        CONSTRAINT agreement_consent_collection_method_check
        CHECK (collection_method IN ('explicit_opt_in', 'implied', 'contractual_obligation')),
    granted_at TIMESTAMP WITH TIME ZONE NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE,
    -- Links to the signed form, the confirming email…: a JSON array of up to 10 URL strings.
    evidence_urls JSONB NOT NULL DEFAULT '[]'::jsonb
        CONSTRAINT agreement_consent_evidence_check
        CHECK (jsonb_typeof(evidence_urls) = 'array' AND jsonb_array_length(evidence_urls) <= 10),
    -- A note on the grant, the reason for a revocation, or the engine's word on an expiry.
    note TEXT
        CONSTRAINT agreement_consent_note_check CHECK (note IS NULL OR length(note) BETWEEN 1 AND 1000),

    -- Who recorded the entry (rule 2: the database nulls actor_id when the user is deleted).
    actor_id UUID REFERENCES users(id) ON DELETE SET NULL,
    actor_label TEXT,
    recorded_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT agreement_consent_expiry_check CHECK (expires_at IS NULL OR expires_at > granted_at),
    -- Rule 3: the grant entry is the only active one.
    CONSTRAINT agreement_consent_grant_entry_check CHECK ((status = 'active') = (grant_id = id)),
    CONSTRAINT agreement_consent_grant_fk
        FOREIGN KEY (grant_id) REFERENCES agreement_consent (id) ON DELETE CASCADE,
    CONSTRAINT agreement_consent_agreement_fk
        FOREIGN KEY (agreement_id, tenant_id)
        REFERENCES agreement (id, tenant_id) ON DELETE CASCADE
);

-- Rule 3: one ending per grant; also the "is this grant still active" lookup.
CREATE UNIQUE INDEX IF NOT EXISTS uq_agreement_consent_ended
    ON agreement_consent (grant_id) WHERE status <> 'active';
-- An agreement's log, newest first; also the referential check of the tenant + agreement key.
CREATE INDEX IF NOT EXISTS idx_agreement_consent_agreement
    ON agreement_consent (tenant_id, agreement_id, recorded_at DESC, id DESC);
-- The referential check of the grant key.
CREATE INDEX IF NOT EXISTS idx_agreement_consent_grant
    ON agreement_consent (grant_id);
-- The engine's scan: grants with an expiry, by when they expire.
CREATE INDEX IF NOT EXISTS idx_agreement_consent_expiry
    ON agreement_consent (expires_at) WHERE status = 'active' AND expires_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_agreement_consent_actor
    ON agreement_consent (actor_id) WHERE actor_id IS NOT NULL;

COMMENT ON TABLE agreement_consent IS
    'Append-only log of consent for an agreement''s data sharing: grants, revocations and expiries (CAG-2.2, #6982)';
COMMENT ON COLUMN agreement_consent.grant_id IS 'The grant this entry belongs to; equal to id on the grant entry';
COMMENT ON COLUMN agreement_consent.status IS 'active (the grant) | revoked | expired (the entry that ends it)';
COMMENT ON COLUMN agreement_consent.class_schema_id IS
    'The shared class schema the consent covers (agreement_data_sharing.class_schema_id); not a foreign key';
COMMENT ON COLUMN agreement_consent.granting_party IS 'The data subject or organization that granted consent';
COMMENT ON COLUMN agreement_consent.granting_party_kind IS 'organization | data_subject';
COMMENT ON COLUMN agreement_consent.granting_party_reference IS 'An outside reference for the party, e.g. a CRM id';
COMMENT ON COLUMN agreement_consent.collection_method IS 'explicit_opt_in | implied | contractual_obligation';
COMMENT ON COLUMN agreement_consent.evidence_urls IS 'Links to the consent evidence (JSON array of URLs)';
COMMENT ON COLUMN agreement_consent.note IS 'A note on the grant, the revocation reason, or the expiry';

-- Rule 2: the V480 write-once trigger (actor_id is the user column it lets the database null).
DROP TRIGGER IF EXISTS trg_agreement_consent_write_once ON apiome.agreement_consent;
CREATE TRIGGER trg_agreement_consent_write_once
    BEFORE UPDATE ON apiome.agreement_consent
    FOR EACH ROW
    EXECUTE FUNCTION apiome.agreement_history_write_once();

-- ---------------------------------------------------------------------------------------------------
-- 2. agreement_consent_notice — which 30-day expiry notices were sent
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agreement_consent_notice (
    grant_id UUID PRIMARY KEY REFERENCES agreement_consent (id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agreement_id UUID NOT NULL,
    sent_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT agreement_consent_notice_agreement_fk
        FOREIGN KEY (agreement_id, tenant_id)
        REFERENCES agreement (id, tenant_id) ON DELETE CASCADE
);

-- The referential checks of the tenant and tenant + agreement keys.
CREATE INDEX IF NOT EXISTS idx_agreement_consent_notice_tenant
    ON agreement_consent_notice (tenant_id, agreement_id);

COMMENT ON TABLE agreement_consent_notice IS
    'Write-once record that the 30-day expiry notice of a consent grant was sent (CAG-2.2, #6982)';

CREATE OR REPLACE FUNCTION apiome.agreement_consent_notice_write_once()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'agreement_consent_notice rows are write-once (grant %)', OLD.grant_id
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION apiome.agreement_consent_notice_write_once() IS
    'Refuses every UPDATE of agreement_consent_notice (CAG-2.2, #6982)';

DROP TRIGGER IF EXISTS trg_agreement_consent_notice_write_once ON apiome.agreement_consent_notice;
CREATE TRIGGER trg_agreement_consent_notice_write_once
    BEFORE UPDATE ON apiome.agreement_consent_notice
    FOR EACH ROW
    EXECUTE FUNCTION apiome.agreement_consent_notice_write_once();
