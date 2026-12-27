/**
 * RDB-26 (#7795): the CLI's database commands, run for real against a database of their own.
 *
 * Every other test of `migrate`, `seed`, `repair`, `clean` and `backup` uses fakes or reads script
 * text. This file runs the commands operators run (`apiome-db …`, from source) against a scratch
 * database created on the schema test server, in order:
 *
 *   1. `migrate` builds an empty database to the head; a second `migrate` is a no-op (nothing
 *      applied, no history row and no table row added).
 *   2. `seed` (dev profile) applied twice leaves every table with the same row count.
 *   3. A corrupted checksum stops `migrate status` and `migrate`; `repair` realigns it and drops a
 *      failed history row; then status is clean again.
 *   4. `backup create --full` → `backup decrypt` → `pg_restore` into a second scratch database
 *      brings back every table's rows and the migration history.
 *   5. `backup keys` and `backup drill --full` fail, naming the key version, when a key that the
 *      rows need is missing or is another key, and pass with the right one (#8109).
 *   6. `clean` drops the schema and the history.
 *
 * The steps share the database and run in order (vitest runs a file's tests sequentially).
 *
 * Needs `APIOME_DB_SCHEMA_TEST_URL` (any database on a server where the role may CREATE DATABASE;
 * CI's `schema` job sets it) and `pg_dump` / `pg_restore` on PATH for steps 4 and 5 (CI puts shims there
 * that run the container's own). Without the variable the file is skipped — and the `schema` job
 * fails on that, see `schema-test-database-guard.test.ts`. Locally:
 *
 *     APIOME_DB_SCHEMA_TEST_URL=postgresql://localhost/postgres yarn vitest run test/database-lifecycle.test.ts
 */

import { createReadStream } from "node:fs";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import { afterAll, beforeAll, describe, expect, it } from "vitest";

import { KEY_SETTINGS } from "../src/backup/encryption-keys.js";
import { countTables, readSchemaHistory, runPgRestore } from "../src/backup/full.js";
import { listMigrationFiles, parseMigrationName } from "../src/migrate.js";
import { listSeedFiles } from "../src/seed.js";
import {
  PACKAGE_ROOT,
  SCHEMA_TEST_URL,
  createScratchDatabase,
  runCli,
  runCliJson,
  withDatabase,
  type ScratchDatabase,
} from "./support/scratch-database.js";

const SCRIPTS_DIR = path.join(PACKAGE_ROOT, "scripts");
const SEED_DIR = path.join(PACKAGE_ROOT, "seed", "dev");
/** The history table the CLI uses by default (`FLYWAY_DEFAULT_SCHEMA` / `…_TABLE` are unset). */
const HISTORY = "public.flyway_schema_history";
/** A full migrate of an empty database takes about a minute on a shared runner. */
const MIGRATE_TIMEOUT_MS = 10 * 60 * 1000;

type MigrateOutput = { applied: string[]; skipped: string[]; baselined: string[] };
type StatusOutput = { applied: string[]; pending: string[] };
type RepairOutput = { realigned: string[]; removedFailed: number[] };
type SeedOutput = { applied: string[] };
type BackupOutput = {
  id: string;
  kind: string;
  encrypted: boolean;
  dir: string;
  tableCounts: Record<string, number>;
};
type DecryptOutput = { backupId: string; path: string; bytes: number; decrypted: boolean };

/** Number of rows in the history table. */
async function historyRows(url: string): Promise<number> {
  return withDatabase(url, async (c) => {
    const res = await c.query<{ n: string }>(`SELECT count(*)::text AS n FROM ${HISTORY}`);
    return Number(res.rows[0]?.n ?? "0");
  });
}

/** Row count of every table a full dump contains, keyed `schema.table`. */
function tableCounts(url: string): Promise<Record<string, number>> {
  return withDatabase(url, (c) => countTables(c));
}

