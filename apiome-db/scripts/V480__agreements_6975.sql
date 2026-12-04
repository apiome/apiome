-- Agreements: the SLA agreement data model — CAG-1.1 (#6975).
--
-- An agreement is a machine-readable API agreement between organizations: who the parties are, the
-- terms they agree to (uptime, latency, rate limits, data retention), when it is in effect, and where
-- it is in its lifecycle. The Contracts roadmap calls this a "contract"; the word is taken by saved
-- payload contracts (SCT-3.1, `contract`), so this area is named *agreements* throughout. Three tables:
--
--   agreement         — the live agreement: title, status, parties, terms, effective dates and the
--                       number of its current version.
--   agreement_version — a write-once snapshot of the agreement's content (title, parties, terms,
--                       dates) each time it is created or edited, so the evolution of the terms
--                       during negotiation can be audited.
--   agreement_event   — an append-only log of what happened to it: created, edited, and each status
--                       transition (from → to, who, why).
--
-- And the RBAC resource `agreements` with the API key scopes `agreements:read` / `agreements:write`.
--
-- Rules kept by the database:
--
--   1. **Nothing crosses a tenant.** Every table carries `tenant_id`; a version or an event names its
--      agreement through `(agreement_id, tenant_id)`.
--   2. **The status vocabulary.** draft, in_review, active, expired, terminated, violated. Which moves
--      are allowed (draft → in_review → active → terminated) is apiome-rest's `app.agreement_store`.
--   3. **Only a draft is deleted.** A trigger refuses to DELETE an agreement that is not a draft, so
--      the history of an agreement that was ever in review is never lost. Deleting a tenant still
--      removes everything (the tenant cascade deletes the rows in one statement, which the trigger
--      allows when the tenant row itself is gone).
--   4. **Versions and events are write-once.** A trigger refuses every UPDATE except the database's
--      own `author_id` / `actor_id` → NULL when that user is deleted. A version's `number` is unique
--      per agreement and counts up from 1.
--
-- Shapes the database checks: JSON kinds (`parties` and `terms` are arrays), list sizes, the date
-- order (end on or after start), and non-blank titles. The parties' roles and the term types (a
-- discriminated union on `type`) are checked by apiome-rest's `app.agreement_model` before writing.
--
-- Online: three new tables; `api_keys` gets a widened scope CHECK and the built-in role grids are
-- reseeded. No change to an existing row.
--
-- Rollback notes (reverse carefully in shared environments; agreements are lost):
--   DROP TABLE IF EXISTS apiome.agreement_event, apiome.agreement_version, apiome.agreement;
--   DROP FUNCTION IF EXISTS apiome.agreement_history_write_once();
--   DROP FUNCTION IF EXISTS apiome.agreement_delete_draft_only();
--   UPDATE apiome.api_keys
--     SET scopes = array_remove(array_remove(scopes, 'agreements:read'), 'agreements:write')
--     WHERE scopes && ARRAY['agreements:read', 'agreements:write']::text[];  -- revoke keys left empty first
--   -- re-apply the V467 bodies of api_keys_scopes_vocab_ck and apiome.seed_builtin_roles, then
--   DELETE FROM apiome.role_permissions WHERE resource = 'agreements';

SET search_path TO apiome, public;

-- ---------------------------------------------------------------------------------------------------
-- 1. agreement — the live agreement
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agreement (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,

    title TEXT NOT NULL
        CONSTRAINT agreement_title_check CHECK (btrim(title) <> '' AND length(title) <= 200),
    description TEXT
        CONSTRAINT agreement_description_check CHECK (description IS NULL OR length(description) <= 4000),
    -- Rule 2.
    status TEXT NOT NULL DEFAULT 'draft'
        CONSTRAINT agreement_status_check
            CHECK (status IN ('draft', 'in_review', 'active', 'expired', 'terminated', 'violated')),
    -- An array of {name, role, organization?, metadata?}; role is provider | consumer | observer.
    parties JSONB NOT NULL
        CONSTRAINT agreement_parties_check
            CHECK (jsonb_typeof(parties) = 'array' AND jsonb_array_length(parties) BETWEEN 1 AND 50),
    -- An array of typed terms, each an object with a `type` discriminator.
    terms JSONB NOT NULL DEFAULT '[]'::jsonb
        CONSTRAINT agreement_terms_check
            CHECK (jsonb_typeof(terms) = 'array' AND jsonb_array_length(terms) <= 200),

    effective_start DATE,
    effective_end DATE,
    renewal_date DATE,
    CONSTRAINT agreement_effective_order_check
        CHECK (effective_start IS NULL OR effective_end IS NULL OR effective_end >= effective_start),

    -- The number of the newest agreement_version row.
    current_version INTEGER NOT NULL DEFAULT 1
        CONSTRAINT agreement_current_version_check CHECK (current_version >= 1),

    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_by_label TEXT,
    updated_by UUID REFERENCES users(id) ON DELETE SET NULL,
    updated_by_label TEXT,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT agreement_id_tenant_key UNIQUE (id, tenant_id)
);

