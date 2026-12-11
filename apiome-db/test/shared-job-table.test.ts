/**
 * JOB-1.2 (#7900), migration V496: the shared job table, its wake-up notification, the scheduler's
 * table and retention for finished jobs.
 *
 * Three layers:
 *   1. Structural promises of the migration (order, lock safety, the indexes the hot statements use)
 *      and the plan-check entries that measure them.
 *   2. The job row matches the reference DDL of the job contract (apiome-docs admin/background-jobs,
 *      "The job row"), which apiome-rest's queue (app/job_queue_pg.py) is tested against.
 *   3. Behaviour, on a migrated database: the CHECKs, one NOTIFY per statement and kind, the schedule
 *      rules and `apiome.prune_finished_jobs`.
 *
 * Layer 3 needs `APIOME_DB_SCHEMA_TEST_URL` pointing at a database migrated to the current head;
 * without it the blocks are skipped. Each test on that database runs in a transaction that is
 * rolled back. The NOTIFY tests must commit (notifications are delivered at commit), so they run on
 * a scratch database migrated to V495, given rows, and upgraded to the head.
 */

import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import pg from "pg";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";
import { loadPlanCheckSpec, defaultQueriesFile } from "../src/plan-check.js";
import { DEFAULT_SCALE_PARAMS, buildScaleSteps, resolveScaleParams } from "../src/seed-scale.js";
import {
  SCHEMA_TEST_URL,
  type ScratchDatabase,
  createScratchDatabase,
  runCliJson,
  withDatabase,
} from "./support/scratch-database.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const DOCS_PAGE = new URL("../../apiome-docs/docs/admin/background-jobs.mdx", import.meta.url).pathname;
const MIGRATION = "V496__shared_job_table_7900.sql";
const PREVIOUS = "V495__drop_unused_tables_7880.sql";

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

/**
 * The `(column, type)` pairs of the `CREATE TABLE apiome.job` block on the docs page, in order.
 *
 * @returns One entry per column line; constraint lines are skipped.
 */
async function referenceColumns(): Promise<Array<[string, string]>> {
  const page = await fs.readFile(DOCS_PAGE, "utf8");
  const block = /```sql\n(CREATE TABLE apiome\.job \([\s\S]*?\n\);)\n```/.exec(page)?.[1];
  if (!block) throw new Error("background-jobs.mdx has no CREATE TABLE apiome.job block");
  return block
    .split("\n")
    .slice(1, -1)
    .map((line) => line.split("--")[0].trim())
    .map((line) => /^([a-z_]+)\s+([a-z]+)/.exec(line))
    .filter((m): m is RegExpExecArray => m !== null && !["unique", "constraint", "check"].includes(m[1]))
    .map((m) => [m[1], m[2]]);
}

describe("V496: the shared job table", () => {
  let code = "";
  beforeAll(async () => {
    code = await codeOf(MIGRATION);
  });

  it("follows V495 in order", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files.indexOf(MIGRATION)).toBe(files.indexOf(PREVIOUS) + 1);
  });

  it("only creates: no existing table is altered, locked or rewritten (#7789)", () => {
    expect(code).not.toMatch(/\balter table\b/);
    expect(code).not.toMatch(/\block table\b/);
    expect(code).not.toMatch(/\bdrop table\b/);
    expect(code).not.toContain("async_job");
    expect(code.match(/create table if not exists apiome\.\w+/g)).toEqual([
      "create table if not exists apiome.job",
      "create table if not exists apiome.job_schedule",
      "create table if not exists apiome.job_history",
    ]);
  });

  it("pins the five contract states and the per-kind idempotency key", () => {
    expect(code).toContain("check (state in ('queued', 'running', 'succeeded', 'failed', 'cancelled'))");
    expect(code).toContain("unique (kind, idempotency_key)");
  });

  it("indexes the claim, lease expiry, retention and a tenant's jobs", () => {
    expect(code).toContain("on apiome.job (priority, retry_at, created_at, id) where state = 'queued'");
    expect(code).toContain("on apiome.job (leased_until) where state = 'running'");
    expect(code).toContain("on apiome.job (finished_at) where state in ('succeeded', 'failed', 'cancelled')");
    expect(code).toContain("on apiome.job (tenant_id, created_at desc) where tenant_id is not null");
    expect(code).toContain("on apiome.job_schedule (next_run_at) where enabled");
  });

  it("notifies once per statement, not per row (#7800)", () => {
    expect(code).toContain("after insert on apiome.job referencing new table as inserted_jobs for each statement");
    expect(code).toContain("pg_notify('apiome_jobs', queued_kind)");
    expect(code).not.toContain("for each row");
  });

  it("matches the reference DDL of the job contract, column for column", async () => {
    const block =
      /create table if not exists apiome\.job \((.*?)\); comment on table apiome\.job /.exec(code)?.[1] ?? "";
    const migrated = block
      .split(/,(?![^(]*\))/)
      .map((part) => part.trim())
      .map((part) => /^([a-z_]+) ([a-z]+)/.exec(part))
      .filter((m): m is RegExpExecArray => m !== null && m[1] !== "constraint")
      .map((m) => [m[1], m[2]]);
    expect(migrated).toEqual(await referenceColumns());
  });
});

