/**
 * Migrator safeguards (RDB-8, #7777): the migration lock, one success row per version,
 * `lock_timeout` with retries, scripts outside a transaction, and `RESET ALL` between scripts.
 *
 * Two layers:
 * - A fake client (always runs) pins the statements sent and the decisions taken. Its "server"
 *   holds the history table and the advisory lock, so a second migrator can be simulated.
 * - Real PostgreSQL (`APIOME_DB_SCHEMA_TEST_URL`; a scratch database is created and dropped) runs
 *   two migrators at once and checks each script ran once and was recorded once.
 */

import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import type pg from "pg";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";

import { CliError } from "../src/errors.js";
import {
  applyPendingMigrations,
  computeChecksum,
  ensureHistoryTable,
  MIGRATION_LOCK_NAME,
  repairHistory,
  type ApplyOptions,
} from "../src/migrate.js";
import { createScratchDatabase, SCHEMA_TEST_URL, withDatabase, type ScratchDatabase } from "./support/scratch-database.js";

const tempDirs: string[] = [];

/**
 * A throwaway scripts/ directory.
 *
 * @param scripts - Filename → SQL text.
 * @returns The directory path (removed after each test).
 */
async function scriptsDirWith(scripts: Record<string, string>): Promise<string> {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "apiome-db-concurrency-"));
  tempDirs.push(dir);
  for (const [name, sql] of Object.entries(scripts)) await fs.writeFile(path.join(dir, name), sql);
  return dir;
}

afterEach(async () => {
  for (const dir of tempDirs.splice(0)) await fs.rm(dir, { recursive: true, force: true });
});

const V1 = "CREATE TABLE apiome.tenants (id int PRIMARY KEY);\n";
const V2 = "ALTER TABLE apiome.tenants ADD COLUMN name text;\n";
const NO_TX =
  "-- Build an index without blocking writes.\n-- apiome:no-transaction\n\n" +
  "DROP INDEX CONCURRENTLY IF EXISTS apiome.idx_t;\n" +
  "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_t ON apiome.tenants (id);\n";

// ───────────────────────────── fake client ──────────────────────────────

type HistoryRow = { rank: number; version: string; script: string; checksum: number; success: boolean };

/** Error shaped like a node-postgres error with a SQLSTATE. */
function pgError(code: string, message: string, extra: Record<string, unknown> = {}): Error {
  return Object.assign(new Error(message), { code }, extra);
}

/** What the fake server shares between its sessions: the history table and the advisory lock. */
class FakeServer {
  history: HistoryRow[] = [];
  /** The session holding the migration lock, if any. */
  lockHolder: FakeClient | null = null;
  /** Statement texts that fail with `lock_timeout` once each, then succeed. */
  lockTimeoutsLeft = new Map<string, number>();
  /** Statement texts that always fail with this error. */
  failures = new Map<string, Error>();
  /** Two success rows for one version already present (only checked by the unique index). */
  duplicateSuccess = false;
}

/**
 * Minimal stand-in for `pg.Client` that understands the statements the migrator sends. Every
 * statement is recorded in `log`; script SQL is not executed.
 */
class FakeClient {
  log: string[] = [];
  /** Statements applied inside a transaction are kept here until COMMIT. */
  private pendingHistory: HistoryRow[] | null = null;
  /** Called on each failed try for the lock, so a test can let the other session finish. */
  onLockBusy?: () => void;

  constructor(readonly server: FakeServer) {}

  private get visibleHistory(): HistoryRow[] {
    return this.pendingHistory ?? this.server.history;
  }

