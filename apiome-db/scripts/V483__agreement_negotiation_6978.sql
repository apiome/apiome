-- Agreement negotiation — CAG-1.4 (#6978): clause comments, proposed revisions and party approvals.
--
-- While an agreement is `in_review` its parties negotiate it: they comment on clauses, propose
-- changes (each proposal is the next `agreement_version`) and approve the version they accept. It is
-- activated only when every required party — each provider and each consumer; observers have no
-- obligations — has approved the same, current version. This script adds:
--
--   agreement_comment  — an append-only discussion: a comment on one clause (`term_id`) or on the
--                        agreement as a whole (`term_id` NULL), or a reply to a comment
--                        (`parent_id`). It keeps the version it was written at.
--   agreement_approval — an append-only record that a party approved a version, and who recorded
--                        it. One row per (agreement, version, party). Approvals name a version, so
--                        proposing a new version "resets" them without deleting anything: the
--                        current version simply has none yet.
--   agreement_event    — two more actions, `propose` and `approve`, and a `party` column naming the
--                        party an `approve` event is for.
--
-- Rules kept by the database:
--
--   1. **Nothing crosses a tenant.** Both tables carry `tenant_id` and name their agreement through
--      `(agreement_id, tenant_id)`.
--   2. **Comments and approvals are write-once**, like versions and events (V480 rule 4): the trigger
--      refuses every UPDATE except the database's own user column → NULL when that user is deleted.
--      Nothing deletes them but the agreement's own cascade, and an agreement that was ever in review
--      is never deleted (V480 rule 3) — so the negotiation history is preserved.
--   3. **A reply answers a comment of the same agreement** (`parent_id` → `(id, agreement_id)`).
--      That replies are one level deep, and the clause a comment names exists, is apiome-rest's
--      `app.agreement_negotiation_store`.
--   4. **A party approves a version once** (`UNIQUE (agreement_id, version, party)`).
--
-- Clause anchors: a comment names its clause by the term's `id`. Terms written before CAG-1.4 may
-- have none, so this script gives every live term without an id the next free `term-<n>` of its
-- agreement (apiome-rest's `app.agreement_model` does the same for every later write). As in V481,
-- only the live `agreement.terms` change: no version is written, and `agreement_version` snapshots
-- keep the shape they were written in.
--
-- Online: two new tables, one nullable column, one widened CHECK, one UPDATE over the agreements
-- holding a term without an id (none once it has run once).
--
-- Rollback notes (reverse carefully in shared environments; the negotiation history is lost):
--   DROP TABLE IF EXISTS apiome.agreement_approval, apiome.agreement_comment;
--   DELETE is not possible on agreement_event (write-once): leave `propose` / `approve` rows and keep
--   the widened CHECK, or drop the trigger first. ALTER TABLE apiome.agreement_event DROP COLUMN party;
--   re-apply the V480 body of apiome.agreement_history_write_once(). The term ids are not removed
--   (an id is an optional field of a term since CAG-1.1).

SET search_path TO apiome, public;

-- ---------------------------------------------------------------------------------------------------
-- 1. agreement_event — the propose and approve actions
-- ---------------------------------------------------------------------------------------------------
ALTER TABLE agreement_event ADD COLUMN IF NOT EXISTS party TEXT;

ALTER TABLE agreement_event DROP CONSTRAINT IF EXISTS agreement_event_party_check;
ALTER TABLE agreement_event
    ADD CONSTRAINT agreement_event_party_check CHECK (party IS NULL OR length(party) BETWEEN 1 AND 200);

ALTER TABLE agreement_event DROP CONSTRAINT IF EXISTS agreement_event_action_check;
ALTER TABLE agreement_event
    ADD CONSTRAINT agreement_event_action_check
    CHECK (action IN ('create', 'update', 'submit', 'activate', 'terminate', 'propose', 'approve'));

COMMENT ON COLUMN agreement_event.action IS
    'create | update | submit | activate | terminate | propose | approve (the last two from CAG-1.4, #6978)';
COMMENT ON COLUMN agreement_event.party IS
    'For an approve event, the party the approval is for (CAG-1.4, #6978)';

-- ---------------------------------------------------------------------------------------------------
-- 2. agreement_comment — the append-only discussion
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agreement_comment (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agreement_id UUID NOT NULL,

    -- The clause the comment is on (a term's `id`); NULL = the agreement as a whole.
    term_id TEXT
        CONSTRAINT agreement_comment_term_id_check CHECK (term_id IS NULL OR length(term_id) BETWEEN 1 AND 100),
    -- The comment this one answers; NULL = it opens a thread. Rule 3.
    parent_id UUID,
    -- The version the agreement was at when the comment was written.
    version INTEGER NOT NULL
        CONSTRAINT agreement_comment_version_check CHECK (version >= 1),
    body TEXT NOT NULL
        CONSTRAINT agreement_comment_body_check CHECK (btrim(body) <> '' AND length(body) <= 4000),

    author_id UUID REFERENCES users(id) ON DELETE SET NULL,
    author_label TEXT,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT agreement_comment_id_agreement_key UNIQUE (id, agreement_id),
    CONSTRAINT agreement_comment_agreement_fk
        FOREIGN KEY (agreement_id, tenant_id)
        REFERENCES agreement (id, tenant_id) ON DELETE CASCADE,
    CONSTRAINT agreement_comment_parent_fk
        FOREIGN KEY (parent_id, agreement_id)
        REFERENCES agreement_comment (id, agreement_id) ON DELETE CASCADE
);

-- An agreement's comments, oldest first (the list's keyset); also the agreement key's referential check.
CREATE INDEX IF NOT EXISTS idx_agreement_comment_agreement
    ON agreement_comment (tenant_id, agreement_id, created_at, id);
-- The referential checks of the parent and user keys.
CREATE INDEX IF NOT EXISTS idx_agreement_comment_parent
    ON agreement_comment (parent_id) WHERE parent_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_agreement_comment_author
    ON agreement_comment (author_id) WHERE author_id IS NOT NULL;

COMMENT ON TABLE agreement_comment IS
    'Append-only negotiation comments on an agreement or one of its clauses, with replies (CAG-1.4, #6978)';
COMMENT ON COLUMN agreement_comment.term_id IS 'The id of the term commented on; NULL = the whole agreement';
COMMENT ON COLUMN agreement_comment.parent_id IS 'The thread''s opening comment this one replies to; NULL = opens a thread';
COMMENT ON COLUMN agreement_comment.version IS 'The agreement''s version when the comment was written';

-- ---------------------------------------------------------------------------------------------------
-- 3. agreement_approval — who approved which version
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agreement_approval (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agreement_id UUID NOT NULL,

    -- The approving party's name, as the agreement spelled it at that version.
    party TEXT NOT NULL
        CONSTRAINT agreement_approval_party_check CHECK (length(party) BETWEEN 1 AND 200),
    -- The version approved.
    version INTEGER NOT NULL
        CONSTRAINT agreement_approval_version_check CHECK (version >= 1),
    note TEXT
        CONSTRAINT agreement_approval_note_check CHECK (note IS NULL OR length(note) <= 1000),

    -- The workspace member (or API key) who recorded the approval on the party's behalf.
    actor_id UUID REFERENCES users(id) ON DELETE SET NULL,
    actor_label TEXT,
    at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    -- Rule 4.
    CONSTRAINT agreement_approval_once_key UNIQUE (agreement_id, version, party),
    CONSTRAINT agreement_approval_agreement_fk
        FOREIGN KEY (agreement_id, tenant_id)
        REFERENCES agreement (id, tenant_id) ON DELETE CASCADE
);

-- The referential checks of the tenant + agreement and user keys ("a version's approvals" uses the once key).
CREATE INDEX IF NOT EXISTS idx_agreement_approval_agreement
    ON agreement_approval (tenant_id, agreement_id);
CREATE INDEX IF NOT EXISTS idx_agreement_approval_actor
    ON agreement_approval (actor_id) WHERE actor_id IS NOT NULL;

COMMENT ON TABLE agreement_approval IS
    'Append-only record of a party approving a version of an agreement, and who recorded it (CAG-1.4, #6978)';
COMMENT ON COLUMN agreement_approval.party IS 'The approving party''s name as spelled in that version';
COMMENT ON COLUMN agreement_approval.version IS 'The agreement_version number approved';

-- ---------------------------------------------------------------------------------------------------
-- 4. Write-once: comments and approvals join versions and events
-- ---------------------------------------------------------------------------------------------------
-- Full replacement of the V480 body: comments, like versions, name their user in `author_id`.
CREATE OR REPLACE FUNCTION apiome.agreement_history_write_once()
RETURNS trigger AS $$
DECLARE
    user_column TEXT := CASE
        WHEN TG_TABLE_NAME IN ('agreement_version', 'agreement_comment') THEN 'author_id'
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
    'Refuses every UPDATE of agreement_version / agreement_event / agreement_comment / agreement_approval except the user column being nulled by a user delete (CAG-1.1, #6975; CAG-1.4, #6978)';

DROP TRIGGER IF EXISTS trg_agreement_comment_write_once ON apiome.agreement_comment;
CREATE TRIGGER trg_agreement_comment_write_once
    BEFORE UPDATE ON apiome.agreement_comment
    FOR EACH ROW
    EXECUTE FUNCTION apiome.agreement_history_write_once();

DROP TRIGGER IF EXISTS trg_agreement_approval_write_once ON apiome.agreement_approval;
CREATE TRIGGER trg_agreement_approval_write_once
    BEFORE UPDATE ON apiome.agreement_approval
    FOR EACH ROW
    EXECUTE FUNCTION apiome.agreement_history_write_once();

-- ---------------------------------------------------------------------------------------------------
-- 5. Every live term gets an id (the clause anchor)
-- ---------------------------------------------------------------------------------------------------
-- A term without an id takes `term-<n>`, n counting up from the first number no term of the
-- agreement already uses as `term-<n>`; terms keep their order and every other field.
UPDATE agreement AS a
SET terms = (
    SELECT jsonb_agg(
               CASE
                   WHEN n.missing THEN n.term || jsonb_build_object('id', 'term-' || (n.taken + n.nth))
                   ELSE n.term
               END
               ORDER BY n.ord
           )
    FROM (
        SELECT t.term,
               t.ord,
               coalesce(t.term ->> 'id', '') = '' AS missing,
               -- The term's place among the agreement's terms without an id: 1, 2, 3…
               count(*) FILTER (WHERE coalesce(t.term ->> 'id', '') = '') OVER (ORDER BY t.ord) AS nth,
               -- The highest n already used as `term-<n>` in this agreement.
               coalesce(
                   max((substring(t.term ->> 'id' FROM '^term-([0-9]{1,9})$'))::int) OVER (),
                   0
               ) AS taken
        FROM jsonb_array_elements(a.terms) WITH ORDINALITY AS t(term, ord)
    ) AS n
)
WHERE EXISTS (
    SELECT 1 FROM jsonb_array_elements(a.terms) AS e WHERE coalesce(e ->> 'id', '') = ''
);

COMMENT ON COLUMN agreement.terms IS
    'Array of terms {type, metric, target, window, breach_consequence, id, …}; every term has an id unique within the agreement (CAG-1.4, #6978)';
