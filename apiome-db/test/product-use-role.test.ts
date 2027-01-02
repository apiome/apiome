/**
 * OPS-1.16 (#8189), migration V525: the role the hourly product-use counts are read with.
 *
 * Here: what the script promises and, on a database migrated to the current head
 * (`APIOME_DB_SCHEMA_TEST_URL`; skipped without it), exactly which columns the role may read.
 * `apiome-rest/tests/test_product_use_db.py` runs the counts themselves as the role.
 *
 * V526 (OPS-1.24, #8199) lets the role read one more table, `workspace_activity_day`: its grant is held to
 * the same rules here.
 */

import fs from "node:fs";

import pg from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

const SQL = fs.readFileSync(new URL("../scripts/V525__product_use_role_8189.sql", import.meta.url), "utf8");
const LATER_SQL = fs.readFileSync(new URL("../scripts/V526__workspace_activity_day_8199.sql", import.meta.url), "utf8");
/** The statements of later scripts that grant this role something. */
const LATER_GRANTS = (LATER_SQL.replace(/--[^\n]*/g, "").match(/GRANT [^;]* TO apiome_product_use;/g) ?? []).join("\n");
const CODE = SQL.replace(/--[^\n]*/g, "");
const SCHEMA_TEST_URL = process.env.APIOME_DB_SCHEMA_TEST_URL?.trim() ?? "";
const ROLE = "apiome_product_use";

/** The grants the script names, as `table.column`, sorted. */
function granted(code = `${CODE}\n${LATER_GRANTS}`): string[] {
  const found = [...code.matchAll(/GRANT SELECT \(([^)]+)\)\s+ON apiome\.([a-z_]+) TO apiome_product_use;/g)];
  return found.flatMap(([, columns, table]) => columns.split(",").map((column) => `${table}.${column.trim()}`)).sort();
}

describe("V525: the script", () => {
  it("creates the role without a password or the right to sign in", () => {
    expect(CODE).toMatch(/CREATE ROLE apiome_product_use NOLOGIN/);
    expect(CODE).not.toMatch(/password|\bLOGIN\b/i);
  });

  it("grants reading, column by column, and nothing else", () => {
    const onTables = [...CODE.matchAll(/GRANT ([^;]*) ON (?!SCHEMA)[^;]*;/g)].map((match) => match[1].trim());
    expect(onTables.length).toBeGreaterThan(10);
    for (const right of onTables) expect(right).toMatch(/^SELECT \(/);
    expect(granted(LATER_GRANTS)).toEqual(
      ["action", "day", "tenant_id", "times"].map((column) => `workspace_activity_day.${column}`),
    );
    expect(CODE).not.toMatch(/ALTER DEFAULT PRIVILEGES|pg_read_all_data/i);
  });

  it("names no column that holds a name, an address, a key or a document", () => {
    const columns = granted().filter((column) => column !== "licenses.name");
    for (const column of columns) {
      expect(column).not.toMatch(/\.(name|email|password|description|title|key_hash|prefix|label|.*document.*)$/);
    }
  });
});

describe.skipIf(!SCHEMA_TEST_URL)("V525 on a migrated database", () => {
  let client: pg.Client;

  beforeAll(async () => {
    client = new pg.Client({ connectionString: SCHEMA_TEST_URL });
    await client.connect();
    await client.query("BEGIN");
    // The role migrations' tests rewrite the grants of the same tables: one at a time.
    await client.query("SELECT pg_advisory_xact_lock(hashtext('apiome role grants'))");
  });

  afterAll(async () => {
    await client.query("ROLLBACK");
    await client.end();
  });

  /** Every column of the schema the role may read, as `table.column`, sorted. */
  async function readable(): Promise<string[]> {
    const { rows } = await client.query(
      `SELECT c.relname || '.' || a.attname AS name
         FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
        WHERE c.relnamespace = 'apiome'::regnamespace AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
          AND has_column_privilege($1, c.oid, a.attnum, 'SELECT')`,
      [ROLE],
    );
    return rows.map((row) => row.name as string).sort();
  }

  it("lets the role read the columns the script names, and no other", async () => {
    expect(await readable()).toEqual(granted());
  });

  it("lets the role write nothing", async () => {
    const { rows } = await client.query(
      `SELECT count(*)::int AS n FROM pg_class c
        WHERE c.relnamespace = 'apiome'::regnamespace AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
          AND (has_table_privilege($1, c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE')
               OR has_any_column_privilege($1, c.oid, 'INSERT, UPDATE'))`,
      [ROLE],
    );
    expect(rows[0].n).toBe(0);
  });

  it("gives the role no attribute and no other role, and lets the one that migrated take it on", async () => {
    const { rows } = await client.query(
      `SELECT rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls OR rolcanlogin AS elevated,
              (SELECT count(*)::int FROM pg_auth_members m WHERE m.member = r.oid) AS member_of,
              pg_has_role(current_user, r.oid, 'MEMBER') AS can_take_on
         FROM pg_roles r WHERE rolname = $1`,
      [ROLE],
    );
    expect(rows[0]).toEqual({ elevated: false, member_of: 0, can_take_on: true });
  });

  it("can be run again, and takes back any other grant", async () => {
    await client.query("SAVEPOINT again");
    await client.query(`GRANT SELECT ON apiome.users TO ${ROLE}`);
    await client.query(SQL);
    // V525 takes back everything first, also what a later script granted.
    expect(await readable()).toEqual(granted(CODE));
    await client.query(LATER_GRANTS);
    expect(await readable()).toEqual(granted());
    await client.query("ROLLBACK TO SAVEPOINT again");
  });
});
