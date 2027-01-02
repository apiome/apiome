-- The role the hourly product-use counts are read with (OPS-1.16, #8189).
--
-- The scheduled job `product_use` (apiome-rest, app/product_use.py) counts projects, workspaces, quality
-- scores and sign-up steps for the operations dashboard. This script creates the role it reads them as,
-- apiome_product_use, which may read the columns those counts need and write nothing.
--
-- * The role cannot sign in and never needs a password. The worker takes it on for one read-only
--   transaction (`set_config('role', …, true)`), and is itself again when that ends.
-- * Columns are granted one by one: no name, e-mail address, description, document or key is among them,
--   and a column or table added later stays closed. `tenants.slug` is there to leave out the workspaces
--   that `APIOME_PRODUCT_USE_EXCLUDED_WORKSPACES` lists.
-- * To take a role on, the worker's own role must be a member of it. The role that migrates becomes one
--   here. When services sign in as another role that is not a superuser, run as an administrator:
--     GRANT apiome_product_use TO <the role in the worker's DATABASE_URL>;
--   Until then the job fails each hour and the counts are marked as old; nothing else is affected.
--
-- Running it again, or on a server where the role exists (roles belong to the server, not to one
-- database), takes back every grant it has in this schema, then grants the list below.
--
-- A new count that reads another column must GRANT it in a migration of its own.
-- apiome-rest/tests/test_product_use_db.py runs every count as this role and fails when one is missing.
--
-- Needs CREATEROLE (or a superuser) when the role does not exist yet.
--
-- Lock impact: catalog changes only; no table is locked or rewritten.
--
-- Rollback notes (roll apiome-rest back first; DROP ROLE needs every database rolled back):
--   DROP OWNED BY apiome_product_use; DROP ROLE apiome_product_use;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'apiome_product_use') THEN
    BEGIN
      CREATE ROLE apiome_product_use NOLOGIN;
    EXCEPTION WHEN duplicate_object OR unique_violation THEN
      NULL; -- Another database of this server was migrated at the same moment.
    END;
  END IF;

  BEGIN
    EXECUTE format('GRANT apiome_product_use TO %I', current_user);
  EXCEPTION WHEN insufficient_privilege THEN
    RAISE WARNING 'The worker cannot read the product-use counts. As an administrator of the server, run: GRANT apiome_product_use TO %;', current_user;
  END;
END
$$;

REVOKE ALL ON SCHEMA apiome FROM apiome_product_use;
REVOKE ALL ON ALL TABLES IN SCHEMA apiome FROM apiome_product_use;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA apiome FROM apiome_product_use;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA apiome FROM apiome_product_use;

GRANT USAGE ON SCHEMA apiome TO apiome_product_use;

-- Workspaces, their plans, and who belongs to them.
GRANT SELECT (id, slug, enabled, deleted_at, created_at) ON apiome.tenants TO apiome_product_use;
GRANT SELECT (tenant_id, license_id) ON apiome.tenant_licenses TO apiome_product_use;
GRANT SELECT (id, name, license_type, seats, enabled) ON apiome.licenses TO apiome_product_use;
GRANT SELECT (tenant_id, user_id) ON apiome.tenant_users TO apiome_product_use;
GRANT SELECT (id, created_at, deleted_at) ON apiome.users TO apiome_product_use;

-- Projects, versions, and what says that a version was imported.
GRANT SELECT (id, tenant_id, publishable, is_sample, deleted_at) ON apiome.projects TO apiome_product_use;
GRANT SELECT (id, project_id, creator_id, created_at, deleted_at, source_format, quality_score)
  ON apiome.versions TO apiome_product_use;
GRANT SELECT (version_id) ON apiome.version_import_snapshots TO apiome_product_use;
GRANT SELECT (tenant_id, version_id, source, actor_id, taken_at) ON apiome.quality_snapshot TO apiome_product_use;

-- When a workspace last did something.
GRANT SELECT (tenant_id, actor_id, created_at) ON apiome.workflow_audit TO apiome_product_use;
GRANT SELECT (tenant_id, actor_id, finished_at) ON apiome.export_run_ledger TO apiome_product_use;
GRANT SELECT (tenant_id, actor_id, started_at) ON apiome.contract_run TO apiome_product_use;
GRANT SELECT (tenant_id, usage_date, request_count) ON apiome.mock_usage TO apiome_product_use;
GRANT SELECT (tenant_id, created_by, last_used_at) ON apiome.mcp_api_keys TO apiome_product_use;
GRANT SELECT (tenant_id, created_by_user_id, kind, last_used_at) ON apiome.api_keys TO apiome_product_use;