-- The list: newest first, keyset on (created_at, id).
CREATE INDEX IF NOT EXISTS idx_agreement_tenant_created
    ON agreement (tenant_id, created_at DESC, id DESC);
-- The status filter.
CREATE INDEX IF NOT EXISTS idx_agreement_tenant_status
    ON agreement (tenant_id, status);
-- The party filter (`parties @> '[{"name": …}]'`).
CREATE INDEX IF NOT EXISTS idx_agreement_parties
    ON agreement USING GIN (parties jsonb_path_ops);
-- The referential checks of the user keys.
CREATE INDEX IF NOT EXISTS idx_agreement_created_by
    ON agreement (created_by) WHERE created_by IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_agreement_updated_by
    ON agreement (updated_by) WHERE updated_by IS NOT NULL;

COMMENT ON TABLE agreement IS
    'An SLA agreement between organizations: parties, typed terms, effective dates and status (CAG-1.1, #6975)';
COMMENT ON COLUMN agreement.status IS 'draft | in_review | active | expired | terminated | violated';
COMMENT ON COLUMN agreement.parties IS 'Array of {name, role: provider|consumer|observer, organization?, metadata?}';
COMMENT ON COLUMN agreement.terms IS 'Array of typed terms, discriminated by type: uptime | latency | rate_limit | data_retention';
COMMENT ON COLUMN agreement.current_version IS 'Number of the newest agreement_version snapshot';

-- Rule 3.
CREATE OR REPLACE FUNCTION apiome.agreement_delete_draft_only()
RETURNS trigger AS $$
BEGIN
    IF OLD.status = 'draft' THEN
        RETURN OLD;
    END IF;
    -- A tenant delete cascades here after the tenant row is gone; let it through.
    IF NOT EXISTS (SELECT 1 FROM apiome.tenants WHERE id = OLD.tenant_id) THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'only a draft agreement can be deleted (agreement % is %)', OLD.id, OLD.status
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION apiome.agreement_delete_draft_only() IS
    'Refuses to delete an agreement that is not a draft, except by a tenant delete (CAG-1.1, #6975)';

DROP TRIGGER IF EXISTS trg_agreement_delete_draft_only ON apiome.agreement;
CREATE TRIGGER trg_agreement_delete_draft_only
    BEFORE DELETE ON apiome.agreement
    FOR EACH ROW
    EXECUTE FUNCTION apiome.agreement_delete_draft_only();

-- ---------------------------------------------------------------------------------------------------
-- 2. agreement_version — write-once snapshots of the content
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agreement_version (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agreement_id UUID NOT NULL,

    -- Rule 4. 1, 2, 3… per agreement.
    number INTEGER NOT NULL
        CONSTRAINT agreement_version_number_check CHECK (number >= 1),
    title TEXT NOT NULL,
    description TEXT,
    parties JSONB NOT NULL
        CONSTRAINT agreement_version_parties_check CHECK (jsonb_typeof(parties) = 'array'),
    terms JSONB NOT NULL
        CONSTRAINT agreement_version_terms_check CHECK (jsonb_typeof(terms) = 'array'),
    effective_start DATE,
    effective_end DATE,
    renewal_date DATE,
    -- SHA-256 of the canonical JSON of the content (apiome-rest `app.agreement_store.content_hash`).
    content_hash CHAR(64) NOT NULL
        CONSTRAINT agreement_version_content_hash_check CHECK (content_hash ~ '^[0-9a-f]{64}$'),

    author_id UUID REFERENCES users(id) ON DELETE SET NULL,
    author_label TEXT,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT agreement_version_number_key UNIQUE (agreement_id, number),
    CONSTRAINT agreement_version_agreement_fk
        FOREIGN KEY (agreement_id, tenant_id)
        REFERENCES agreement (id, tenant_id) ON DELETE CASCADE
);

-- The referential checks of the tenant and agreement keys ("an agreement's versions" uses the number key).
CREATE INDEX IF NOT EXISTS idx_agreement_version_agreement
    ON agreement_version (tenant_id, agreement_id);
CREATE INDEX IF NOT EXISTS idx_agreement_version_author
    ON agreement_version (author_id) WHERE author_id IS NOT NULL;

