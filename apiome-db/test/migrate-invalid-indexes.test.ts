/**
 * The invalid-index pre-flight (RDB-30, #7799): `migrate` refuses to run while an index in the
 * `apiome` schema is INVALID, because `CREATE INDEX IF NOT EXISTS` would keep it by name and the
 * script would then drop the index it replaces.
 *
 * Two layers: a fake client (always runs) pins the decision; real PostgreSQL
 * (`APIOME_DB_SCHEMA_TEST_URL`; a scratch database is created and dropped) makes a concurrent
 * build fail, then checks that the repair `migrate` prints works.
 */

import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import type pg from "pg";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";

import { CliError } from "../src/errors.js";
import { invalidIndexError } from "../src/invalid-indexes.js";
import { applyPendingMigrations, computeChecksum, type ApplyOptions } from "../src/migrate.js";
import { concurrentlyDroppedIndexes } from "../src/migration-script.js";
import { createScratchDatabase, SCHEMA_TEST_URL, withDatabase, type ScratchDatabase } from "./support/scratch-database.js";

const V1 = "CREATE SCHEMA IF NOT EXISTS apiome;\nCREATE TABLE apiome.t (a int, b int);\nCREATE INDEX idx_old ON apiome.t (a);\n";
/** The shape that makes an invalid index dangerous: build the wider index, drop the old one. */
const V2 = "CREATE UNIQUE INDEX IF NOT EXISTS idx_new ON apiome.t (a);\nDROP INDEX IF EXISTS apiome.idx_old;\n";
/** A no-transaction script that rebuilds `idx_new` itself. */
const V2_REBUILDS =
  "-- apiome:no-transaction\nDROP INDEX CONCURRENTLY IF EXISTS apiome.idx_new;\n" +
  "CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS idx_new ON apiome.t (a);\n";

const tempDirs: string[] = [];

/** A throwaway scripts/ directory (removed after each test) holding filename → SQL text. */
async function scriptsDirWith(scripts: Record<string, string>): Promise<string> {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "apiome-db-invalid-index-"));
  tempDirs.push(dir);
  for (const [name, sql] of Object.entries(scripts)) await fs.writeFile(path.join(dir, name), sql);
  return dir;
}

afterEach(async () => {
  for (const dir of tempDirs.splice(0)) await fs.rm(dir, { recursive: true, force: true });
});

/** A client on a database that applied V1 and holds the given invalid indexes. */
function fakeClient(invalid: string[]): { client: pg.Client; log: string[] } {
  const log: string[] = [];
  const query = async (sql: string): Promise<{ rows: unknown[] }> => {
    const text = sql.trim();
    log.push(text);
    if (text.includes("pg_try_advisory_lock")) return { rows: [{ locked: true }] };
    if (text.startsWith("SELECT version, description")) {
      const row = { version: "001", description: "", script: "V001__init.sql", checksum: computeChecksum(V1) };
      return { rows: [{ ...row, success: true, installed_rank: 1 }] };
    }
    if (text.startsWith("SELECT max(installed_rank)")) return { rows: [{ max: 1 }] };
    if (text.includes("indisvalid")) {
      return { rows: invalid.map((name) => ({ name, qualified: `apiome.${name}`, table: "apiome.t" })) };
    }
    return { rows: [] };
  };
  return { client: { query } as unknown as pg.Client, log };
}

/** Migrate V1 (already applied) and `v2`, optionally as a dry run. */
async function migrate(client: pg.Client, v2: string | null, extra: Partial<ApplyOptions> = {}) {
  const scriptsDir = await scriptsDirWith({ "V001__init.sql": V1, ...(v2 === null ? {} : { "V002__index.sql": v2 }) });
  return applyPendingMigrations(client, { scriptsDir, retryDelayMs: 0, ...extra });
}

