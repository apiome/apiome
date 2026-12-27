-- A soft-deleted entry keeps its name reserved, on every table where a person picks the name — RDB-15 (#7784).
--
-- Tables with `deleted_at` followed two rules. `tenants`, `projects`, `versions`, `properties`,
-- `api_keys` and `mcp_endpoints` count deleted rows in their unique key; the tables below did not
-- (`WHERE deleted_at IS NULL`), so the same delete kept one name and freed another. Owner decision
-- (2026-12-05): a name is unique within its tenant (or its parent inside the tenant), and a deleted
-- entry holds it until it is permanently deleted or renamed. The twelve indexes below now count every
-- row. The unique indexes that stay partial on `deleted_at` are listed, each with its reason, in
-- `test/soft-delete-unique-index-allowlist.json`; `test/soft-delete-unique-indexes.test.ts` enforces it.
--
-- `verification_schedule` stays partial on `contract_id IS NULL`: a contract's schedule has a derived
-- slug (`contract-<id>`) nobody picks, and it is created again after a delete. Its own key,
-- `idx_verification_schedule_contract`, keeps it to one per contract.
--
-- Names already used more than once: the live entry keeps the name, else the entry deleted last. The
-- other deleted entries are renamed `<name>-deleted-<first 12 hex digits of the id>`.
--
-- Lock impact: SHARE ROW EXCLUSIVE on the twelve tables until the script commits: reads go on, writes
-- wait. Each table is read twice (duplicates, index build); all hold a few rows per workspace.
--
-- Rollback: roll back apiome-rest first, then for each table drop the new index and create the old one
--   again (definitions in V468, V388, V387, V297, V299, V284, V253, V211, V281, V366, V243), such as
--   DROP INDEX IF EXISTS apiome.teams_tenant_slug_key;
--   CREATE UNIQUE INDEX IF NOT EXISTS idx_teams_tenant_slug ON apiome.teams (tenant_id, slug) WHERE deleted_at IS NULL;
--   Renamed deleted entries keep their new name; the old one is what comes before `-deleted-` (its
--   first 99 characters).

SET search_path TO apiome, public;

LOCK TABLE
    apiome.contract, apiome.api_plans, apiome.api_products, apiome.catalog_agents,
    apiome.catalog_components, apiome.catalog_models, apiome.teams, apiome.verification_schedule,
    apiome.verification_target, apiome.catalog_connectors, apiome.operational_components,
    apiome.workspace_custom_actions
    IN SHARE ROW EXCLUSIVE MODE;

-- Rename the deleted entries that share a name with a live or a later-deleted one. 99 characters of the
-- old name plus the suffix fit the shortest column (workspace_custom_actions.name, 120).
DO $$
DECLARE
    target record;
BEGIN
    FOR target IN
        SELECT * FROM (VALUES
            ('contract',                 'slug', 'tenant_id, slug',        'true'),
            ('api_plans',                'slug', 'product_id, slug',       'true'),
            ('api_products',             'slug', 'tenant_id, slug',        'true'),
            ('catalog_agents',           'slug', 'tenant_id, slug',        'true'),
            ('catalog_components',       'slug', 'tenant_id, slug',        'true'),
            ('catalog_models',           'slug', 'tenant_id, slug',        'true'),
            ('teams',                    'slug', 'tenant_id, slug',        'true'),
            ('verification_schedule',    'slug', 'tenant_id, lower(slug)', 'contract_id IS NULL'),
            ('verification_target',      'slug', 'tenant_id, slug',        'true'),
            ('catalog_connectors',       'name', 'tenant_id, lower(name)', 'true'),
            ('operational_components',   'name', 'tenant_id, kind, name',  'true'),
            ('workspace_custom_actions', 'name', 'tenant_id, lower(name)', 'true')
        ) AS t (table_name, name_column, unique_key, applies_to)
    LOOP
        EXECUTE format(
            $sql$
            UPDATE apiome.%1$I AS entry
               SET %2$I = rtrim(left(entry.%2$I, 99), ' -') || '-deleted-'
                          || left(replace(entry.id::text, '-', ''), 12)
              FROM (
                    SELECT id, row_number() OVER (
                               PARTITION BY %3$s ORDER BY (deleted_at IS NULL) DESC, deleted_at DESC, id
                           ) AS place
                      FROM apiome.%1$I
                     WHERE %4$s
                   ) AS ranked
             WHERE ranked.id = entry.id
               AND ranked.place > 1
               AND entry.deleted_at IS NOT NULL
            $sql$,
            target.table_name, target.name_column, target.unique_key, target.applies_to
        );
    END LOOP;
END;
$$;

CREATE UNIQUE INDEX IF NOT EXISTS contract_tenant_slug_key ON apiome.contract (tenant_id, slug);
DROP INDEX IF EXISTS apiome.contract_tenant_slug_live_key;

CREATE UNIQUE INDEX IF NOT EXISTS api_plans_product_slug_key ON apiome.api_plans (product_id, slug);
DROP INDEX IF EXISTS apiome.idx_api_plans_product_slug;

CREATE UNIQUE INDEX IF NOT EXISTS api_products_tenant_slug_key ON apiome.api_products (tenant_id, slug);
DROP INDEX IF EXISTS apiome.idx_api_products_tenant_slug;

CREATE UNIQUE INDEX IF NOT EXISTS catalog_agents_tenant_slug_key ON apiome.catalog_agents (tenant_id, slug);
DROP INDEX IF EXISTS apiome.idx_catalog_agents_tenant_slug;

CREATE UNIQUE INDEX IF NOT EXISTS catalog_components_tenant_slug_key ON apiome.catalog_components (tenant_id, slug);
DROP INDEX IF EXISTS apiome.idx_catalog_components_tenant_slug;

CREATE UNIQUE INDEX IF NOT EXISTS catalog_models_tenant_slug_key ON apiome.catalog_models (tenant_id, slug);
DROP INDEX IF EXISTS apiome.idx_catalog_models_tenant_slug;

CREATE UNIQUE INDEX IF NOT EXISTS teams_tenant_slug_key ON apiome.teams (tenant_id, slug);
DROP INDEX IF EXISTS apiome.idx_teams_tenant_slug;

CREATE UNIQUE INDEX IF NOT EXISTS verification_schedule_tenant_slug_key
    ON apiome.verification_schedule (tenant_id, lower(slug)) WHERE contract_id IS NULL;
DROP INDEX IF EXISTS apiome.idx_verification_schedule_slug;

CREATE UNIQUE INDEX IF NOT EXISTS verification_target_tenant_slug_key ON apiome.verification_target (tenant_id, slug);
DROP INDEX IF EXISTS apiome.idx_verification_target_tenant_slug_live;

CREATE UNIQUE INDEX IF NOT EXISTS catalog_connectors_tenant_name_key
    ON apiome.catalog_connectors (tenant_id, lower(name));
DROP INDEX IF EXISTS apiome.uq_catalog_connectors_tenant_name_live;

CREATE UNIQUE INDEX IF NOT EXISTS operational_components_tenant_kind_name_key
    ON apiome.operational_components (tenant_id, kind, name);
DROP INDEX IF EXISTS apiome.uq_operational_components_live_name;

CREATE UNIQUE INDEX IF NOT EXISTS workspace_custom_actions_tenant_name_key
    ON apiome.workspace_custom_actions (tenant_id, lower(name));
DROP INDEX IF EXISTS apiome.uq_workspace_custom_actions_tenant_name;

COMMENT ON COLUMN apiome.contract.slug IS
    'Stable handle (lowercase, hyphenated); unique per tenant, deleted contracts included; never renamed';
COMMENT ON COLUMN apiome.verification_target.slug IS
    'Stable handle used from CLI/CI (lowercase kebab); unique per tenant, retired targets included';
COMMENT ON COLUMN apiome.teams.slug IS
    'Stable handle (lowercase, hyphenated) unique in the tenant, deleted teams included; not editable';
COMMENT ON COLUMN apiome.teams.deleted_at IS
    'Soft-delete stamp; deleted teams are hidden from reads and keep their slug reserved';
COMMENT ON COLUMN apiome.workspace_custom_actions.deleted_at IS
    'Soft delete timestamp — NULL means live. A deleted action keeps its name reserved.';