COMMENT ON TABLE agreement_version IS
    'Write-once snapshot of an agreement''s content at each create and edit (CAG-1.1, #6975)';
COMMENT ON COLUMN agreement_version.number IS '1-based version number, unique per agreement';
COMMENT ON COLUMN agreement_version.content_hash IS 'SHA-256 (hex) of the canonical JSON of the snapshot content';

-- ---------------------------------------------------------------------------------------------------
-- 3. agreement_event — the append-only lifecycle log
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agreement_event (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agreement_id UUID NOT NULL,

    action TEXT NOT NULL
        CONSTRAINT agreement_event_action_check
            CHECK (action IN ('create', 'update', 'submit', 'activate', 'terminate')),
    from_status TEXT
        CONSTRAINT agreement_event_from_status_check
            CHECK (from_status IS NULL
                   OR from_status IN ('draft', 'in_review', 'active', 'expired', 'terminated', 'violated')),
    to_status TEXT NOT NULL
        CONSTRAINT agreement_event_to_status_check
            CHECK (to_status IN ('draft', 'in_review', 'active', 'expired', 'terminated', 'violated')),
    -- The version the agreement was at after the event.
    version INTEGER NOT NULL
        CONSTRAINT agreement_event_version_check CHECK (version >= 1),
    reason TEXT
        CONSTRAINT agreement_event_reason_check CHECK (reason IS NULL OR length(reason) <= 1000),

    actor_id UUID REFERENCES users(id) ON DELETE SET NULL,
    actor_label TEXT,
    at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT agreement_event_agreement_fk
        FOREIGN KEY (agreement_id, tenant_id)
        REFERENCES agreement (id, tenant_id) ON DELETE CASCADE
);

-- An agreement's events, newest first; also the referential check of the agreement key.
CREATE INDEX IF NOT EXISTS idx_agreement_event_agreement
    ON agreement_event (tenant_id, agreement_id, at DESC);
CREATE INDEX IF NOT EXISTS idx_agreement_event_actor
    ON agreement_event (actor_id) WHERE actor_id IS NOT NULL;

COMMENT ON TABLE agreement_event IS
    'Append-only log of an agreement''s creation, edits and status transitions (CAG-1.1, #6975)';
COMMENT ON COLUMN agreement_event.action IS 'create | update | submit | activate | terminate';

-- Rule 4, for both history tables.
CREATE OR REPLACE FUNCTION apiome.agreement_history_write_once()
RETURNS trigger AS $$
DECLARE
    user_column TEXT := CASE TG_TABLE_NAME WHEN 'agreement_version' THEN 'author_id' ELSE 'actor_id' END;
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
    'Refuses every UPDATE of agreement_version / agreement_event except the user column being nulled by a user delete (CAG-1.1, #6975)';

DROP TRIGGER IF EXISTS trg_agreement_version_write_once ON apiome.agreement_version;
CREATE TRIGGER trg_agreement_version_write_once
    BEFORE UPDATE ON apiome.agreement_version
    FOR EACH ROW
    EXECUTE FUNCTION apiome.agreement_history_write_once();

DROP TRIGGER IF EXISTS trg_agreement_event_write_once ON apiome.agreement_event;
CREATE TRIGGER trg_agreement_event_write_once
    BEFORE UPDATE ON apiome.agreement_event
    FOR EACH ROW
    EXECUTE FUNCTION apiome.agreement_history_write_once();

-- ---------------------------------------------------------------------------------------------------
-- 4. API key scopes
-- ---------------------------------------------------------------------------------------------------
--   agreements:read   reads of agreements, their versions and events
--   agreements:write  create and edit drafts, submit, activate and terminate
-- Deleting a draft stays full-access (`*`) only.
ALTER TABLE api_keys
  DROP CONSTRAINT IF EXISTS api_keys_scopes_vocab_ck;
ALTER TABLE api_keys
  ADD CONSTRAINT api_keys_scopes_vocab_ck
  CHECK (
    scopes <@ ARRAY[
      '*', 'diff:read', 'lint:read', 'agent:invoke', 'usage:ingest', 'registry:read', 'registry:write',
      'pact:read', 'pact:publish', 'pact:verify',
      'contracts:check', 'contracts:read', 'contracts:write',
      'agreements:read', 'agreements:write'
    ]::text[]
  );