describe.skipIf(!SCHEMA_TEST_URL)("database lifecycle through the CLI (RDB-26)", () => {
  let db: ScratchDatabase;
  let restored: ScratchDatabase | null = null;
  let work = "";

  beforeAll(async () => {
    db = await createScratchDatabase(SCHEMA_TEST_URL, "lifecycle");
    work = await fs.mkdtemp(path.join(os.tmpdir(), "apiome-db-lifecycle-"));
  });

  afterAll(async () => {
    await db?.drop();
    await restored?.drop();
    if (work) await fs.rm(work, { recursive: true, force: true });
  });

  it(
    "migrates an empty database to the head, and a second migrate is a no-op",
    async () => {
      const scripts = await listMigrationFiles(SCRIPTS_DIR);

      const first = await runCliJson<MigrateOutput>(["migrate", "--database-url", db.url]);
      expect(first.applied).toEqual(scripts);
      expect(first.skipped).toEqual([]);
      expect(await historyRows(db.url)).toBe(scripts.length);

      const rowsBefore = await tableCounts(db.url);
      const second = await runCliJson<MigrateOutput>(["migrate", "--database-url", db.url]);
      expect(second.applied).toEqual([]);
      expect(second.skipped).toEqual(scripts);
      expect(await historyRows(db.url)).toBe(scripts.length);
      expect(await tableCounts(db.url)).toEqual(rowsBefore);

      const status = await runCliJson<StatusOutput>(["migrate", "status", "--database-url", db.url]);
      expect(status.pending).toEqual([]);
      expect(status.applied).toEqual(scripts);
    },
    MIGRATE_TIMEOUT_MS,
  );

  it("applies the dev seed twice with the same result", async () => {
    const files = await listSeedFiles(SEED_DIR);
    expect(files.length).toBeGreaterThan(0);
    const seed = ["seed", "--yes", "--database-url", db.url];

    const first = await runCliJson<SeedOutput>(seed);
    expect(first.applied).toEqual(files);
    const afterFirst = await tableCounts(db.url);
    // The seed really wrote: its fixture user (seed/dev/001_user.sql) is there.
    const ada = await withDatabase(db.url, (c) =>
      c.query("SELECT 1 FROM apiome.users WHERE id = '00000000-0000-4000-8000-000000000001'"),
    );
    expect(ada.rowCount).toBe(1);

    const second = await runCliJson<SeedOutput>(seed);
    expect(second.applied).toEqual(files);
    expect(await tableCounts(db.url)).toEqual(afterFirst);
  });

  it("stops on a corrupted checksum until `repair` realigns it", async () => {
    const scripts = await listMigrationFiles(SCRIPTS_DIR);
    const newest = scripts[scripts.length - 1]!;
    const { version } = parseMigrationName(newest);
    await withDatabase(db.url, async (c) => {
      await c.query(`UPDATE ${HISTORY} SET checksum = checksum + 1 WHERE version = $1`, [version]);
      // A failed attempt left behind by an interrupted run; repair removes it.
      await c.query(
        `INSERT INTO ${HISTORY}
           (installed_rank, version, description, type, script, checksum, installed_by, execution_time, success)
         VALUES ((SELECT max(installed_rank) + 1 FROM ${HISTORY}), '999999', 'failed attempt', 'SQL',
                 'V999999__failed_attempt.sql', 0, current_user, 0, false)`,
      );
    });

    const status = await runCli(["migrate", "status", "--database-url", db.url]);
    expect(status.code).toBe(1);
    expect(status.stderr).toContain(`Checksum mismatch for applied migration ${newest}`);
    const migrate = await runCli(["migrate", "--database-url", db.url]);
    expect(migrate.code).toBe(1);
    expect(migrate.stderr).toContain("Checksum mismatch");

    const repair = await runCliJson<RepairOutput>(["repair", "--database-url", db.url]);
    expect(repair.realigned).toEqual([newest]);
    expect(repair.removedFailed).toHaveLength(1);

    const clean = await runCliJson<StatusOutput>(["migrate", "status", "--database-url", db.url]);
    expect(clean.pending).toEqual([]);
    expect(await historyRows(db.url)).toBe(scripts.length);
    const again = await runCliJson<RepairOutput>(["repair", "--database-url", db.url]);
    expect(again).toMatchObject({ realigned: [], removedFailed: [] });
  });

  it(
    "round-trips `backup create --full` → `backup decrypt` → pg_restore",
    async () => {
      const out = path.join(work, "backups");
      const key = { APIOME_BACKUP_KEY: "ab".repeat(32) };
      const manifest = await runCliJson<BackupOutput>(
        ["backup", "create", "--full", "--require-encryption", "--out", out, "--database-url", db.url],
        key,
      );
      expect(manifest.kind).toBe("full");
      expect(manifest.encrypted).toBe(true);
      const source = await tableCounts(db.url);
      expect(manifest.tableCounts).toEqual(source);

      // The encrypted artifact is not a readable pg_dump archive…
      const artifacts = (await fs.readdir(out)).filter((f) => f.startsWith(manifest.id) && !f.endsWith(".json"));
      expect(artifacts).toHaveLength(1);
      const sealed = await fs.readFile(path.join(out, artifacts[0]!));
      expect(sealed.subarray(0, 5).toString("latin1")).not.toBe("PGDMP");

      // …until `backup decrypt` writes the plaintext, which is.
      const archive = path.join(work, "full.dump");
      const decrypted = await runCliJson<DecryptOutput>(
        ["backup", "decrypt", manifest.id, "--to", archive, "--out", out],
        key,
      );
      expect(decrypted.decrypted).toBe(true);
      const head = await fs.readFile(archive);
      expect(head.subarray(0, 5).toString("latin1")).toBe("PGDMP");

      restored = await createScratchDatabase(SCHEMA_TEST_URL, "restored");
      await runPgRestore(createReadStream(archive), { databaseUrl: restored.url });

      expect(await tableCounts(restored.url)).toEqual(source);
      const [live, back] = await Promise.all([
        withDatabase(db.url, (c) => readSchemaHistory(c)),
        withDatabase(restored.url, (c) => readSchemaHistory(c)),
      ]);
      expect(back).toEqual(live);
      // The restored database is at the head as far as the migrator is concerned.
      const status = await runCliJson<StatusOutput>(["migrate", "status", "--database-url", restored.url]);
      expect(status.pending).toEqual([]);
    },
    MIGRATE_TIMEOUT_MS,
  );

  it(
    "`backup keys` and the full drill fail until the settings hold the keys the rows need",
    async () => {
      const fixture = JSON.parse(
        await fs.readFile(path.join(PACKAGE_ROOT, "test", "fixtures", "sealed-values.json"), "utf8"),
      );
      await withDatabase(db.url, (c) =>
        c.query(
          `INSERT INTO apiome.two_factor ("id", "userId", "secret", "backupCodes")
           VALUES ('rel19', '00000000-0000-4000-8000-000000000001', $1, $1)`,
          [fixture.betterAuth.version2],
        ),
      );
      // The check skips columns a database lacks (older backups), so a misspelt one would go unnoticed.
      const columns = await withDatabase(db.url, (c) =>
        c.query<{ name: string }>(
          "SELECT table_name || '.' || column_name AS name FROM information_schema.columns WHERE table_schema = 'apiome'",
        ),
      );
      const present = new Set(columns.rows.map((row) => row.name));
      const listed = KEY_SETTINGS.flatMap((entry) => entry.columns.map((c) => `${c.table}.${c.column}`));
      expect(listed.filter((name) => !present.has(name))).toEqual([]);

      const out = path.join(work, "keys");
      const none = { BETTER_AUTH_SECRET: "", BETTER_AUTH_SECRETS: "" };
      const held = { ...none, BETTER_AUTH_SECRETS: "2:apiome-db-test-secret-2" };
      const keys = ["backup", "keys", "--database-url", db.url];

      const missing = await runCli(keys, none);
      expect(missing.code, missing.stderr).toBe(1);
      expect(missing.stdout).toMatch(/BETTER_AUTH_SECRET +2 +2 +missing from the settings/);
      const wrong = await runCli(keys, { ...none, BETTER_AUTH_SECRETS: "2:another-secret" });
      expect(wrong.code).toBe(1);
      expect(wrong.stdout).toContain("a different key is set");
      expect(wrong.stdout + wrong.stderr).not.toContain("another-secret");
      expect(await runCliJson(keys, held)).toMatchObject({ ok: true, keys: [{ version: "2", status: "ok" }] });

      await runCliJson(["backup", "create", "--full", "--out", out, "--database-url", db.url]);
      const drill = ["backup", "drill", "--full", "--out", out, "--database-url", db.url];
      const failed = await runCli(drill, none);
      expect(failed.code, failed.stderr).toBe(1);
      expect(failed.stderr).toContain("FAIL encryption key BETTER_AUTH_SECRET version 2");
      const passed = await runCli(drill, held);
      expect(passed.code, passed.stderr).toBe(0);
      expect(passed.stderr).toContain("ok   encryption keys: expected 1 needed, got 1 held");
    },
    MIGRATE_TIMEOUT_MS,
  );

  it("`clean` drops the schema and the history", async () => {
    const refused = await runCli(["clean", "--yes", "--database-url", db.url]);
    expect(refused.code).not.toBe(0);

    await runCliJson(["clean", "--yes", "--database-url", db.url], { FLYWAY_CLEAN_DISABLED: "false" });
    const left = await withDatabase(db.url, (c) =>
      c.query<{ schema: string | null; history: string | null }>(
        `SELECT to_regnamespace('apiome')::text AS schema, to_regclass('${HISTORY}')::text AS history`,
      ),
    );
    expect(left.rows[0]).toEqual({ schema: null, history: null });
    const status = await runCliJson<StatusOutput>(["migrate", "status", "--database-url", db.url]);
    expect(status.applied).toEqual([]);
  });
});
