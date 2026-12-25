/**
 * `migrate` refuses a populated database whose history records nothing (#7770).
 *
 * Without history every script is pending, and the first release of V001 began with
 * `DROP SCHEMA IF EXISTS apiome CASCADE` — so a moved or missing history table wiped every tenant.
 * The migrator now looks for any relation in `apiome` first and refuses (exit 2) unless
 * `--baseline <version>` says which scripts the schema already has.
 *
 * Two layers:
 * - A fake client (always runs) pins the decisions and the SQL sent.
 * - A real PostgreSQL run (needs `APIOME_DB_MIGRATE_TEST_URL` pointing at a THROWAWAY database; its
 *   `apiome` schema and history table are dropped) migrates a scratch schema, drops the history
 *   table, and checks that `migrate` refuses and the data survives. Locally:
 *
 *     createdb apiome_baseline
 *     APIOME_DB_MIGRATE_TEST_URL=postgresql://localhost/apiome_baseline \
 *       yarn vitest run test/migrate-baseline-guard.test.ts
 *     dropdb apiome_baseline
 */

import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import pg from "pg";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";

import { CliError } from "../src/errors.js";
import {
  applyPendingMigrations,
  compareVersions,
  computeChecksum,
  splitAtBaseline,
} from "../src/migrate.js";

const tempDirs: string[] = [];

/**
 * A throwaway scripts/ directory.
 *
 * @param scripts - Filename → SQL text.
 * @returns The directory path (removed after each test).
 */
async function scriptsDirWith(scripts: Record<string, string>): Promise<string> {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "apiome-db-baseline-"));
  tempDirs.push(dir);
  for (const [name, sql] of Object.entries(scripts)) await fs.writeFile(path.join(dir, name), sql);
  return dir;
}

afterEach(async () => {
  for (const dir of tempDirs.splice(0)) await fs.rm(dir, { recursive: true, force: true });
});

/** A script that, like the first release of V001, wipes the schema before building it. */
const DESTRUCTIVE_V1 =
  "DROP SCHEMA IF EXISTS apiome CASCADE;\nCREATE SCHEMA apiome;\n" +
  "CREATE TABLE apiome.tenants (id int PRIMARY KEY, name text NOT NULL);\n";
const V2 = "ALTER TABLE apiome.tenants ADD COLUMN slug text;\n";
const V3 = "CREATE TABLE apiome.projects (id int PRIMARY KEY);\n";

// ───────────────────────────── fake client ──────────────────────────────

type HistoryRow = { version: string; script: string; type: string; checksum: number; rank: number };

/**
 * Minimal stand-in for `pg.Client` that understands only the statements the migrator sends.
 * Script SQL is recorded in `ran`, not executed.
 */
class FakeClient {
  history: HistoryRow[] = [];
  /** Relation `relationName` returns, or null for an empty `apiome` schema. */
  relation: string | null;
  ran: string[] = [];

  constructor(opts: { relation: string | null; history?: HistoryRow[] }) {
    this.relation = opts.relation;
    this.history = opts.history ?? [];
  }

  async query(sql: string, params: unknown[] = []): Promise<{ rows: unknown[] }> {
    const text = sql.trim();
    if (
      /^(BEGIN|COMMIT|ROLLBACK|RESET ALL)$/.test(text) ||
      /^SET (LOCAL )?lock_timeout/.test(text) ||
      text.startsWith("CREATE SCHEMA IF NOT EXISTS") ||
      text.startsWith("CREATE UNIQUE INDEX IF NOT EXISTS") ||
      text.includes("pg_advisory_unlock") ||
      text.includes("indisvalid")
    ) {
      return { rows: [] };
    }
    if (text.includes("pg_try_advisory_lock")) return { rows: [{ locked: true }] };
    if (text.startsWith("SELECT version, description")) {
      return {
        rows: this.history.map((h) => ({
          version: h.version,
          description: "",
          script: h.script,
          checksum: h.checksum,
          success: true,
          installed_rank: h.rank,
        })),
      };
    }
    if (text.startsWith("SELECT c.relname")) {
      return { rows: this.relation === null ? [] : [{ relname: this.relation }] };
    }
    if (text.startsWith("SELECT max(installed_rank)")) {
      return { rows: [{ max: this.history.length === 0 ? null : Math.max(...this.history.map((h) => h.rank)) }] };
    }
    if (text.startsWith("INSERT INTO")) {
      const [rank, version, , script, checksum] = params as [number, string, string, string, number];
      const type = text.includes("'BASELINE'") ? "BASELINE" : "SQL";
      this.history.push({ rank, version, script, checksum, type });
      return { rows: [] };
    }
    this.ran.push(text);
    return { rows: [] };
  }
}

