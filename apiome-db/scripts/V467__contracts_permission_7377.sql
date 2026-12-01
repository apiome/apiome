-- The `contracts` RBAC resource and the `contracts:*` API key scopes — SCT-1.4 (#7377).
--
-- Contracts (spec payload contract testing, SCT) is a new area beside Pacts. Its routes need a
-- permission of their own: a CI key that checks payloads must not be able to publish pacts or
-- versions, and reading a saved contract (which may hold real payloads) is more sensitive than
-- reading a spec. The Pact resource `pacts` and the `pact:*` scopes are untouched.
--
-- 1. RBAC resource `contracts` (view / create / edit / delete) in the built-in role grids:
--      Owner, Admin  view, create, edit, delete
--      Editor        view, create, edit — save a contract, edit its cases, run it
--      Viewer        view
--    `contracts:delete` is the Contracts admin permission: deleting a contract (and its run history)
--    and saving the workspace's Contracts settings.
--
-- 2. API key scopes, widening `api_keys_scopes_vocab_ck`:
--      contracts:check  the stateless checks (`POST …/contracts/check`, `…/check-trace`); the
--                       route still needs read access to the project it checks against
--      contracts:read   reads of saved contracts, cases, revisions, runs, status and settings
--      contracts:write  create and edit contracts and cases, import a contract file, start a run
--    Deleting a contract and saving the Contracts settings stay full-access (`*`) only.
--
-- The runtime allowlist lives in apiome-rest (`app.auth`), and every route of the area is tabled in
-- `docs/contracts-permission-matrix.json`. Every earlier scope is kept, `*` must still stand alone
-- (`api_keys_scopes_star_alone_ck`, unchanged) and agent keys stay pinned to `agent:invoke`.
--
-- Rollback notes:
--   UPDATE apiome.api_keys
--     SET scopes = array_remove(array_remove(array_remove(scopes, 'contracts:check'), 'contracts:read'), 'contracts:write')
--     WHERE scopes && ARRAY['contracts:check', 'contracts:read', 'contracts:write']::text[];  -- revoke keys left empty first
--   ALTER TABLE apiome.api_keys DROP CONSTRAINT IF EXISTS api_keys_scopes_vocab_ck;
--   ALTER TABLE apiome.api_keys ADD CONSTRAINT api_keys_scopes_vocab_ck
--     CHECK (scopes <@ ARRAY['*', 'diff:read', 'lint:read', 'agent:invoke', 'usage:ingest', 'registry:read',
--                            'registry:write', 'pact:read', 'pact:publish', 'pact:verify']::text[]);
--   DELETE FROM apiome.role_permissions WHERE resource = 'contracts';
--   -- and re-apply the V432 body of apiome.seed_builtin_roles so a reseed does not add it back.

SET search_path TO apiome, public;

-- ---------------------------------------------------------------------------------------------------
-- 1. API key scopes
-- ---------------------------------------------------------------------------------------------------
ALTER TABLE api_keys
  DROP CONSTRAINT IF EXISTS api_keys_scopes_vocab_ck;
ALTER TABLE api_keys
  ADD CONSTRAINT api_keys_scopes_vocab_ck
  CHECK (
    scopes <@ ARRAY[
      '*', 'diff:read', 'lint:read', 'agent:invoke', 'usage:ingest', 'registry:read', 'registry:write',
      'pact:read', 'pact:publish', 'pact:verify',
      'contracts:check', 'contracts:read', 'contracts:write'
    ]::text[]
  );

ALTER TABLE api_keys
  DROP CONSTRAINT IF EXISTS api_keys_kind_scopes_ck;
ALTER TABLE api_keys
  ADD CONSTRAINT api_keys_kind_scopes_ck
  CHECK (
    (kind = 'agent' AND scopes = ARRAY['agent:invoke']::text[])
    OR (kind = 'workspace' AND NOT ('agent:invoke' = ANY (scopes)))
  );

COMMENT ON COLUMN api_keys.scopes IS
  'Machine-key capability scopes (#4473, CTG-2.3; AGX-3.1 #4537; RDG-1.2 #5760; CDG-4.3 #5975; '
  'PFX-4.2 #6939; SCT-1.4 #7377). ''*'' = full access (default). CI tokens use diff:read and/or '
  'lint:read only — no write access. A usage source uses usage:ingest, which admits POST '
  '/v1/tenants/{tenant}/usage/ingest only. registry:read / registry:write admit the '
  'Confluent-compatible schema registry at /registry/schema/{tenant} only. pact:read / '
  'pact:publish / pact:verify admit the Pact Broker at /v1/tenants/{tenant}/pact-broker and the '
  'hosted verifier at /v1/tenants/{tenant}/pact-verifier (and pact:read the pacticipant registry '
  'reads) only. contracts:check admits the stateless Contracts checks, contracts:read the reads and '
  'contracts:write the edits and runs of saved contracts under /v1/tenants/{tenant}/contracts only. '
  'Agent keys carry exactly agent:invoke, which no REST route accepts. Enforced in apiome-rest auth '
  'allowlist.';

-- ---------------------------------------------------------------------------------------------------
-- 2. RBAC: the contracts resource in the built-in role grids
-- ---------------------------------------------------------------------------------------------------
-- Full replacement of the V432 function body with 'contracts' added. The function rewrites the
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
    all_resources TEXT[] := ARRAY['projects','versions','classes','properties','paths','types','imports','members','api_keys','billing','lint_findings','verification_targets','verification_evidence','consumer_contracts','teams','pacts','contracts'];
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

    -- Viewer: view-only on every resource.
    FOREACH r IN ARRAY all_resources LOOP
        INSERT INTO apiome.role_permissions (role_id, resource, action) VALUES (v_viewer, r, 'view');
    END LOOP;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION apiome.seed_builtin_roles(UUID) IS
    'Idempotently (re)seed the four built-in roles and their canonical permission grids for a tenant (#3611; lint_findings added by #4859; verification_targets added by #4730; verification_evidence added by #4731; consumer_contracts added by #4479; teams added by #5960; document_store:manage added by #7092; pacts added by #6914; contracts added by #7377)';

COMMENT ON COLUMN apiome.role_permissions.resource IS
    'One of: projects, versions, classes, properties, paths, types, imports, members, api_keys, billing, lint_findings, verification_targets, verification_evidence, consumer_contracts, teams, document_store, pacts, contracts';
COMMENT ON COLUMN apiome.role_permissions.action IS
    'One of: view, create, edit, delete, publish, manage (manage applies to document_store only)';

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