  async query(sql: string, params: unknown[] = []): Promise<{ rows: unknown[] }> {
    const text = sql.trim();
    this.log.push(text);
    if (text === "BEGIN") {
      this.pendingHistory = this.server.history.map((r) => ({ ...r }));
      return { rows: [] };
    }
    if (text === "COMMIT") {
      if (this.pendingHistory) this.server.history = this.pendingHistory;
      this.pendingHistory = null;
      return { rows: [] };
    }
    if (text === "ROLLBACK") {
      this.pendingHistory = null;
      return { rows: [] };
    }
    if (text.includes("pg_try_advisory_lock")) {
      expect(params).toEqual([MIGRATION_LOCK_NAME]);
      if (this.server.lockHolder === null || this.server.lockHolder === this) {
        this.server.lockHolder = this;
        return { rows: [{ locked: true }] };
      }
      this.onLockBusy?.();
      return { rows: [{ locked: false }] };
    }
    // A blocking wait deadlocks with the holder's CREATE INDEX CONCURRENTLY (#8259).
    if (text.includes("pg_advisory_lock(")) throw pgError("40P01", "deadlock detected");
    if (text.includes("pg_advisory_unlock")) {
      if (this.server.lockHolder === this) this.server.lockHolder = null;
      return { rows: [{}] };
    }
    if (text.startsWith("CREATE SCHEMA IF NOT EXISTS")) return { rows: [] };
    if (text.startsWith("CREATE UNIQUE INDEX IF NOT EXISTS")) {
      if (this.server.duplicateSuccess) throw pgError("23505", "could not create unique index");
      return { rows: [] };
    }
    if (text.startsWith("SELECT version, description")) {
      return {
        rows: this.visibleHistory.map((h) => ({
          version: h.version,
          description: "",
          script: h.script,
          checksum: h.checksum,
          success: h.success,
          installed_rank: h.rank,
        })),
      };
    }
    if (text.startsWith("SELECT c.relname")) return { rows: [] };
    if (text.startsWith("SELECT max(installed_rank)")) {
      const ranks = this.visibleHistory.map((h) => h.rank);
      return { rows: [{ max: ranks.length === 0 ? null : Math.max(...ranks) }] };
    }
    if (text.startsWith("SELECT installed_rank FROM")) {
      const row = [...this.visibleHistory].reverse().find((h) => h.version === params[0] && !h.success);
      return { rows: row ? [{ installed_rank: row.rank }] : [] };
    }
    if (text.startsWith("INSERT INTO")) {
      const [rank, version, , script, checksum] = params as [number, string, string, string, number];
      const success = !text.includes("0, false)");
      if (success && this.visibleHistory.some((h) => h.version === version && h.success)) {
        throw pgError("23505", "duplicate key value violates unique constraint", { table: "flyway_schema_history" });
      }
      this.visibleHistory.push({ rank, version, script, checksum, success });
      return { rows: [] };
    }
    if (text.startsWith("UPDATE") && text.includes("SET success = true")) {
      const [rank, checksum] = params as [number, number];
      const row = this.visibleHistory.find((h) => h.rank === rank);
      if (row) Object.assign(row, { success: true, checksum });
      return { rows: [] };
    }
    if (text.startsWith("DELETE FROM")) {
      const target = this.pendingHistory ?? this.server.history;
      const index = target.findIndex((h) => h.rank === params[0]);
      if (index >= 0) target.splice(index, 1);
      return { rows: [] };
    }
    const timeouts = this.server.lockTimeoutsLeft.get(text) ?? 0;
    if (timeouts > 0) {
      this.server.lockTimeoutsLeft.set(text, timeouts - 1);
      throw pgError("55P03", "canceling statement due to lock timeout");
    }
    const failure = this.server.failures.get(text);
    if (failure) throw failure;
    return { rows: [] };
  }

  /** The script statements this session ran (no history, lock or transaction statements). */
  get ran(): string[] {
    return this.log.filter(
      (t) =>
        !/^(BEGIN|COMMIT|ROLLBACK|RESET ALL)$/.test(t) &&
        !/^SET (LOCAL )?lock_timeout/.test(t) &&
        !/advisory_(un)?lock|^SELECT |^INSERT INTO|^UPDATE|^DELETE FROM|^CREATE SCHEMA IF NOT EXISTS|^CREATE UNIQUE INDEX IF NOT EXISTS/.test(t),
    );
  }
}