/** Run the migrator against a fake client. */
function apply(client: FakeClient, scriptsDir: string, extra: { dryRun?: boolean; baseline?: string } = {}) {
  return applyPendingMigrations(client as unknown as pg.Client, { scriptsDir, ...extra });
}

describe("migrate with no recorded history", () => {
  it("builds an empty schema from V001 as before", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": DESTRUCTIVE_V1, "V002__slug.sql": V2 });
    const client = new FakeClient({ relation: null });
    const result = await apply(client, dir);
    expect(result.applied).toEqual(["V001__init.sql", "V002__slug.sql"]);
    expect(result.baselined).toEqual([]);
    expect(client.history.map((h) => h.type)).toEqual(["SQL", "SQL"]);
  });

  it("refuses a populated schema with exit 2 and runs nothing", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": DESTRUCTIVE_V1 });
    const client = new FakeClient({ relation: "apiome.tenants" });
    const err = await apply(client, dir).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(CliError);
    expect(err).toMatchObject({ exitCode: 2, message: expect.stringContaining("apiome.tenants") });
    expect((err as CliError).hint).toContain("--baseline");
    expect(client.ran).toEqual([]);
    expect(client.history).toEqual([]);
  });

  it("refuses a dry run too, so the preview does not promise a rebuild", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": DESTRUCTIVE_V1 });
    const client = new FakeClient({ relation: "apiome.tenants" });
    await expect(apply(client, dir, { dryRun: true })).rejects.toMatchObject({ exitCode: 2 });
  });

  it("records scripts up to --baseline without running them, then runs the rest", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": DESTRUCTIVE_V1, "V002__slug.sql": V2, "V003__projects.sql": V3 });
    const client = new FakeClient({ relation: "apiome.tenants" });
    const result = await apply(client, dir, { baseline: "V002" });
    expect(result.baselined).toEqual(["V001__init.sql", "V002__slug.sql"]);
    expect(result.applied).toEqual(["V003__projects.sql"]);
    expect(client.ran).toEqual([V3.trim()]);
    expect(client.history).toEqual([
      { rank: 1, version: "001", script: "V001__init.sql", checksum: computeChecksum(DESTRUCTIVE_V1), type: "BASELINE" },
      { rank: 2, version: "002", script: "V002__slug.sql", checksum: computeChecksum(V2), type: "BASELINE" },
      { rank: 3, version: "003", script: "V003__projects.sql", checksum: computeChecksum(V3), type: "SQL" },
    ]);
  });

  it("previews a baseline on --dry-run without writing history", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": DESTRUCTIVE_V1, "V002__slug.sql": V2 });
    const client = new FakeClient({ relation: "apiome.tenants" });
    const result = await apply(client, dir, { baseline: "1", dryRun: true });
    expect(result).toMatchObject({ baselined: ["V001__init.sql"], applied: ["V002__slug.sql"], dryRun: true });
    expect(client.history).toEqual([]);
    expect(client.ran).toEqual([]);
  });

  it("refuses --baseline on an empty schema", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": DESTRUCTIVE_V1 });
    await expect(apply(new FakeClient({ relation: null }), dir, { baseline: "1" })).rejects.toMatchObject({
      exitCode: 2,
      message: expect.stringContaining("empty"),
    });
  });
});

describe("migrate with recorded history", () => {
  it("applies pending scripts without looking at the schema", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": DESTRUCTIVE_V1, "V002__slug.sql": V2 });
    const client = new FakeClient({
      relation: "apiome.tenants",
      history: [{ rank: 1, version: "001", script: "V001__init.sql", checksum: computeChecksum(DESTRUCTIVE_V1), type: "SQL" }],
    });
    const result = await apply(client, dir);
    expect(result.applied).toEqual(["V002__slug.sql"]);
    expect(client.ran).toEqual([V2.trim()]);
  });

  it("refuses --baseline", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": DESTRUCTIVE_V1, "V002__slug.sql": V2 });
    const client = new FakeClient({
      relation: "apiome.tenants",
      history: [{ rank: 1, version: "001", script: "V001__init.sql", checksum: computeChecksum(DESTRUCTIVE_V1), type: "SQL" }],
    });
    await expect(apply(client, dir, { baseline: "1" })).rejects.toMatchObject({ exitCode: 2 });
    expect(client.ran).toEqual([]);
  });
});

