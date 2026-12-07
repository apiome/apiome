/**
 * RCB-2 (#7581), migration V492: a disabled tenant leaves the public-catalog summary.
 *
 * Two layers:
 *   1. Structural promises of the migration (order, the refresh gate, the tenant trigger, backfill).
 *   2. Behaviour, on a migrated database: disabling a tenant removes its projects'
 *      `apiome.browse_public_projects` rows; enabling it again restores them; a refresh never
 *      writes a row for a project of a disabled tenant.
 *
 * Layer 2 needs `APIOME_DB_SCHEMA_TEST_URL` pointing at a database migrated to the current head;
 * without it the block is skipped. Each test runs in a transaction that is rolled back. Locally:
 *
 *     createdb apiome_t && node dist/cli.js migrate --database-url postgresql://localhost/apiome_t
 *     APIOME_DB_SCHEMA_TEST_URL=postgresql://localhost/apiome_t yarn vitest run test/browse-disabled-tenants.test.ts
 */

import fs from "node:fs/promises";
import path from "node:path";

import pg from "pg";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V492__browse_disabled_tenants_7581.sql";
const PREVIOUS = "V491__mcp_catalog_mocks_permissions_7526.sql";
const SCHEMA_TEST_URL = process.env.APIOME_DB_SCHEMA_TEST_URL?.trim() ?? "";

/** A migration's SQL with `--` comments stripped and whitespace collapsed, lower-cased. */
async function codeOf(file: string): Promise<string> {
  const sql = await fs.readFile(path.join(SCRIPTS_DIR, file), "utf8");
  return sql
    .split("\n")
    .map((line) => line.split("--")[0])
    .join("\n")
    .replace(/\s+/g, " ")
    .toLowerCase();
}

describe("V492: a disabled tenant leaves the public-catalog summary", () => {
  let code = "";
  beforeAll(async () => {
    code = await codeOf(MIGRATION);
  });

  it("follows V491 in order", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files.indexOf(MIGRATION)).toBe(files.indexOf(PREVIOUS) + 1);
  });

  it("gates the refresh on the tenant being enabled as well as not deleted", () => {
    expect(code).toContain("create or replace function apiome.refresh_browse_public_projects(p_project_ids uuid[])");
    expect(code).toContain(
      "join apiome.tenants t on t.id = p.tenant_id and t.deleted_at is null and t.enabled is true",
    );
    // The rest of V431's statement is kept: the same version gates and the same latest order.
    expect(code).toContain("v.published = true and v.visibility = 'public' and v.deleted_at is null");
    expect(code).toContain("order by l.published_at desc nulls last, l.created_at desc, l.id desc limit 1");
    expect(code).toContain("for no key update");
  });

  it("keeps the rest of V431's refresh statement unchanged", async () => {
    const v431 = await codeOf("V431__browse_public_projects_7210.sql");
    const body = (sql: string) =>
      sql.slice(
        sql.indexOf("create or replace function apiome.refresh_browse_public_projects"),
        sql.indexOf("comment on function apiome.refresh_browse_public_projects"),
      );
    expect(body(code)).toBe(body(v431).replace("and t.deleted_at is null", "and t.deleted_at is null and t.enabled is true"));
  });

  it("fires the tenant trigger when enabled changes", () => {
    expect(code).toContain(
      "create trigger trg_tenants_browse_public after update of deleted_at, enabled on apiome.tenants for each row when (old.deleted_at is distinct from new.deleted_at or old.enabled is distinct from new.enabled)",
    );
  });

  it("backfills only the summarized projects of disabled tenants", () => {
    expect(code).toContain(
      "select apiome.refresh_browse_public_projects(array( select b.project_id from apiome.browse_public_projects b join apiome.tenants t on t.id = b.tenant_id where t.enabled is not true))",
    );
  });

  it("does not write versions, so no content stamp moves", () => {
    expect(code).not.toContain("update apiome.versions");
  });
});

describe.skipIf(!SCHEMA_TEST_URL)("V492 on a migrated database", () => {
  let client: pg.Client;
  let userId = "";
  let tenantId = "";

  beforeAll(async () => {
    client = new pg.Client({ connectionString: SCHEMA_TEST_URL });
    await client.connect();
  });
  afterAll(async () => {
    await client.end();
  });

  beforeEach(async () => {
    await client.query("BEGIN");
    const tag = Math.random().toString(36).slice(2, 10);
    userId = (
      await client.query(
        "INSERT INTO apiome.users (name, email, password) VALUES ('Disabled', $1, 'x') RETURNING id",
        [`disabled-${tag}@apiome.local`],
      )
    ).rows[0].id;
    tenantId = (
      await client.query("INSERT INTO apiome.tenants (name, slug) VALUES ('Disabled', $1) RETURNING id", [
        `disabled-${tag}`,
      ])
    ).rows[0].id;
  });
  afterEach(async () => {
    await client.query("ROLLBACK");
  });

  /** A project of the test tenant with one published public version. Returns the project id. */
  async function addPublicProject(name: string): Promise<string> {
    const projectId = (
      await client.query(
        "INSERT INTO apiome.projects (tenant_id, creator_id, name, slug) VALUES ($1, $2, $3, $4) RETURNING id",
        [tenantId, userId, name, `${name.toLowerCase()}-${Math.random().toString(36).slice(2, 8)}`],
      )
    ).rows[0].id;
    await client.query(
      `INSERT INTO apiome.versions (project_id, creator_id, version_id, published, visibility, published_at)
       VALUES ($1, $2, '1.0.0', true, 'public', now())`,
      [projectId, userId],
    );
    return projectId;
  }

  async function hasRow(projectId: string): Promise<boolean> {
    const res = await client.query("SELECT 1 FROM apiome.browse_public_projects WHERE project_id = $1", [projectId]);
    return res.rowCount === 1;
  }

  async function setEnabled(enabled: boolean): Promise<void> {
    await client.query("UPDATE apiome.tenants SET enabled = $2 WHERE id = $1", [tenantId, enabled]);
  }

  it("removes every project of a tenant when it is disabled, and restores them when it is enabled", async () => {
    const payments = await addPublicProject("Payments");
    const billing = await addPublicProject("Billing");
    expect(await hasRow(payments)).toBe(true);
    expect(await hasRow(billing)).toBe(true);

    await setEnabled(false);
    expect(await hasRow(payments)).toBe(false);
    expect(await hasRow(billing)).toBe(false);

    await setEnabled(true);
    expect(await hasRow(payments)).toBe(true);
    expect(await hasRow(billing)).toBe(true);
  });

  it("writes no row when a disabled tenant publishes", async () => {
    await setEnabled(false);
    const payments = await addPublicProject("Payments");
    expect(await hasRow(payments)).toBe(false);
    // An explicit refresh (the documented repair) agrees.
    await client.query("SELECT apiome.refresh_browse_public_projects(ARRAY[$1::uuid])", [payments]);
    expect(await hasRow(payments)).toBe(false);
  });

  it("keeps a disabled tenant out after a restore from soft delete", async () => {
    const payments = await addPublicProject("Payments");
    await client.query("UPDATE apiome.tenants SET deleted_at = now(), enabled = false WHERE id = $1", [tenantId]);
    expect(await hasRow(payments)).toBe(false);
    await client.query("UPDATE apiome.tenants SET deleted_at = NULL WHERE id = $1", [tenantId]);
    expect(await hasRow(payments)).toBe(false);
  });
});