/** Run the migrator against a fake client, with no waiting between retries. */
function apply(client: FakeClient, scriptsDir: string, extra: Partial<ApplyOptions> = {}) {
  return applyPendingMigrations(client as unknown as pg.Client, { scriptsDir, retryDelayMs: 0, ...extra });
}

describe("migration lock", () => {
  it("takes the lock before reading the history and releases it after", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": V1 });
    const client = new FakeClient(new FakeServer());
    await apply(client, dir);
    const lockAt = client.log.findIndex((t) => t.includes("pg_try_advisory_lock"));
    const historyAt = client.log.findIndex((t) => t.startsWith("SELECT version, description"));
    expect(lockAt).toBe(0);
    expect(historyAt).toBeGreaterThan(lockAt);
    expect(client.log.at(-1)).toContain("pg_advisory_unlock");
    expect(client.server.lockHolder).toBeNull();
  });

  it("a second migrator waits, then finds the first one's scripts applied and runs nothing", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": V1, "V002__seed.sql": V2 });
    const server = new FakeServer();
    const first = new FakeClient(server);
    const second = new FakeClient(server);
    server.lockHolder = first;
    let waited = false;
    // While the second waits, the first applies everything and lets go.
    second.onLockBusy = () => {
      server.history = [
        { rank: 1, version: "001", script: "V001__init.sql", checksum: computeChecksum(V1), success: true },
        { rank: 2, version: "002", script: "V002__seed.sql", checksum: computeChecksum(V2), success: true },
      ];
      server.lockHolder = null;
    };
    const result = await apply(second, dir, { onLockWait: () => (waited = true) });
    expect(waited).toBe(true);
    expect(result.applied).toEqual([]);
    expect(second.ran).toEqual([]);
    expect(server.history.filter((h) => h.version === "002")).toHaveLength(1);
  });

  it("without --lock-wait, keeps asking until the holder lets go", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": V1 });
    const server = new FakeServer();
    server.lockHolder = new FakeClient(server);
    const client = new FakeClient(server);
    let tries = 0;
    let notices = 0;
    client.onLockBusy = () => {
      tries += 1;
      if (tries === 3) server.lockHolder = null;
    };
    const result = await apply(client, dir, { onLockWait: () => (notices += 1) });
    expect(result.applied).toEqual(["V001__init.sql"]);
    expect(tries).toBe(3);
    expect(notices).toBe(1);
  });

  it("gives up with exit 1 when --lock-wait runs out", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": V1 });
    const server = new FakeServer();
    server.lockHolder = new FakeClient(server);
    const client = new FakeClient(server);
    const err = await apply(client, dir, { lockWaitSeconds: 0 }).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(CliError);
    expect(err).toMatchObject({ exitCode: 1, message: expect.stringContaining("Another apiome-db migrate") });
    expect(client.ran).toEqual([]);
    expect(client.log.some((t) => t.startsWith("SELECT version"))).toBe(false);
  });

  it("takes the lock again after a bounded wait when the holder lets go", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": V1 });
    const server = new FakeServer();
    server.lockHolder = new FakeClient(server);
    const client = new FakeClient(server);
    let tries = 0;
    client.onLockBusy = () => {
      tries += 1;
      if (tries === 2) server.lockHolder = null;
    };
    const result = await apply(client, dir, { lockWaitSeconds: 5 });
    expect(result.applied).toEqual(["V001__init.sql"]);
  });

  it("a dry run takes no lock", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": V1 });
    const server = new FakeServer();
    server.lockHolder = new FakeClient(server);
    const client = new FakeClient(server);
    const result = await apply(client, dir, { dryRun: true, lockWaitSeconds: 0 });
    expect(result).toMatchObject({ applied: ["V001__init.sql"], dryRun: true });
    expect(client.log.some((t) => t.includes("advisory"))).toBe(false);
  });

  it("releases the lock when a script fails", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": V1 });
    const server = new FakeServer();
    server.failures.set(V1.trim(), pgError("42601", "syntax error"));
    const client = new FakeClient(server);
    await expect(apply(client, dir)).rejects.toMatchObject({ exitCode: 1 });
    expect(server.lockHolder).toBeNull();
  });

  it("rejects a negative --lock-wait", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": V1 });
    await expect(apply(new FakeClient(new FakeServer()), dir, { lockWaitSeconds: -1 })).rejects.toMatchObject({
      exitCode: 2,
    });
  });
});