describe("splitAtBaseline", () => {
  const files = ["V001__a.sql", "V002__b.sql", "V010__c.sql"];

  it("accepts the version with or without V and padding", () => {
    for (const v of ["2", "V2", "v002", "002"]) {
      expect(splitAtBaseline(files, v)).toEqual({ baselined: ["V001__a.sql", "V002__b.sql"], remaining: ["V010__c.sql"] });
    }
  });

  it("rejects a version with no script, or not a version at all", () => {
    expect(() => splitAtBaseline(files, "3")).toThrow(/does not name a migration script/);
    expect(() => splitAtBaseline(files, "latest")).toThrow(/must be a migration version/);
  });
});

describe("compareVersions", () => {
  it("compares numerically, part by part", () => {
    expect(compareVersions("9", "10")).toBeLessThan(0);
    expect(compareVersions("010", "10")).toBe(0);
    expect(compareVersions("1_1", "1")).toBeGreaterThan(0);
    expect(compareVersions("1.2", "1_10")).toBeLessThan(0);
  });
});

// ─────────────────────────── real PostgreSQL ────────────────────────────

const MIGRATE_TEST_URL = process.env.APIOME_DB_MIGRATE_TEST_URL?.trim() ?? "";

describe.skipIf(MIGRATE_TEST_URL === "")("migrate against PostgreSQL after the history table is lost", () => {
  let client: pg.Client;
  const historyTable = "flyway_schema_history_7770";
  let savedTable: string | undefined;

  beforeAll(async () => {
    savedTable = process.env.FLYWAY_SCHEMA_HISTORY_TABLE;
    process.env.FLYWAY_SCHEMA_HISTORY_TABLE = historyTable;
    client = new pg.Client({ connectionString: MIGRATE_TEST_URL });
    await client.connect();
    await client.query(`DROP SCHEMA IF EXISTS apiome CASCADE; DROP TABLE IF EXISTS public.${historyTable}`);
  });

  afterAll(async () => {
    await client.query(`DROP SCHEMA IF EXISTS apiome CASCADE; DROP TABLE IF EXISTS public.${historyTable}`);
    await client.end();
    if (savedTable === undefined) delete process.env.FLYWAY_SCHEMA_HISTORY_TABLE;
    else process.env.FLYWAY_SCHEMA_HISTORY_TABLE = savedTable;
  });

  it("refuses, keeps the data, and resumes after --baseline", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": DESTRUCTIVE_V1, "V002__slug.sql": V2 });
    const pgClient = client;

    await applyPendingMigrations(pgClient, { scriptsDir: dir });
    await pgClient.query("INSERT INTO apiome.tenants (id, name) VALUES (1, 'Acme')");
    await pgClient.query(`DROP TABLE public.${historyTable}`);

    await expect(applyPendingMigrations(pgClient, { scriptsDir: dir })).rejects.toMatchObject({ exitCode: 2 });
    const kept = await pgClient.query("SELECT name FROM apiome.tenants");
    expect(kept.rows).toEqual([{ name: "Acme" }]);

    await fs.writeFile(path.join(dir, "V003__projects.sql"), V3);
    const result = await applyPendingMigrations(pgClient, { scriptsDir: dir, baseline: "2" });
    expect(result).toMatchObject({ baselined: ["V001__init.sql", "V002__slug.sql"], applied: ["V003__projects.sql"] });
    expect((await pgClient.query("SELECT name FROM apiome.tenants")).rows).toEqual([{ name: "Acme" }]);
    const types = await pgClient.query(`SELECT type FROM public.${historyTable} ORDER BY installed_rank`);
    expect(types.rows.map((r: { type: string }) => r.type)).toEqual(["BASELINE", "BASELINE", "SQL"]);
  });
});
