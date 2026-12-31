/**
 * OPS-1.26 (#8383), migration V521: the monitor site's sign-out list.
 *
 * Two layers:
 *   1. Structural promises of the migration (order, the table, the expiry index).
 *   2. Behaviour, on a migrated database: a jti is stored once, the clean-up by expiry keeps
 *      unexpired rows, and a row needs an expiry.
 *
 * Layer 2 needs `APIOME_DB_SCHEMA_TEST_URL` pointing at a database migrated to the current head;
 * without it the block is skipped. Each test runs in a transaction that is rolled back.
 */

import fs from "node:fs/promises";
import path from "node:path";

import pg from "pg";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V521__monitor_session_revocations_8383.sql";
const PREVIOUS = "V520__agent_access_read_only_8129.sql";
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

describe("V521: the monitor site's sign-out list", () => {
  let code = "";
  beforeAll(async () => {
    code = await codeOf(MIGRATION);
  });

  it("follows V520 in order", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files.indexOf(MIGRATION)).toBe(files.indexOf(PREVIOUS) + 1);
  });

  it("creates the table keyed by jti with a required expiry", () => {
    expect(code).toContain("create table if not exists apiome.monitor_session_revocations");
    expect(code).toContain("jti uuid primary key");
    expect(code).toContain("expires_at timestamptz not null");
  });

  it("indexes the expiry the clean-up deletes by", () => {
    expect(code).toContain("on apiome.monitor_session_revocations (expires_at)");
  });
});

describe.skipIf(!SCHEMA_TEST_URL)("V521 on a migrated database", () => {
  let client: pg.Client;

  beforeAll(async () => {
    client = new pg.Client({ connectionString: SCHEMA_TEST_URL });
    await client.connect();
  });

  afterAll(async () => {
    await client?.end();
  });

  beforeEach(async () => {
    await client.query("BEGIN");
  });

  afterEach(async () => {
    await client.query("ROLLBACK");
  });

  it("stores a jti once; a second sign-out of the same session is a no-op", async () => {
    const jti = "6f1c1f2e-0d7a-4b8e-9a51-3f4c2b1d0e9a";
    const insert = `INSERT INTO apiome.monitor_session_revocations (jti, expires_at)
                    VALUES ($1, now() + interval '1 hour') ON CONFLICT (jti) DO NOTHING`;
    await client.query(insert, [jti]);
    await client.query(insert, [jti]);
    const { rows } = await client.query(
      "SELECT count(*)::int AS n FROM apiome.monitor_session_revocations WHERE jti = $1",
      [jti],
    );
    expect(rows[0].n).toBe(1);
  });

  it("the clean-up removes expired rows and keeps live ones", async () => {
    await client.query(
      `INSERT INTO apiome.monitor_session_revocations (jti, expires_at) VALUES
         ('00000000-0000-4000-8000-000000000001', now() - interval '1 minute'),
         ('00000000-0000-4000-8000-000000000002', now() + interval '1 hour')`,
    );
    await client.query("DELETE FROM apiome.monitor_session_revocations WHERE expires_at < now()");
    const { rows } = await client.query(
      `SELECT jti::text FROM apiome.monitor_session_revocations
        WHERE jti IN ('00000000-0000-4000-8000-000000000001', '00000000-0000-4000-8000-000000000002')`,
    );
    expect(rows.map((r) => r.jti)).toEqual(["00000000-0000-4000-8000-000000000002"]);
  });

  it("refuses a row without an expiry", async () => {
    await expect(
      client.query(
        "INSERT INTO apiome.monitor_session_revocations (jti) VALUES ('00000000-0000-4000-8000-000000000003')",
      ),
    ).rejects.toThrow(/null value/);
  });
});
