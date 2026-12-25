-- A read-only role for Browse (REL-8, #8096; the first slice of #7788).
--
-- Browse is anonymous and public and only reads, yet it signed in with whatever role it was given,
-- in practice the owner of every table. This script creates apiome_browse_ro, which may read what
-- Browse's statements read and nothing else.
--
-- * The role has no password and cannot sign in (NOLOGIN) until an operator turns that on:
--     ALTER ROLE apiome_browse_ro LOGIN;   then, in psql,   \password apiome_browse_ro
--   See "The Browse database role" in docs/runbooks/PRODUCTION_DEPLOY.md.
-- * Tables are granted column by column, so e-mail addresses, contact addresses, internal settings
--   and any column added later stay closed. Two relations are granted whole because they hold
--   public listings only: browse_public_projects and the view mcp_v_public_endpoints.
-- * No sequences, no functions and no default privileges: a table created later is closed.
--
-- Running it again, or on a server where the role exists (roles belong to the server, not to one
-- database), first takes back every grant the role has in this schema, then grants the list below.
-- The role's password and LOGIN are left as they are.
--
-- A later migration that DROPs and re-creates one of these relations, or a new Browse statement that
-- reads another column, must GRANT again. apiome-browse/lib/__tests__/readOnlyRole.db.test.ts runs
-- every Browse statement as this role and fails when a grant is missing.
--
-- Needs CREATEROLE (or a superuser) when the role does not exist yet.
--
-- Lock impact: catalog changes only; no table is locked or rewritten.
--
-- Rollback notes (point Browse at another role first; DROP ROLE needs every database rolled back):
--   DROP OWNED BY apiome_browse_ro; DROP ROLE apiome_browse_ro;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'apiome_browse_ro') THEN
    BEGIN
      CREATE ROLE apiome_browse_ro NOLOGIN;
    EXCEPTION WHEN duplicate_object OR unique_violation THEN
      NULL; -- Another database of this server was migrated at the same moment.
    END;
  END IF;
END
$$;

REVOKE ALL ON SCHEMA apiome FROM apiome_browse_ro;
REVOKE ALL ON ALL TABLES IN SCHEMA apiome FROM apiome_browse_ro;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA apiome FROM apiome_browse_ro;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA apiome FROM apiome_browse_ro;

GRANT USAGE ON SCHEMA apiome TO apiome_browse_ro;

-- Public listings.
GRANT SELECT ON apiome.browse_public_projects, apiome.mcp_v_public_endpoints TO apiome_browse_ro;

-- Organizations, projects and versions.
GRANT SELECT (id, name, slug, description, enabled, deleted_at, created_at)
  ON apiome.tenants TO apiome_browse_ro;
GRANT SELECT (id, tenant_id, name, slug, description, enabled, deleted_at, created_at, public_payload_check)
  ON apiome.projects TO apiome_browse_ro;
GRANT SELECT (id, project_id, version_id, description, change_log, commit_message, visibility, published,
              published_at, enabled, deleted_at, created_at, updated_at, source_format, protocol,
              mock_enabled, operation_count, schema_count, quality_grade, quality_score)
  ON apiome.versions TO apiome_browse_ro;
GRANT SELECT (id, version_id, name, message) ON apiome.version_tags TO apiome_browse_ro;
GRANT SELECT (version_id, url, variables, sort_order) ON apiome.version_server TO apiome_browse_ro;
GRANT SELECT (id, published_revision_id, baseline_revision_id, status, max_severity, changelog_json, updated_at)
  ON apiome.version_changelogs TO apiome_browse_ro;
GRANT SELECT (tenant_id, project_id, settings) ON apiome.sdk_generation_settings TO apiome_browse_ro;

-- What a version holds, for search and the counts on cards.
GRANT SELECT (id, version_id, pathname) ON apiome.version_path TO apiome_browse_ro;
GRANT SELECT (id, version_path_id, operation) ON apiome.path_operation TO apiome_browse_ro;
GRANT SELECT (path_operation_id, operation_id, summary, description)
  ON apiome.path_operation_description TO apiome_browse_ro;
GRANT SELECT (id, version_path_id, name, in_location, summary, description, data)
  ON apiome.shared_path_parameter TO apiome_browse_ro;
GRANT SELECT (id, version_path_id, name, description) ON apiome.shared_path_request_body TO apiome_browse_ro;
GRANT SELECT (shared_path_request_body_id, media_type)
  ON apiome.shared_path_request_body_content TO apiome_browse_ro;
GRANT SELECT (id, version_path_id, status_code, description) ON apiome.shared_path_response TO apiome_browse_ro;
GRANT SELECT (shared_path_response_id, media_type) ON apiome.shared_path_response_content TO apiome_browse_ro;
GRANT SELECT (id, version_id, name, description, schema, deleted_at) ON apiome.classes TO apiome_browse_ro;
GRANT SELECT (id, class_id, name, description, data) ON apiome.class_properties TO apiome_browse_ro;

-- The public MCP catalog. endpoint_url and registry_metadata are compared on the server, to leave
-- out registry results the catalog already has; Browse never sends them to a visitor.
GRANT SELECT (id, tenant_id, name, slug, endpoint_url, host, visibility, published, enabled, deleted_at,
              added_via, registry_metadata)
  ON apiome.mcp_endpoints TO apiome_browse_ro;
GRANT SELECT (id, version_id, item_type, name, title, description, uri, uri_template, ordinal)
  ON apiome.mcp_capability_items TO apiome_browse_ro;
GRANT SELECT (id, tenant_id, name, slug, description, is_published) ON apiome.mcp_collections TO apiome_browse_ro;
GRANT SELECT (tenant_id, collection_id, endpoint_id, position, added_at)
  ON apiome.mcp_collection_members TO apiome_browse_ro;

-- API products on the portal.
GRANT SELECT (id, tenant_id, slug, name, summary, owner_team_id, visibility, state, updated_at, retire_at,
              deprecation_message, deleted_at)
  ON apiome.api_products TO apiome_browse_ro;
GRANT SELECT (id, tenant_id, product_id, member_kind, member_ref, version_selector, environment, created_at)
  ON apiome.api_product_members TO apiome_browse_ro;
GRANT SELECT (id, tenant_id, product_id, slug, name, description, auth_strategy, auth_config, limits,
              concurrency, approval, credential_ttl_days, terms_url, pricing_note, state, retire_at,
              deprecation_message, successor_plan_id, deleted_at)
  ON apiome.api_plans TO apiome_browse_ro;
GRANT SELECT (id, name, deleted_at) ON apiome.teams TO apiome_browse_ro;
