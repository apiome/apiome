/**
 * OPS-1.17 (#8190), migration V524: the alert rules' periods, how far they were worked out, and incidents.
 *
 * Two layers:
 *   1. Structural promises of the migration.
 *   2. Behaviour, on a migrated database: one open period a rule, one row of progress, times in
 *      order, and lines no longer than 200 characters.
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
const MIGRATION = "V524__ops_incidents_8190.sql";
const SCHEMA_TEST_URL = process.env.APIOME_DB_SCHEMA_TEST_URL?.trim() ?? "";

describe("V524: alert rules and incidents", () => {
  let code = "";
  beforeAll(async () => {
    const sql = await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8");
    code = sql.replace(/--[^\n]*/g, "").replace(/\s+/g, " ").toLowerCase();
  });

  it("follows V523 in order", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files.indexOf(MIGRATION)).toBe(files.indexOf("V523__metrics_role_8175.sql") + 1);
  });

  it("creates the three tables, and no rule or incident", () => {
    for (const table of ["ops_rule_period", "ops_rule_evaluation", "ops_incident"]) {
      expect(code).toContain(`create table if not exists apiome.${table}`);
    }
    expect(code).not.toContain("insert into");
  });
});

describe.skipIf(!SCHEMA_TEST_URL)("V524 on a migrated database", () => {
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
    await client.query(
      "DELETE FROM apiome.ops_rule_period; DELETE FROM apiome.ops_rule_evaluation; DELETE FROM apiome.ops_incident",
    );
  });
  afterEach(async () => {
    await client.query("ROLLBACK");
  });

  const period = (rule: string, ended: string | null) =>
    client.query(
      "INSERT INTO apiome.ops_rule_period (rule, state, started_at, ended_at) " +
        "VALUES ($1, 'off_target', '2027-01-02T10:00Z', $2)",
      [rule, ended],
    );

  it("keeps one open period a rule", async () => {
    await period("no_worker", "2027-01-02T10:05Z");
    await period("no_worker", null);
    await period("job_waiting", null);
    await expect(period("no_worker", null)).rejects.toMatchObject({ code: "23505" });
  });

  it("refuses a period that ends before it starts", async () => {
    await expect(period("no_worker", "2027-01-02T09:00Z")).rejects.toMatchObject({ code: "23514" });
  });

  it("holds one row of progress", async () => {
    const progress = () =>
      client.query("INSERT INTO apiome.ops_rule_evaluation (evaluated_from, evaluated_until) VALUES (now(), now())");
    await progress();
    await expect(progress()).rejects.toMatchObject({ code: "23505" });
  });

  it("refuses a line over 200 characters", async () => {
    const incident = (saw: string) =>
      client.query(
        "INSERT INTO apiome.ops_incident (started_at, noticed_at, rules, saw) VALUES (now(), now(), '{no_worker}', $1)",
        [saw],
      );
    await incident("x".repeat(200));
    await expect(incident("x".repeat(201))).rejects.toMatchObject({ code: "23514" });
  });
});
