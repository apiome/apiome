/**
 * RDC-3 (#7880), migration V495: drop eight tables no package reads or writes.
 *
 * Two layers:
 *   1. Structural promises of the migration (order, which tables go, which stay, no CASCADE).
 *   2. Behaviour, on a database of its own migrated to V494, filled, then migrated on: rows
 *      somebody made end up in `apiome.retired_7880`, seeded rows do not, and a database with
 *      nothing to keep is left without the archive table.
 *
 * Layer 2 needs `APIOME_DB_SCHEMA_TEST_URL` (it creates scratch databases on that server);
 * without it the block is skipped.
 */

import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import type pg from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";
import {
  createScratchDatabase,
  runCliJson,
  SCHEMA_TEST_URL,
  withDatabase,
  type ScratchDatabase,
} from "./support/scratch-database.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V495__drop_unused_tables_7880.sql";
const PREVIOUS = "V494__admin_session_revocations_7812.sql";

/** The limit of the database hooks: a busy runner took more than vitest's default 10 s. */
const HOOK_TIMEOUT_MS = 120_000;

/** The tables V495 removes, children before parents. */
const DROPPED = [
  "group_classes",
  "groups",
  "class_template_dependencies",
  "class_templates",
  "canvas_layout_revisions",
  "migration_plan_rules",
  "migration_plans",
  "migration_rule_templates",
];

describe("V495: drop unused tables", () => {
  let code = "";
  beforeAll(async () => {
    const sql = await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8");
    code = sql
      .split("\n")
      .map((line) => line.split("--")[0])
      .join("\n")
      .replace(/\s+/g, " ")
      .toLowerCase();
  });

  it("follows V494 in order", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files.indexOf(MIGRATION)).toBe(files.indexOf(PREVIOUS) + 1);
  });

  it("sets its own search path", () => {
    expect(code).toContain("set search_path to apiome, public");
  });

  it("drops exactly the eight tables, children first, besides its own empty archive", () => {
    const drops = [...code.matchAll(/drop table apiome\.([a-z0-9_]+)/g)].map((m) => m[1]);
    expect(drops).toEqual([...DROPPED, "retired_7880"]);
  });

  it("never cascades, so an unexpected dependant fails the migration", () => {
    expect(code).not.toContain("cascade");
  });

  it("copies from every dropped table before the first drop", () => {
    const firstDrop = code.indexOf("drop table");
    for (const table of DROPPED) {
      const copy = code.indexOf(`select '${table}', to_jsonb(`);
      expect(copy, table).toBeGreaterThan(-1);
      expect(copy, table).toBeLessThan(firstDrop);
    }
  });
});

/**
 * A scratch database migrated to V494, the schema as it was before this change.
 *
 * @param label - names the database.
 * @param scriptsDir - a directory holding the scripts up to V494.
 * @returns the database.
 */
async function databaseBeforeDrop(label: string, scriptsDir: string): Promise<ScratchDatabase> {
  const database = await createScratchDatabase(SCHEMA_TEST_URL, label);
  await runCliJson(["migrate", "--scripts-dir", scriptsDir, "--database-url", database.url]);
  return database;
}

/**
 * Insert one row and return its id.
 *
 * @param client - open connection.
 * @param table - table in the `apiome` schema.
 * @param row - column name to value.
 * @returns the new row's `id`.
 */
async function insert(client: pg.Client, table: string, row: Record<string, unknown>): Promise<string> {
  const columns = Object.keys(row);
  const { rows } = await client.query(
    `INSERT INTO apiome.${table} (${columns.join(", ")})
     VALUES (${columns.map((_, i) => `$${i + 1}`).join(", ")}) RETURNING id::text AS id`,
    Object.values(row),
  );
  return rows[0].id as string;
}

/**
 * Which of `tables` exist in the `apiome` schema.
 *
 * @param client - open connection.
 * @param tables - table names.
 * @returns those that exist, in the order given.
 */
async function existing(client: pg.Client, tables: string[]): Promise<string[]> {
  const { rows } = await client.query(
    "SELECT t FROM unnest($1::text[]) WITH ORDINALITY u(t, n) WHERE to_regclass('apiome.' || t) IS NOT NULL ORDER BY n",
    [tables],
  );
  return rows.map((r) => r.t as string);
}

