/**
 * REL-8 (#8096), migration V510: the read-only role Browse signs in as.
 *
 * That every Browse statement works as the role is tested beside the statements, in
 * apiome-browse/lib/__tests__/readOnlyRole.db.test.ts. Here: what the script promises, and, on a
 * database migrated to the current head (`APIOME_DB_SCHEMA_TEST_URL`; skipped without it), that it
 * can be run again where the role exists.
 */

import fs from "node:fs";

import pg from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

const SQL = fs.readFileSync(new URL("../scripts/V510__browse_read_only_role_8096.sql", import.meta.url), "utf8");
const CODE = SQL.replace(/--[^\n]*/g, "");
const SCHEMA_TEST_URL = process.env.APIOME_DB_SCHEMA_TEST_URL?.trim() ?? "";

describe("V510: the script", () => {
  it("creates the role without a password or the right to sign in", () => {
    expect(CODE).toMatch(/CREATE ROLE apiome_browse_ro NOLOGIN;/);
    expect(CODE).not.toMatch(/password/i);
  });

  it("grants only USAGE on the schema and SELECT, and nothing on future tables", () => {
    const grants = [...CODE.matchAll(/\bGRANT\s+(\w+)/g)].map((m) => m[1]);
    expect(new Set(grants)).toEqual(new Set(["USAGE", "SELECT"]));
    expect(CODE).not.toMatch(/GRANT[^;]*\bON ALL\b|ALTER DEFAULT PRIVILEGES/i);
  });
});

describe.skipIf(!SCHEMA_TEST_URL)("V510 on a migrated database", () => {
  let client: pg.Client;

  /** Every table and column grant the role holds, as sorted text. */
  async function grants(): Promise<string[]> {
    const { rows } = await client.query(
      `SELECT c.relname || '.' || coalesce(a.attname, '*') || ':' || x.privilege_type AS g
         FROM pg_class c
        CROSS JOIN LATERAL (
          SELECT NULL AS attname, c.relacl AS acl
          UNION ALL
          SELECT attname, attacl FROM pg_attribute WHERE attrelid = c.oid AND attnum > 0
        ) a
        CROSS JOIN LATERAL aclexplode(a.acl) x
        WHERE c.relnamespace = 'apiome'::regnamespace AND x.grantee = 'apiome_browse_ro'::regrole
        ORDER BY 1`,
    );
    return rows.map((r) => r.g);
  }

  beforeAll(async () => {
    client = new pg.Client({ connectionString: SCHEMA_TEST_URL });
    await client.connect();
    await client.query("BEGIN");
    // The two role migrations' tests rewrite the grants of the same tables: one at a time.
    await client.query("SELECT pg_advisory_xact_lock(hashtext('apiome role grants'))");
  });

  afterAll(async () => {
    await client.query("ROLLBACK");
    await client.end();
  });

  it("can be run again where the role exists, and takes back any other grant", async () => {
    const before = await grants();
    expect(before.length).toBeGreaterThan(100);
    expect(before.every((g) => g.endsWith(":SELECT"))).toBe(true);
    await client.query("GRANT SELECT, INSERT ON apiome.api_keys TO apiome_browse_ro");
    await client.query("GRANT UPDATE (name) ON apiome.tenants TO apiome_browse_ro");
    expect(await grants()).not.toEqual(before);
    await client.query(SQL);
    expect(await grants()).toEqual(before);
  });

  it("leaves the role without attributes, memberships or grants beyond the schema's tables", async () => {
    const { rows } = await client.query(
      `SELECT rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls AS elevated,
              EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.member = r.oid) AS member,
              has_schema_privilege(r.oid, 'apiome', 'CREATE') AS can_create,
              has_table_privilege(r.oid, 'apiome.api_keys', 'SELECT') AS reads_api_keys
         FROM pg_roles r WHERE rolname = 'apiome_browse_ro'`,
    );
    expect(rows).toEqual([{ elevated: false, member: false, can_create: false, reads_api_keys: false }]);
  });
});