COMMENT ON COLUMN api_keys.scopes IS
  'Machine-key capability scopes (#4473, CTG-2.3; AGX-3.1 #4537; RDG-1.2 #5760; CDG-4.3 #5975; '
  'PFX-4.2 #6939; SCT-1.4 #7377; CAG-1.1 #6975). ''*'' = full access (default). CI tokens use diff:read and/or '
  'lint:read only — no write access. A usage source uses usage:ingest, which admits POST '
  '/v1/tenants/{tenant}/usage/ingest only. registry:read / registry:write admit the '
  'Confluent-compatible schema registry at /registry/schema/{tenant} only. pact:read / '
  'pact:publish / pact:verify admit the Pact Broker at /v1/tenants/{tenant}/pact-broker and the '
  'hosted verifier at /v1/tenants/{tenant}/pact-verifier (and pact:read the pacticipant registry '
  'reads) only. contracts:check admits the stateless Contracts checks, contracts:read the reads and '
  'contracts:write the edits and runs of saved contracts under /v1/tenants/{tenant}/contracts only. '
  'agreements:read admits the reads and agreements:write the edits and status transitions of '
  'agreements under /v1/tenants/{tenant}/agreements only. '
  'Agent keys carry exactly agent:invoke, which no REST route accepts. Enforced in apiome-rest auth '
  'allowlist.';

-- ---------------------------------------------------------------------------------------------------
-- 5. RBAC: the agreements resource in the built-in role grids
-- ---------------------------------------------------------------------------------------------------
-- Full replacement of the V467 function body with 'agreements' added. The function rewrites the
-- built-in grids from scratch on every call, so replacing it here and reseeding below is idempotent.
CREATE OR REPLACE FUNCTION apiome.seed_builtin_roles(p_tenant UUID)
RETURNS void AS $$
DECLARE
    v_owner UUID;
    v_admin UUID;
    v_editor UUID;
    v_viewer UUID;
    -- Resources that behave like editable content (full CRUD for Editor).
    content_resources TEXT[] := ARRAY['projects','versions','classes','properties','paths','imports','api_keys'];
    all_resources TEXT[] := ARRAY['projects','versions','classes','properties','paths','types','imports','members','api_keys','billing','lint_findings','verification_targets','verification_evidence','consumer_contracts','teams','pacts','contracts','agreements'];
    r TEXT;
