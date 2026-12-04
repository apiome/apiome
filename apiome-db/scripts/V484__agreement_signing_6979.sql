-- Agreement signing and activation — CAG-1.5 (#6979): click-to-sign signatures and the signed PDF.
--
-- Once every required party has approved the current version of an agreement in review (CAG-1.4,
-- V483), each of them signs it: a workspace member gives their name and title, ticks a legal
-- acknowledgment and signs on the party's behalf. When the last required party has signed, the
-- agreement becomes `active` and a PDF of the signed version is stored. This script adds:
--
--   agreement_signature        — a write-once record that a party signed a version: who signed
--                                (user, name, title, email), when, from which address, and the
--                                acknowledgment text they agreed to. One row per
--                                (agreement, version, party). Signatures name a version, so a
--                                proposal (the next version) voids them without deleting anything.
--   agreement_signed_document  — the signed PDF of the version that was activated, with its
--                                SHA-256. One row per agreement, written in the transaction that
--                                activates it.
--   agreement_event            — one more action, `sign` (its `party` names the signing party).
--
-- Rules kept by the database:
--
--   1. **Nothing crosses a tenant.** Both tables carry `tenant_id` and name their agreement through
--      `(agreement_id, tenant_id)`.
--   2. **A signature is immutable**, like versions, events, comments and approvals (V480 rule 4):
--      the trigger refuses every UPDATE except the database's own `signer_user_id` → NULL when that
--      user is deleted (the name, title and email stay). Nothing deletes a signature but the
--      agreement's own cascade, and an agreement that was ever in review is never deleted (V480
--      rule 3).
--   3. **A party signs a version once** (`UNIQUE (agreement_id, version, party)`).
--   4. **The signed document is write-once**: every UPDATE is refused, and an agreement has one.
--
-- That signing needs complete approvals, that only providers and consumers sign, and that the last
-- signature activates the agreement, is apiome-rest's `app.agreement_signing_store`.
--
-- Online: two new tables, one widened CHECK, one replaced trigger function. No existing row changes.
--
-- Rollback notes (reverse carefully in shared environments; the signatures and signed PDFs are lost):
--   DROP TABLE IF EXISTS apiome.agreement_signed_document, apiome.agreement_signature;
--   DROP FUNCTION IF EXISTS apiome.agreement_signed_document_write_once();
--   DELETE is not possible on agreement_event (write-once): leave `sign` rows and keep the widened
--   CHECK, or drop the trigger first. Re-apply the V483 body of apiome.agreement_history_write_once().

SET search_path TO apiome, public;

-- ---------------------------------------------------------------------------------------------------
-- 1. agreement_event — the sign action
-- ---------------------------------------------------------------------------------------------------
ALTER TABLE agreement_event DROP CONSTRAINT IF EXISTS agreement_event_action_check;
ALTER TABLE agreement_event
    ADD CONSTRAINT agreement_event_action_check
    CHECK (action IN ('create', 'update', 'submit', 'activate', 'terminate', 'propose', 'approve', 'sign'));

COMMENT ON COLUMN agreement_event.action IS
    'create | update | submit | activate | terminate | propose | approve (CAG-1.4, #6978) | sign (CAG-1.5, #6979)';
COMMENT ON COLUMN agreement_event.party IS
    'For an approve or sign event, the party it is for (CAG-1.4, #6978; CAG-1.5, #6979)';

-- ---------------------------------------------------------------------------------------------------
-- 2. agreement_signature — who signed which version
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agreement_signature (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agreement_id UUID NOT NULL,

    -- The signing party's name, as the agreement spelled it at that version.
    party TEXT NOT NULL
        CONSTRAINT agreement_signature_party_check CHECK (length(party) BETWEEN 1 AND 200),
    -- The version signed.
    version INTEGER NOT NULL
        CONSTRAINT agreement_signature_version_check CHECK (version >= 1),

    -- The workspace member who signed on the party's behalf. Rule 2: only this column is ever nulled.
    signer_user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    -- The signer's name and title as they wrote them in the signature block.
    signer_name TEXT NOT NULL
        CONSTRAINT agreement_signature_signer_name_check CHECK (btrim(signer_name) <> '' AND length(signer_name) <= 200),
    signer_title TEXT
        CONSTRAINT agreement_signature_signer_title_check CHECK (signer_title IS NULL OR length(signer_title) BETWEEN 1 AND 200),
    -- The signer's account (email) at the time, kept after the user row is gone.
    signer_label TEXT,

    signed_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- The address the signature came from; NULL when it could not be established.
    ip_address INET,
    -- The acknowledgment the signer ticked, word for word.
    acknowledgment_text TEXT NOT NULL
        CONSTRAINT agreement_signature_acknowledgment_check
        CHECK (btrim(acknowledgment_text) <> '' AND length(acknowledgment_text) <= 2000),

    -- Rule 3.
    CONSTRAINT agreement_signature_once_key UNIQUE (agreement_id, version, party),
    CONSTRAINT agreement_signature_agreement_fk
        FOREIGN KEY (agreement_id, tenant_id)
        REFERENCES agreement (id, tenant_id) ON DELETE CASCADE
);