describe("one successful history row per version", () => {
  it("creates the unique index with the history table", async () => {
    const client = new FakeClient(new FakeServer());
    await ensureHistoryTable(client as unknown as pg.Client);
    expect(client.log.find((t) => t.startsWith("CREATE UNIQUE INDEX"))).toMatch(
      /"flyway_schema_history_version_success_uidx"\s+ON "public"."flyway_schema_history" \(version\) WHERE success/,
    );
  });

  it("names repair when existing duplicates stop the index", async () => {
    const server = new FakeServer();
    server.duplicateSuccess = true;
    const err = await ensureHistoryTable(new FakeClient(server) as unknown as pg.Client).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(CliError);
    expect((err as CliError).hint).toContain("apiome-db repair");
  });

  it("rolls the script back when another migrator recorded it first", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": V1 });
    const server = new FakeServer();
    const client = new FakeClient(server);
    // Simulate an old, lock-less migrator committing V001 while this one runs it.
    const original = client.query.bind(client);
    client.query = async (sql: string, params?: unknown[]) => {
      if (sql.trim() === V1.trim()) {
        server.history.push({ rank: 1, version: "001", script: "V001__init.sql", checksum: 0, success: true });
        (client as unknown as { pendingHistory: HistoryRow[] }).pendingHistory.push(server.history[0]!);
      }
      return original(sql, params);
    };
    const err = await apply(client, dir).catch((e: unknown) => e);
    expect(err).toMatchObject({ exitCode: 1, message: expect.stringContaining("another migrator recorded it first") });
    expect(client.log).toContain("ROLLBACK");
    expect(server.history.filter((h) => h.version === "001")).toHaveLength(1);
  });

  it("repair keeps the first successful row of each version", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": V1 });
    const server = new FakeServer();
    const checksum = computeChecksum(V1);
    server.history = [
      { rank: 1, version: "001", script: "V001__init.sql", checksum, success: true },
      { rank: 2, version: "001", script: "V001__init.sql", checksum, success: true },
      { rank: 3, version: "002", script: "V002__x.sql", checksum: 0, success: false },
    ];
    server.duplicateSuccess = true;
    const client = new FakeClient(server);
    // The index goes on once the duplicates are gone.
    const original = client.query.bind(client);
    client.query = async (sql: string, params?: unknown[]) => {
      if (sql.trim() === "COMMIT") server.duplicateSuccess = false;
      return original(sql, params);
    };
    const result = await repairHistory(client as unknown as pg.Client, dir);
    expect(result).toEqual({ realigned: [], removedFailed: [3], removedDuplicates: [2] });
    expect(server.history.map((h) => h.rank)).toEqual([1]);
    expect(client.log.filter((t) => t.startsWith("CREATE UNIQUE INDEX"))).toHaveLength(1);
    expect(server.lockHolder).toBeNull();
  });
});