BEGIN
    -- Upsert the four built-in roles.
    INSERT INTO apiome.roles (tenant_id, slug, name, description, is_builtin) VALUES
        (p_tenant, 'owner',  'Owner',  'Full control of the tenant, including billing and members.', true),
        (p_tenant, 'admin',  'Admin',  'Manage members, roles, and all content; no billing administration.', true),
        (p_tenant, 'editor', 'Editor', 'Create and edit content, but cannot publish, manage members, or change settings.', true),
        (p_tenant, 'viewer', 'Viewer', 'Read-only access to the tenant.', true)
    ON CONFLICT (tenant_id, slug) DO UPDATE
        SET name = EXCLUDED.name,
            description = EXCLUDED.description,
            is_builtin = true;

    SELECT id INTO v_owner  FROM apiome.roles WHERE tenant_id = p_tenant AND slug = 'owner';
    SELECT id INTO v_admin  FROM apiome.roles WHERE tenant_id = p_tenant AND slug = 'admin';
    SELECT id INTO v_editor FROM apiome.roles WHERE tenant_id = p_tenant AND slug = 'editor';
    SELECT id INTO v_viewer FROM apiome.roles WHERE tenant_id = p_tenant AND slug = 'viewer';

    -- Rewrite built-in grids from scratch (idempotent / self-healing).
    DELETE FROM apiome.role_permissions WHERE role_id IN (v_owner, v_admin, v_editor, v_viewer);

    -- Owner: every action on every resource, plus version publishing and waiver approval.
    FOREACH r IN ARRAY all_resources LOOP
        INSERT INTO apiome.role_permissions (role_id, resource, action)
        SELECT v_owner, r, a FROM unnest(ARRAY['view','create','edit','delete']) AS a;
    END LOOP;
    INSERT INTO apiome.role_permissions (role_id, resource, action) VALUES (v_owner, 'versions', 'publish');
    INSERT INTO apiome.role_permissions (role_id, resource, action) VALUES (v_owner, 'lint_findings', 'publish');
    INSERT INTO apiome.role_permissions (role_id, resource, action) VALUES (v_owner, 'document_store', 'manage');

    -- Admin: same as Owner but billing is view-only (billing administration is Owner-only).
    FOREACH r IN ARRAY all_resources LOOP
        IF r = 'billing' THEN
            INSERT INTO apiome.role_permissions (role_id, resource, action) VALUES (v_admin, 'billing', 'view');
        ELSE
            INSERT INTO apiome.role_permissions (role_id, resource, action)
            SELECT v_admin, r, a FROM unnest(ARRAY['view','create','edit','delete']) AS a;
        END IF;
    END LOOP;
    INSERT INTO apiome.role_permissions (role_id, resource, action) VALUES (v_admin, 'versions', 'publish');
    INSERT INTO apiome.role_permissions (role_id, resource, action) VALUES (v_admin, 'lint_findings', 'publish');
    -- document_store: one action, manage — where the tenant's documents are kept (#7092). Owner and
    -- Admin only: it is a tenant setting backed by a credential, never content editing.
    INSERT INTO apiome.role_permissions (role_id, resource, action) VALUES (v_admin, 'document_store', 'manage');

    -- Editor: full CRUD on content resources; view-only on governance resources; no publish.
    -- lint_findings: view + edit (assign, acknowledge, request waivers) but no approval.
    -- verification_targets: view only — enough to run verification, not to redefine where it points.
    -- verification_evidence: view + create — recording a run is what verification *is*, and evidence
    -- cannot be edited by anyone (it is immutable) or deleted by an Editor (that is retention).
    -- consumer_contracts: view + create + edit — declaring what your service consumes is developer
    -- work; deleting a consumer removes a signal that guards other people's changes, so it is not.
    -- teams: view only — who owns what, and who is paged for it, is a decision for Owner/Admin.
    -- pacts: view + create + edit — registering a pacticipant and recording its versions, branches
    -- and tags is what CI does; deleting one removes its whole version history, so it is not.
    -- contracts: view + create + edit — saving a contract, editing its cases and running it is
    -- developer and CI work; deleting a contract (and its run history) and changing the workspace's
    -- Contracts settings is the Contracts admin permission, so it is Owner/Admin only.
    -- agreements: view + create + edit — drafting an agreement and moving it through review is the
    -- work of the people who negotiate it; deleting a draft is Owner/Admin only (CAG-1.1).
    FOREACH r IN ARRAY content_resources LOOP
        INSERT INTO apiome.role_permissions (role_id, resource, action)
        SELECT v_editor, r, a FROM unnest(ARRAY['view','create','edit','delete']) AS a;
    END LOOP;
    INSERT INTO apiome.role_permissions (role_id, resource, action)
    SELECT v_editor, res, 'view' FROM unnest(ARRAY['types','members','billing','verification_targets','teams']) AS res;
    INSERT INTO apiome.role_permissions (role_id, resource, action)
    SELECT v_editor, 'lint_findings', a FROM unnest(ARRAY['view','edit']) AS a;
    INSERT INTO apiome.role_permissions (role_id, resource, action)
    SELECT v_editor, 'verification_evidence', a FROM unnest(ARRAY['view','create']) AS a;
    INSERT INTO apiome.role_permissions (role_id, resource, action)
    SELECT v_editor, 'consumer_contracts', a FROM unnest(ARRAY['view','create','edit']) AS a;
    INSERT INTO apiome.role_permissions (role_id, resource, action)
    SELECT v_editor, 'pacts', a FROM unnest(ARRAY['view','create','edit']) AS a;
    INSERT INTO apiome.role_permissions (role_id, resource, action)
    SELECT v_editor, 'contracts', a FROM unnest(ARRAY['view','create','edit']) AS a;
    INSERT INTO apiome.role_permissions (role_id, resource, action)
    SELECT v_editor, 'agreements', a FROM unnest(ARRAY['view','create','edit']) AS a;

    -- Viewer: view-only on every resource.
    FOREACH r IN ARRAY all_resources LOOP
        INSERT INTO apiome.role_permissions (role_id, resource, action) VALUES (v_viewer, r, 'view');
    END LOOP;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION apiome.seed_builtin_roles(UUID) IS
    'Idempotently (re)seed the four built-in roles and their canonical permission grids for a tenant (#3611; lint_findings added by #4859; verification_targets added by #4730; verification_evidence added by #4731; consumer_contracts added by #4479; teams added by #5960; document_store:manage added by #7092; pacts added by #6914; contracts added by #7377; agreements added by #6975)';

COMMENT ON COLUMN apiome.role_permissions.resource IS
    'One of: projects, versions, classes, properties, paths, types, imports, members, api_keys, billing, lint_findings, verification_targets, verification_evidence, consumer_contracts, teams, document_store, pacts, contracts, agreements';

-- Reseed every existing tenant so the new resource lands in all built-in grids.
DO $$
DECLARE
    t RECORD;
BEGIN
    FOR t IN SELECT id FROM apiome.tenants LOOP
        PERFORM apiome.seed_builtin_roles(t.id);
    END LOOP;
END;
$$;