-- The referential checks of the tenant + agreement and user keys ("a version's signatures" uses the once key).
CREATE INDEX IF NOT EXISTS idx_agreement_signature_agreement
    ON agreement_signature (tenant_id, agreement_id);
CREATE INDEX IF NOT EXISTS idx_agreement_signature_signer
    ON agreement_signature (signer_user_id) WHERE signer_user_id IS NOT NULL;

COMMENT ON TABLE agreement_signature IS
    'Immutable record of a party signing a version of an agreement: signer, time, address and acknowledgment (CAG-1.5, #6979)';
COMMENT ON COLUMN agreement_signature.party IS 'The signing party''s name as spelled in that version';
COMMENT ON COLUMN agreement_signature.version IS 'The agreement_version number signed';
COMMENT ON COLUMN agreement_signature.signer_user_id IS 'The workspace member who signed; NULL once that user is deleted';
COMMENT ON COLUMN agreement_signature.ip_address IS 'The address the signature came from; NULL when unknown';
COMMENT ON COLUMN agreement_signature.acknowledgment_text IS 'The legal acknowledgment the signer ticked, word for word';

-- ---------------------------------------------------------------------------------------------------
-- 3. Immutable: signatures join versions, events, comments and approvals
-- ---------------------------------------------------------------------------------------------------
-- Full replacement of the V483 body: a signature names its user in `signer_user_id`.
CREATE OR REPLACE FUNCTION apiome.agreement_history_write_once()
RETURNS trigger AS $$
DECLARE
    user_column TEXT := CASE
        WHEN TG_TABLE_NAME IN ('agreement_version', 'agreement_comment') THEN 'author_id'
        WHEN TG_TABLE_NAME = 'agreement_signature' THEN 'signer_user_id'
        ELSE 'actor_id'
    END;
BEGIN
    -- The one change allowed is the database's own: the user column → NULL when the user is deleted.
    IF (to_jsonb(NEW) ->> user_column) IS NULL
       AND (to_jsonb(NEW) - user_column) = (to_jsonb(OLD) - user_column) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION '% rows are write-once (agreement %)', TG_TABLE_NAME, OLD.agreement_id
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION apiome.agreement_history_write_once() IS
    'Refuses every UPDATE of agreement_version / agreement_event / agreement_comment / agreement_approval / agreement_signature except the user column being nulled by a user delete (CAG-1.1, #6975; CAG-1.4, #6978; CAG-1.5, #6979)';

DROP TRIGGER IF EXISTS trg_agreement_signature_write_once ON apiome.agreement_signature;
CREATE TRIGGER trg_agreement_signature_write_once
    BEFORE UPDATE ON apiome.agreement_signature
    FOR EACH ROW
    EXECUTE FUNCTION apiome.agreement_history_write_once();

-- ---------------------------------------------------------------------------------------------------
-- 4. agreement_signed_document — the signed PDF of the activated version
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agreement_signed_document (
    -- One per agreement (rule 4).
    agreement_id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,

    -- The version that was signed and activated.
    version INTEGER NOT NULL
        CONSTRAINT agreement_signed_document_version_check CHECK (version >= 1),
    -- The PDF, at most 10 MiB.
    content BYTEA NOT NULL
        CONSTRAINT agreement_signed_document_content_check CHECK (octet_length(content) BETWEEN 1 AND 10485760),
    -- SHA-256 (hex) of `content`, so a copy handed to a party can be checked against the record.
    sha256 TEXT NOT NULL
        CONSTRAINT agreement_signed_document_sha256_check CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT agreement_signed_document_agreement_fk
        FOREIGN KEY (agreement_id, tenant_id)
        REFERENCES agreement (id, tenant_id) ON DELETE CASCADE
);

-- The referential check of the tenant key.
CREATE INDEX IF NOT EXISTS idx_agreement_signed_document_tenant
    ON agreement_signed_document (tenant_id);

COMMENT ON TABLE agreement_signed_document IS
    'The signed PDF of the agreement version that was activated, write-once (CAG-1.5, #6979)';
COMMENT ON COLUMN agreement_signed_document.version IS 'The agreement_version number the PDF shows';
COMMENT ON COLUMN agreement_signed_document.sha256 IS 'SHA-256 (hex) of content';

-- Rule 4.
CREATE OR REPLACE FUNCTION apiome.agreement_signed_document_write_once()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'agreement_signed_document rows are write-once (agreement %)', OLD.agreement_id
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION apiome.agreement_signed_document_write_once() IS
    'Refuses every UPDATE of agreement_signed_document (CAG-1.5, #6979)';

DROP TRIGGER IF EXISTS trg_agreement_signed_document_write_once ON apiome.agreement_signed_document;
CREATE TRIGGER trg_agreement_signed_document_write_once
    BEFORE UPDATE ON apiome.agreement_signed_document
    FOR EACH ROW
    EXECUTE FUNCTION apiome.agreement_signed_document_write_once();