describe("lock_timeout and retries", () => {
  it("sets lock_timeout in each script's transaction (5 s by default) and resets the session after", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": V1, "V002__seed.sql": V2 });
    const client = new FakeClient(new FakeServer());
    await apply(client, dir);
    const tx = client.log.slice(client.log.indexOf("BEGIN"));
    expect(tx.slice(0, 3)).toEqual(["BEGIN", "SET LOCAL lock_timeout = 5000", V1.trim()]);
    expect(client.log.filter((t) => t === "RESET ALL")).toHaveLength(2);
    expect(client.log[client.log.indexOf("COMMIT") + 1]).toBe("RESET ALL");
  });

  it("uses the configured lock_timeout", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": V1 });
    const client = new FakeClient(new FakeServer());
    await apply(client, dir, { lockTimeoutMs: 1500 });
    expect(client.log).toContain("SET LOCAL lock_timeout = 1500");
  });

  it("runs the whole script again after a lock timeout, and records it once", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": V1 });
    const server = new FakeServer();
    server.lockTimeoutsLeft.set(V1.trim(), 2);
    const client = new FakeClient(server);
    const retries: number[] = [];
    const result = await apply(client, dir, { onRetry: (_file, attempt) => retries.push(attempt) });
    expect(result.applied).toEqual(["V001__init.sql"]);
    expect(retries).toEqual([2, 3]);
    expect(client.ran).toEqual([V1.trim(), V1.trim(), V1.trim()]);
    expect(client.log.filter((t) => t === "ROLLBACK")).toHaveLength(2);
    expect(server.history).toHaveLength(1);
  });

  it("gives up after --lock-retries with a message about locks", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": V1 });
    const server = new FakeServer();
    server.lockTimeoutsLeft.set(V1.trim(), 10);
    const client = new FakeClient(server);
    const err = await apply(client, dir, { lockRetries: 1 }).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(CliError);
    expect((err as CliError).message).toContain("could not get its locks within 5000 ms, 2 time(s)");
    expect((err as CliError).hint).toContain("--lock-timeout");
    expect(client.ran).toHaveLength(2);
    expect(server.history).toEqual([]);
  });

  it("does not retry other errors", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": V1 });
    const server = new FakeServer();
    server.failures.set(V1.trim(), pgError("42P07", "relation already exists"));
    const client = new FakeClient(server);
    await expect(apply(client, dir)).rejects.toMatchObject({ message: expect.stringContaining("already exists") });
    expect(client.ran).toEqual([V1.trim()]);
  });
});

describe("scripts outside a transaction", () => {
  const drop = "-- Build an index without blocking writes.\n-- apiome:no-transaction\n\nDROP INDEX CONCURRENTLY IF EXISTS apiome.idx_t";
  const create = "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_t ON apiome.tenants (id)";

  it("runs each statement on its own, with a pending then successful history row", async () => {
    const dir = await scriptsDirWith({ "V001__init.sql": V1, "V002__index.sql": NO_TX });
    const server = new FakeServer();
    const client = new FakeClient(server);
    const result = await apply(client, dir);
    expect(result.applied).toEqual(["V001__init.sql", "V002__index.sql"]);
    const ending = client.log.slice(client.log.lastIndexOf("RESET ALL"));
    expect(client.ran).toEqual([V1.trim(), drop, create]);
    // No transaction around the second script.
    const secondStart = client.log.indexOf(drop);
    const tail = client.log.slice(client.log.indexOf("COMMIT"), secondStart);
    expect(tail.some((t) => t === "BEGIN")).toBe(false);
    expect(client.log).toContain("SET lock_timeout = 5000");
    expect(ending).toEqual(["RESET ALL", expect.stringContaining("pg_advisory_unlock")]);
    expect(server.history.map((h) => [h.version, h.success, h.checksum])).toEqual([
      ["001", true, computeChecksum(V1)],
      ["002", true, computeChecksum(NO_TX)],
    ]);
    // The pending row is written before the first statement.
    const pendingAt = client.log.findIndex((t) => t.startsWith("INSERT INTO") && t.includes("0, false)"));
    expect(pendingAt).toBeGreaterThan(-1);
    expect(pendingAt).toBeLessThan(secondStart);
  });

  it("leaves the row pending when a statement fails, and reuses it on the next run", async () => {
    const dir = await scriptsDirWith({ "V001__index.sql": NO_TX });
    const server = new FakeServer();
    server.failures.set(create, pgError("XX000", "could not build index"));
    await expect(apply(new FakeClient(server), dir)).rejects.toMatchObject({ exitCode: 1 });
    expect(server.history).toEqual([expect.objectContaining({ rank: 1, version: "001", success: false })]);
    expect(server.lockHolder).toBeNull();

    server.failures.clear();
    const again = new FakeClient(server);
    expect((await apply(again, dir)).applied).toEqual(["V001__index.sql"]);
    expect(again.ran).toEqual([drop, create]);
    expect(server.history).toEqual([expect.objectContaining({ rank: 1, version: "001", success: true })]);
  });

  it("runs the whole script again after a lock timeout, so the DROP removes an INVALID index first", async () => {
    const dir = await scriptsDirWith({ "V001__index.sql": NO_TX });
    const server = new FakeServer();
    server.lockTimeoutsLeft.set(create, 1);
    const client = new FakeClient(server);
    const retries: number[] = [];
    await apply(client, dir, { onRetry: (_file, attempt) => retries.push(attempt) });
    // A lone retry of the CREATE would be a no-op against the INVALID index the first try left.
    expect(client.ran).toEqual([drop, create, drop, create]);
    expect(retries).toEqual([2]);
    expect(client.log).not.toContain("BEGIN");
    expect(server.history).toEqual([expect.objectContaining({ rank: 1, version: "001", success: true })]);
  });
});