describe("invalid-index pre-flight", () => {
  it("refuses before running any script, naming the index and its repair", async () => {
    const { client, log } = fakeClient(["idx_new"]);
    const err = await migrate(client, V2).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(CliError);
    expect(err).toMatchObject({
      exitCode: 1,
      message: expect.stringContaining("apiome.idx_new on apiome.t"),
      hint: expect.stringContaining("REINDEX INDEX CONCURRENTLY apiome.idx_new;"),
    });
    expect(log).not.toContain("BEGIN");
    expect(log.at(-1)).toContain("pg_advisory_unlock");
  });

  it("refuses a dry run too, so the deploy gate shows it", async () => {
    await expect(migrate(fakeClient(["idx_new"]).client, V2, { dryRun: true })).rejects.toMatchObject({ exitCode: 1 });
  });

  it("runs when every index is valid", async () => {
    expect((await migrate(fakeClient([]).client, V2)).applied).toEqual(["V002__index.sql"]);
  });

  it("does not stop a migrate that has nothing to run", async () => {
    expect((await migrate(fakeClient(["idx_new"]).client, null)).applied).toEqual([]);
  });

  it("lets a pending no-transaction script rebuild the index its interrupted run left invalid", async () => {
    expect((await migrate(fakeClient(["idx_new"]).client, V2_REBUILDS)).applied).toEqual(["V002__index.sql"]);
    await expect(migrate(fakeClient(["idx_new", "idx_other"]).client, V2_REBUILDS)).rejects.toMatchObject({
      message: expect.not.stringContaining("idx_new"),
    });
  });
});

describe("invalidIndexError", () => {
  it("drops the leftovers of a failed REINDEX CONCURRENTLY, and rebuilds everything else", () => {
    const index = (name: string) => ({ name, qualified: `apiome.${name}`, table: "apiome.t" });
    const { hint } = invalidIndexError(["idx_a", "idx_a_ccnew", "idx_a_ccold1"].map(index));
    expect(hint).toContain("REINDEX INDEX CONCURRENTLY apiome.idx_a;");
    expect(hint).toContain("DROP INDEX CONCURRENTLY apiome.idx_a_ccnew;");
    expect(hint).toContain("DROP INDEX CONCURRENTLY apiome.idx_a_ccold1;");
  });
});

describe("concurrentlyDroppedIndexes", () => {
  it("lists what a no-transaction script drops, and nothing for a transactional one", () => {
    expect(concurrentlyDroppedIndexes(V2_REBUILDS)).toEqual(new Set(["idx_new"]));
    expect(concurrentlyDroppedIndexes(V2)).toEqual(new Set());
  });
});

// ─────────────────────────── real PostgreSQL ────────────────────────────

describe.skipIf(SCHEMA_TEST_URL === "")("invalid-index pre-flight against PostgreSQL", () => {
  let db: ScratchDatabase;

  beforeAll(async () => {
    db = await createScratchDatabase(SCHEMA_TEST_URL, "invalid_index");
  });

  afterAll(async () => {
    await db?.drop();
  });

  it("keeps the old index while the new one is invalid, and runs after the printed repair", async () => {
    await withDatabase(db.url, async (client) => {
      await migrate(client, null);
      // Duplicates make the concurrent unique build fail and leave idx_new INVALID.
      await client.query("INSERT INTO apiome.t VALUES (1, 1), (1, 2)");
      const build = "CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS idx_new ON apiome.t (a)";
      await expect(client.query(build)).rejects.toMatchObject({ code: "23505" });

      const err = (await migrate(client, V2).catch((e: unknown) => e)) as CliError;
      expect(err.message).toContain("apiome.idx_new on apiome.t");
      const old = await client.query("SELECT to_regclass('apiome.idx_old') IS NOT NULL AS kept");
      expect(old.rows).toEqual([{ kept: true }]);

      await client.query("DELETE FROM apiome.t WHERE b = 2");
      const repair = /REINDEX INDEX CONCURRENTLY [^;]+/.exec(err.hint ?? "")?.[0] ?? "";
      await client.query(repair);
      expect((await migrate(client, V2)).applied).toEqual(["V002__index.sql"]);
    });
  });
});