describe.skipIf(!SCHEMA_TEST_URL)("V495 on a database", () => {
  let scriptsBefore = "";
  const databases: ScratchDatabase[] = [];

  // Copying the ~500 scripts before V495 and dropping the scratch databases each passed vitest's
  // default 10 s hook limit on a busy runner (REL-7, #8094), so both hooks get HOOK_TIMEOUT_MS.
  beforeAll(async () => {
    scriptsBefore = await fs.mkdtemp(path.join(os.tmpdir(), "apiome-v494-"));
    const files = await listMigrationFiles(SCRIPTS_DIR);
    for (const file of files.slice(0, files.indexOf(MIGRATION))) {
      await fs.copyFile(path.join(SCRIPTS_DIR, file), path.join(scriptsBefore, file));
    }
  }, HOOK_TIMEOUT_MS);

  afterAll(async () => {
    for (const database of databases) await database.drop();
    if (scriptsBefore) await fs.rm(scriptsBefore, { recursive: true, force: true });
  }, HOOK_TIMEOUT_MS);

  it("leaves no tables behind where there is nothing to keep", async () => {
    const database = await databaseBeforeDrop("drop_empty", scriptsBefore);
    databases.push(database);
    await runCliJson(["migrate", "--database-url", database.url]);

    await withDatabase(database.url, async (client) => {
      expect(await existing(client, [...DROPPED, "retired_7880"])).toEqual([]);
      expect(await existing(client, ["property_templates", "canvas_layouts"])).toEqual([
        "property_templates",
        "canvas_layouts",
      ]);
      const { rows } = await client.query("SELECT to_regproc('apiome.update_groups_updated_at') AS f");
      expect(rows[0].f).toBeNull();
    });
  }, 240_000);

  it("archives the rows somebody made, and only those", async () => {
    const database = await databaseBeforeDrop("drop_rows", scriptsBefore);
    databases.push(database);

    await withDatabase(database.url, async (client) => {
      const tenant = await insert(client, "tenants", { name: "Acme", slug: "acme-7880" });
      const user = await insert(client, "users", { name: "Ada", email: "ada@7880.invalid", password: "x" });
      const project = await insert(client, "projects", {
        tenant_id: tenant,
        creator_id: user,
        name: "Orders",
        slug: "orders",
      });
      const version = { project_id: project, creator_id: user };
      const from = await insert(client, "versions", { ...version, version_id: "1.0.0" });
      const to = await insert(client, "versions", { ...version, version_id: "2.0.0" });
      const klass = await insert(client, "classes", { version_id: from, name: "Order", schema: "{}" });
      const group = await insert(client, "groups", { version_id: from, name: "Billing" });
      await insert(client, "group_classes", { group_id: group, class_id: klass });
      const layout = await insert(client, "canvas_layouts", { version_id: from });
      await insert(client, "canvas_layout_revisions", { canvas_layout_id: layout, revision: 1 });
      const plan = await insert(client, "migration_plans", {
        project_id: project,
        from_version_id: from,
        to_version_id: to,
      });
      await insert(client, "migration_plan_rules", {
        migration_plan_id: plan,
        class_name: "Order",
        source_property: "id",
        rule: "{}",
      });
      const own = await insert(client, "class_templates", {
        tenant_id: tenant,
        name: "Our invoice",
        category: "order",
        schema: "{}",
      });
      const seeded = await client.query(
        "SELECT id::text AS id FROM apiome.class_templates WHERE is_system ORDER BY name LIMIT 1",
      );
      await insert(client, "class_template_dependencies", {
        template_id: own,
        depends_on_template_id: seeded.rows[0].id,
        ref_path: "#/components/schemas/Address",
        property_name: "billTo",
      });
      await insert(client, "migration_rule_templates", {
        name: "Our rule",
        rule_type: "simple",
        rule_content: "value",
      });
      await client.query(
        "UPDATE apiome.migration_rule_templates SET rule_content = 'value.trim()', updated_at = now() WHERE name = 'Lowercase'",
      );
    });

    await runCliJson(["migrate", "--database-url", database.url]);

    await withDatabase(database.url, async (client) => {
      expect(await existing(client, DROPPED)).toEqual([]);
      const counts = await client.query(
        "SELECT source_table, count(*)::int AS n FROM apiome.retired_7880 GROUP BY 1",
      );
      expect(Object.fromEntries(counts.rows.map((r) => [r.source_table, r.n]))).toEqual({
        groups: 1,
        group_classes: 1,
        canvas_layout_revisions: 1,
        migration_plans: 1,
        migration_plan_rules: 1,
        class_templates: 1,
        class_template_dependencies: 1,
        migration_rule_templates: 2,
      });
      const names = await client.query(
        `SELECT row_data ->> 'name' AS name FROM apiome.retired_7880
          WHERE source_table IN ('groups', 'class_templates', 'migration_rule_templates') ORDER BY 1`,
      );
      expect(names.rows.map((r) => r.name)).toEqual(["Billing", "Lowercase", "Our invoice", "Our rule"]);
    });
  }, 240_000);
});