// ─────────────────────────── real PostgreSQL ────────────────────────────

describe.skipIf(SCHEMA_TEST_URL === "")("two migrators at once against PostgreSQL", () => {
  let db: ScratchDatabase;

  beforeAll(async () => {
    db = await createScratchDatabase(SCHEMA_TEST_URL, "migrate_lock");
  });

  afterAll(async () => {
    await db?.drop();
  });

  it("applies and records each script once, and resets the session between scripts", async () => {
    const dir = await scriptsDirWith({
      "V001__init.sql": "CREATE SCHEMA IF NOT EXISTS apiome;\nCREATE TABLE apiome.tenants (id int PRIMARY KEY);\n",
      // Slow enough that the second migrator arrives while the first holds the lock.
      "V002__seed.sql": "SET search_path TO apiome, public;\nSELECT pg_sleep(0.5);\nINSERT INTO tenants VALUES (1);\n",
      // Fails unless V002's search_path was reset: `tenants` is only in apiome.
      "V003__check.sql":
        "DO $$ BEGIN IF current_setting('search_path') LIKE '%apiome%' THEN RAISE EXCEPTION 'search_path carried over'; END IF; END $$;\n",
      "V004__index.sql":
        "-- apiome:no-transaction\nDROP INDEX CONCURRENTLY IF EXISTS apiome.idx_tenants_id;\n" +
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_tenants_id ON apiome.tenants (id);\n",
    });
    const run = () => withDatabase(db.url, (client) => applyPendingMigrations(client, { scriptsDir: dir }));
    const [a, b] = await Promise.all([run(), run()]);
    expect([...a.applied, ...b.applied].sort()).toEqual([
      "V001__init.sql",
      "V002__seed.sql",
      "V003__check.sql",
      "V004__index.sql",
    ]);
    await withDatabase(db.url, async (client) => {
      expect((await client.query("SELECT count(*)::int AS n FROM apiome.tenants")).rows).toEqual([{ n: 1 }]);
      const history = await client.query(
        "SELECT version, count(*)::int AS n FROM public.flyway_schema_history WHERE success GROUP BY version ORDER BY version",
      );
      expect(history.rows).toEqual([
        { version: "001", n: 1 },
        { version: "002", n: 1 },
        { version: "003", n: 1 },
        { version: "004", n: 1 },
      ]);
      const index = await client.query(
        "SELECT indisvalid FROM pg_index WHERE indexrelid = 'apiome.idx_tenants_id'::regclass",
      );
      expect(index.rows).toEqual([{ indisvalid: true }]);
      await expect(
        client.query(
          "INSERT INTO public.flyway_schema_history (installed_rank, version, description, type, script, installed_by, execution_time, success) VALUES (99, '001', 'x', 'SQL', 'x', 'x', 0, true)",
        ),
      ).rejects.toMatchObject({ code: "23505" });
    });
  });
});