describe("JOB-1.2 plan-check entries and scale rows (#7793)", () => {
  it("measures the claim, lease expiry, schedule and retention statements", async () => {
    const spec = await loadPlanCheckSpec(defaultQueriesFile());
    const names = spec.queries.map((q) => q.name).filter((n) => n.startsWith("job."));
    expect(names).toEqual([
      "job.claim",
      "job.claim_all_kinds_skip_large_tenant",
      // JOB-1.7 (#7905): GET /v1/tenants/{tenant}/jobs.
      "job.list_tenant",
      "job.list_tenant_cursor",
      "job.recover_expired_leases",
      "job.schedule_due",
      "job.prune_finished",
    ]);
    for (const q of spec.queries.filter((x) => x.name.startsWith("job."))) {
      expect(q.known, q.name).toBeUndefined();
      expect(q.allowSeqScan, q.name).toBeUndefined();
    }
  });

  it("seeds jobs and schedules in the scale profile", () => {
    expect(DEFAULT_SCALE_PARAMS.jobs).toBe(300_000);
    expect(DEFAULT_SCALE_PARAMS.jobSchedules).toBe(1_000);
    const steps = buildScaleSteps(resolveScaleParams());
    const jobs = steps.find((s) => s.name === "jobs");
    expect(jobs?.table).toBe("apiome.job");
    expect(jobs?.lastId).toBe("job:299999");
    expect(jobs?.bypassTriggers).toBe(true);
    // Due rows in the past and future ones in 2100, so `now()` splits them the same way every run.
    expect(jobs?.sql).toContain("timestamptz '2100-01-01'");
    expect(jobs?.sql).not.toMatch(/now\(\)|random\(/);
    const schedules = steps.find((s) => s.name === "job_schedules");
    expect(schedules?.table).toBe("apiome.job_schedule");
    expect(schedules?.doneSql).toContain("name = 'scale-schedule-999'");
  });
});

describe.skipIf(!SCHEMA_TEST_URL)("V496 on a migrated database", () => {
  let client: pg.Client;
  let tenantId = "";

  /** Insert one job with the given columns over sensible defaults; returns its id. */
  async function insertJob(columns: Record<string, unknown> = {}): Promise<string> {
    const row = {
      kind: "test.job",
      state: "queued",
      idempotency_key: `k-${Math.random().toString(36).slice(2)}`,
      max_attempts: 3,
      ...columns,
    };
    const names = Object.keys(row);
    const res = await client.query(
      `INSERT INTO apiome.job (${names.join(", ")}) VALUES (${names.map((_, i) => `$${i + 1}`).join(", ")}) RETURNING id`,
      Object.values(row),
    );
    return res.rows[0].id as string;
  }

  /** Run `fn` and return the SQLSTATE it failed with (or `undefined`), inside a savepoint. */
  async function sqlState(fn: () => Promise<unknown>): Promise<string | undefined> {
    await client.query("SAVEPOINT attempt");
    try {
      await fn();
      await client.query("RELEASE SAVEPOINT attempt");
      return undefined;
    } catch (err) {
      await client.query("ROLLBACK TO SAVEPOINT attempt");
      return (err as { code?: string }).code;
    }
  }

  beforeAll(async () => {
    client = new pg.Client({ connectionString: SCHEMA_TEST_URL });
    await client.connect();
  });

  afterAll(async () => {
    await client?.end();
  });

  describe("in a rolled-back transaction", () => {
    beforeEach(async () => {
      await client.query("BEGIN");
      const res = await client.query(
        "INSERT INTO apiome.tenants (name, slug) VALUES ('Job test', 'job-test-' || md5(random()::text)) RETURNING id",
      );
      tenantId = res.rows[0].id as string;
    });

    afterEach(async () => {
      await client.query("ROLLBACK");
    });

    it("refuses a state outside the contract's five", async () => {
      expect(await sqlState(() => insertJob({ state: "completed" }))).toBe("23514");
      expect(await sqlState(() => insertJob({ state: "queued" }))).toBeUndefined();
    });

    it("keeps one job per kind and idempotency key", async () => {
      await insertJob({ idempotency_key: "same" });
      expect(await sqlState(() => insertJob({ idempotency_key: "same" }))).toBe("23505");
      expect(await sqlState(() => insertJob({ idempotency_key: "same", kind: "other.job" }))).toBeUndefined();
    });

    it("requires a lease exactly while running", async () => {
      expect(await sqlState(() => insertJob({ state: "running" }))).toBe("23514");
      expect(await sqlState(() => insertJob({ state: "queued", leased_by: "w", leased_until: new Date() }))).toBe(
        "23514",
      );
      expect(
        await sqlState(() => insertJob({ state: "running", leased_by: "w", leased_until: new Date(), attempts: 1 })),
      ).toBeUndefined();
    });

    it("requires finished_at exactly in a terminal state", async () => {
      expect(await sqlState(() => insertJob({ state: "succeeded" }))).toBe("23514");
      expect(await sqlState(() => insertJob({ state: "queued", finished_at: new Date() }))).toBe("23514");
      for (const state of ["succeeded", "failed", "cancelled"]) {
        expect(await sqlState(() => insertJob({ state, finished_at: new Date() })), state).toBeUndefined();
      }
    });

    it("refuses negative attempts and a max_attempts below one", async () => {
      expect(await sqlState(() => insertJob({ attempts: -1 }))).toBe("23514");
      expect(await sqlState(() => insertJob({ max_attempts: 0 }))).toBe("23514");
      expect(await sqlState(() => insertJob({ payload_version: 0 }))).toBe("23514");
    });

    it("deletes a tenant's jobs and history with the tenant", async () => {
      const id = await insertJob({ tenant_id: tenantId });
      await client.query(
        "INSERT INTO apiome.job_history (id, kind, tenant_id, state, attempts, created_at, finished_at) VALUES (gen_random_uuid(), 'test.job', $1, 'succeeded', 1, now(), now())",
        [tenantId],
      );
      await client.query("DELETE FROM apiome.tenants WHERE id = $1", [tenantId]);
      const left = await client.query(
        "SELECT (SELECT count(*) FROM apiome.job WHERE id = $1)::int AS jobs, (SELECT count(*) FROM apiome.job_history WHERE tenant_id = $2)::int AS history",
        [id, tenantId],
      );
      expect(left.rows[0]).toEqual({ jobs: 0, history: 0 });
    });

    it("takes either an interval or a cron expression for a schedule, not both or neither", async () => {
      const insert = (interval: string | null, cron: string | null) => () =>
        client.query(
          "INSERT INTO apiome.job_schedule (name, run_interval, cron_expression, next_run_at) VALUES ($1, $2::interval, $3, now())",
          [`s-${Math.random()}`, interval, cron],
        );
      expect(await sqlState(insert("5 minutes", null))).toBeUndefined();
      expect(await sqlState(insert(null, "*/5 * * * *"))).toBeUndefined();
      expect(await sqlState(insert("5 minutes", "*/5 * * * *"))).toBe("23514");
      expect(await sqlState(insert(null, null))).toBe("23514");
      expect(await sqlState(insert("0 seconds", null))).toBe("23514");
      expect(await sqlState(insert(null, "  "))).toBe("23514");
    });

    it("prunes finished jobs older than the window into job_history, then old history", async () => {
      const old = new Date(Date.now() - 40 * 86_400_000);
      const recent = new Date();
      // Every row of this test has its own kind, and the call is limited to it, so a database that
      // already holds finished jobs (the scale profile) does not fill the batch.
      const kind = "prune.test";
      const oldDone = await insertJob({
        kind,
        tenant_id: tenantId,
        state: "failed",
        attempts: 3,
        last_error: "boom",
        result_ref: "s3://x",
        finished_at: old,
      });
      const recentDone = await insertJob({ kind, state: "succeeded", finished_at: recent });
      const queued = await insertJob({ kind, created_at: old });
      const ancientHistory = await client.query(
        "INSERT INTO apiome.job_history (id, kind, state, attempts, created_at, finished_at) VALUES (gen_random_uuid(), $1, 'succeeded', 1, now() - interval '200 days', now() - interval '200 days') RETURNING id",
        [kind],
      );

      const res = await client.query(
        "SELECT * FROM apiome.prune_finished_jobs(interval '30 days', interval '90 days', 1000, $1)",
        [kind],
      );
      expect(res.rows[0]).toEqual({ jobs_deleted: 1, history_pruned: 1 });

      const jobs = await client.query("SELECT id FROM apiome.job WHERE id = ANY($1::uuid[])", [
        [oldDone, recentDone, queued],
      ]);
      expect(jobs.rows.map((r) => r.id).sort()).toEqual([recentDone, queued].sort());
      const history = await client.query(
        "SELECT kind, tenant_id, state, attempts, last_error, result_ref FROM apiome.job_history WHERE id = $1",
        [oldDone],
      );
      expect(history.rows[0]).toEqual({
        kind,
        tenant_id: tenantId,
        state: "failed",
        attempts: 3,
        last_error: "boom",
        result_ref: "s3://x",
      });
      const gone = await client.query("SELECT 1 FROM apiome.job_history WHERE id = $1", [ancientHistory.rows[0].id]);
      expect(gone.rowCount).toBe(0);
    });

    it("keeps everything for a NULL window and limits a call to one kind", async () => {
      const old = new Date(Date.now() - 40 * 86_400_000);
      const a = await insertJob({ kind: "kind.a", state: "succeeded", finished_at: old });
      const b = await insertJob({ kind: "kind.b", state: "succeeded", finished_at: old });

      const none = await client.query("SELECT * FROM apiome.prune_finished_jobs(NULL, NULL, 1000, 'kind.a')");
      expect(none.rows[0]).toEqual({ jobs_deleted: 0, history_pruned: 0 });

      await client.query("SELECT * FROM apiome.prune_finished_jobs(interval '30 days', NULL, 1000, 'kind.a')");
      const left = await client.query("SELECT id FROM apiome.job WHERE id = ANY($1::uuid[])", [[a, b]]);
      expect(left.rows.map((r) => r.id)).toEqual([b]);
    });

    it("refuses a batch size below one", async () => {
      expect(
        await sqlState(() => client.query("SELECT * FROM apiome.prune_finished_jobs(interval '1 day', NULL, 0)")),
      ).toBe("22023");
    });
  });
});

/**
 * Tests that commit run on a scratch database of their own (RDB-26): one migrated to V495, given
 * rows, then upgraded to the head — the upgrade path of a live installation.
 */
describe.skipIf(!SCHEMA_TEST_URL)("V496 on an upgraded database", () => {
  let scriptsBefore = "";
  let database: ScratchDatabase | undefined;
  let client: pg.Client;
  let listener: pg.Client;
  let tenantId = "";
  const kinds = ["notify.a", "notify.b"];

  beforeAll(async () => {
    scriptsBefore = await fs.mkdtemp(path.join(os.tmpdir(), "apiome-v495-"));
    const files = await listMigrationFiles(SCRIPTS_DIR);
    for (const file of files.slice(0, files.indexOf(MIGRATION))) {
      await fs.copyFile(path.join(SCRIPTS_DIR, file), path.join(scriptsBefore, file));
    }
    database = await createScratchDatabase(SCHEMA_TEST_URL, "shared_job");
    await runCliJson(["migrate", "--scripts-dir", scriptsBefore, "--database-url", database.url]);
    tenantId = await withDatabase(database.url, async (c) => {
      const { rows } = await c.query(
        "INSERT INTO apiome.tenants (name, slug) VALUES ('Acme', 'acme-7900') RETURNING id",
      );
      await c.query(
        "INSERT INTO apiome.async_job (job_id, kind, tenant_slug, state, status) VALUES ('j1', 'export', 'acme-7900', 'completed', '{}')",
      );
      return rows[0].id as string;
    });
    await runCliJson(["migrate", "--database-url", database.url]);

    client = new pg.Client({ connectionString: database.url });
    await client.connect();
    listener = new pg.Client({ connectionString: database.url });
    await listener.connect();
    await listener.query("LISTEN apiome_jobs");
  }, 240_000);

  afterAll(async () => {
    await client?.end();
    await listener?.end();
    await database?.drop();
    if (scriptsBefore) await fs.rm(scriptsBefore, { recursive: true, force: true });
  });

  /** Collect the `apiome_jobs` payloads sent while `fn` runs (and shortly after). */
  async function notificationsDuring(fn: () => Promise<unknown>): Promise<string[]> {
    const seen: string[] = [];
    const onNotify = (msg: pg.Notification) => {
      if (msg.channel === "apiome_jobs") seen.push(msg.payload ?? "");
    };
    listener.on("notification", onNotify);
    try {
      await fn();
      // A round trip on the listener makes it read any notification already sent.
      await listener.query("SELECT 1");
      await new Promise((resolve) => setTimeout(resolve, 100));
    } finally {
      listener.off("notification", onNotify);
    }
    return seen.sort();
  }

  it("adds the job tables and leaves async_job and its rows alone", async () => {
    const { rows } = await client.query(
      "SELECT to_regclass('apiome.job') IS NOT NULL AS job, to_regclass('apiome.job_schedule') IS NOT NULL AS schedule, to_regclass('apiome.job_history') IS NOT NULL AS history, (SELECT state FROM apiome.async_job WHERE job_id = 'j1') AS async_state",
    );
    expect(rows[0]).toEqual({ job: true, schedule: true, history: true, async_state: "completed" });
  });

  it("sends one notification per kind for a multi-row insert", async () => {
    const seen = await notificationsDuring(() =>
      client.query(
        `INSERT INTO apiome.job (kind, state, tenant_id, idempotency_key, max_attempts)
         SELECT ($1::text[])[1 + n % 2], 'queued', $2::uuid, 'multi-' || n, 3 FROM generate_series(0, 9) AS g(n)`,
        [kinds, tenantId],
      ),
    );
    expect(seen).toEqual(kinds);
  });

  it("sends nothing when an enqueue hits an existing key", async () => {
    // The first insert's own notification is drained here, so only the second one is judged.
    await notificationsDuring(() =>
      client.query(
        "INSERT INTO apiome.job (kind, state, idempotency_key, max_attempts) VALUES ($1, 'queued', 'dup', 3)",
        [kinds[0]],
      ),
    );
    const seen = await notificationsDuring(() =>
      client.query(
        "INSERT INTO apiome.job (kind, state, idempotency_key, max_attempts) VALUES ($1, 'queued', 'dup', 3) ON CONFLICT (kind, idempotency_key) DO NOTHING",
        [kinds[0]],
      ),
    );
    expect(seen).toEqual([]);
  });

  it("does not notify for a job inserted already finished", async () => {
    const seen = await notificationsDuring(() =>
      client.query(
        "INSERT INTO apiome.job (kind, state, idempotency_key, max_attempts, finished_at) VALUES ($1, 'succeeded', 'done', 3, now())",
        [kinds[1]],
      ),
    );
    expect(seen).toEqual([]);
  });
});
