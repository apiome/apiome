/**
 * REL-17 (#8107), migration V517: the roles apiome-mcp and apiome-mock sign in as.
 *
 * That every statement of a service works as its role is tested beside the statements, in
 * tests/test_database_role_db.py of apiome-mcp and of apiome-mock. Here: what the script promises,
 * and, on a database migrated to the current head (`APIOME_DB_SCHEMA_TEST_URL`; skipped without it),
 * that it can be run again where the roles exist.
 */

import fs from "node:fs";

import pg from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

const SQL = fs.readFileSync(new URL("../scripts/V517__mcp_and_mock_database_roles_8107.sql", import.meta.url), "utf8");
const CODE = SQL.replace(/--[^\n]*/g, "");
/** What later scripts grant the two roles: V526 (#8199) lets apiome_mcp count questions by workspace and day. */
const LATER_GRANTS = (
  fs
    .readFileSync(new URL("../scripts/V526__workspace_activity_day_8199.sql", import.meta.url), "utf8")
    .replace(/--[^\n]*/g, "")
    .match(/GRANT [^;]* TO apiome_(mcp|mock);/g) ?? []
).join("\n");
const SCHEMA_TEST_URL = process.env.APIOME_DB_SCHEMA_TEST_URL?.trim() ?? "";
const ROLES = ["apiome_mcp", "apiome_mock"];

describe("V517: the script", () => {
  it("creates the roles without a password or the right to sign in", () => {
    expect(CODE).toMatch(/CREATE ROLE %I NOLOGIN/);
    expect(CODE).not.toMatch(/password/i);
  });

  it("grants no more than reading and writing rows, and nothing on future tables", () => {
    expect(CODE).not.toMatch(/GRANT[^;]*\bON ALL\b|ALTER DEFAULT PRIVILEGES|GRANT ALL|WITH GRANT OPTION|\bTRUNCATE\b/i);
  });
});

describe.skipIf(!SCHEMA_TEST_URL)("V517 on a migrated database", () => {
  let client: pg.Client;

  /** Every table and column grant the two roles hold, as sorted text. */
  async function grants(): Promise<string[]> {
    const { rows } = await client.query(
      `SELECT x.grantee::regrole || ' ' || c.relname || '.' || coalesce(a.attname, '*') || ':' || x.privilege_type AS g
         FROM pg_class c
        CROSS JOIN LATERAL (
          SELECT NULL AS attname, c.relacl AS acl
          UNION ALL
          SELECT attname, attacl FROM pg_attribute WHERE attrelid = c.oid AND attnum > 0
        ) a
        CROSS JOIN LATERAL aclexplode(a.acl) x
        WHERE c.relnamespace = 'apiome'::regnamespace AND x.grantee::regrole::text = ANY($1)
        ORDER BY 1`,
      [ROLES],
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

  it("can be run again where the roles exist, and takes back any other grant", async () => {
    const before = await grants();
    expect(before.length).toBeGreaterThan(200);
    await client.query("GRANT SELECT ON apiome.users TO apiome_mcp");
    await client.query("GRANT DELETE ON apiome.versions TO apiome_mock");
    expect(await grants()).not.toEqual(before);
    await client.query(SQL);
    // V517 takes back everything first, also what a later script granted.
    expect(LATER_GRANTS).toBe("GRANT SELECT, INSERT, UPDATE (times) ON apiome.workspace_activity_day TO apiome_mcp;");
    expect(await grants()).not.toEqual(before);
    await client.query(LATER_GRANTS);
    expect(await grants()).toEqual(before);
  });

  it("leaves the roles without attributes, memberships or tables, and with a statement time limit", async () => {
    const { rows } = await client.query(
      `SELECT rolname,
              rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls AS elevated,
              EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.member = r.oid) AS member,
              EXISTS (SELECT 1 FROM pg_class c WHERE c.relowner = r.oid) AS owner,
              has_schema_privilege(r.oid, 'apiome', 'CREATE') AS can_create,
              rolconfig
         FROM pg_roles r WHERE rolname = ANY($1) ORDER BY 1`,
      [ROLES],
    );
    const plain = { elevated: false, member: false, owner: false, can_create: false };
    expect(rows).toEqual(ROLES.map((rolname) => ({ rolname, ...plain, rolconfig: ["statement_timeout=30s"] })));
  });
});
