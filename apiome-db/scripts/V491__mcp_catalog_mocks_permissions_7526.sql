-- V491: role checks for the MCP catalog and mock instances (RCH-3, #7526)
--
-- The MCP catalog and mock write routes of apiome-rest checked tenant membership only, so a Viewer
-- could store an endpoint's credential, publish it, delete it, fire live tool calls and manage mock
-- instances. apiome-rest now asks for a permission on two new resources; this migration seeds them
-- into the four built-in role grids:
--
--   mcp_catalog  Owner / Admin: view, create, edit, delete, publish
--                Editor:        view, create, edit
--                Viewer:        view
--   mocks        Owner / Admin / Editor: view, create, edit, delete
--                Viewer:                 view
--
-- A member with no assigned role inherits the Editor grid. Custom roles are not changed: they hold
-- no grant on the new resources until an administrator adds one on the Roles page.
--
-- Idempotent: seed_builtin_roles rewrites the built-in grids from scratch.
--
-- Rollback: re-create apiome.seed_builtin_roles from V480 and run it for every tenant; then
--   DELETE FROM apiome.role_permissions WHERE resource IN ('mcp_catalog', 'mocks');

SET search_path TO apiome, public;

CREATE OR REPLACE FUNCTION apiome.seed_builtin_roles(p_tenant UUID)
RETURNS void AS $$
DECLARE
    v_owner UUID;
    v_admin UUID;
    v_editor UUID;
    v_viewer UUID;
    -- Resources that behave like editable content (full CRUD for Editor).
    content_resources TEXT[] := ARRAY['projects','versions','classes','properties','paths','imports','api_keys','mocks'];
    all_resources TEXT[] := ARRAY['projects','versions','classes','properties','paths','types','imports','members','api_keys','billing','lint_findings','verification_targets','verification_evidence','consumer_contracts','teams','pacts','contracts','agreements','mcp_catalog','mocks'];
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
    -- mcp_catalog:publish is the catalog's elevated grant (#7526): publishing an endpoint to the
    -- public registry, storing or clearing its credential, its OAuth flow and a confirmed
    -- destructive live tool call. Owner and Admin only.
    INSERT INTO apiome.role_permissions (role_id, resource, action) VALUES (v_owner, 'mcp_catalog', 'publish');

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
    INSERT INTO apiome.role_permissions (role_id, resource, action) VALUES (v_admin, 'mcp_catalog', 'publish');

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
    -- mcp_catalog: view + create + edit — registering an MCP endpoint, running discovery and probes,
    -- tagging and collecting is cataloguing work; deleting an endpoint, a category or a collection,
    -- and everything behind mcp_catalog:publish, is Owner/Admin only (#7526).
    -- mocks: full CRUD (a content resource) — standing a mock up and tearing it down is routine
    -- developer work (#7526).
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
    INSERT INTO apiome.role_permissions (role_id, resource, action)
    SELECT v_editor, 'mcp_catalog', a FROM unnest(ARRAY['view','create','edit']) AS a;

    -- Viewer: view-only on every resource.
    FOREACH r IN ARRAY all_resources LOOP
        INSERT INTO apiome.role_permissions (role_id, resource, action) VALUES (v_viewer, r, 'view');
    END LOOP;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION apiome.seed_builtin_roles(UUID) IS
    'Idempotently (re)seed the four built-in roles and their canonical permission grids for a tenant (#3611; lint_findings added by #4859; verification_targets added by #4730; verification_evidence added by #4731; consumer_contracts added by #4479; teams added by #5960; document_store:manage added by #7092; pacts added by #6914; contracts added by #7377; agreements added by #6975; mcp_catalog and mocks added by #7526)';

COMMENT ON COLUMN apiome.role_permissions.resource IS
    'One of: projects, versions, classes, properties, paths, types, imports, members, api_keys, billing, lint_findings, verification_targets, verification_evidence, consumer_contracts, teams, document_store, pacts, contracts, agreements, mcp_catalog, mocks';

-- Reseed every existing tenant so the new resources land in all built-in grids.
DO $$
DECLARE
    t RECORD;
BEGIN
    FOR t IN SELECT id FROM apiome.tenants LOOP
        PERFORM apiome.seed_builtin_roles(t.id);
    END LOOP;
END;
$$;
