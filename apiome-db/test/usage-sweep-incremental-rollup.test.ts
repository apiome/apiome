/**
 * RDB-23 (#7792), migration V503: the usage index sweep gets V429's treatment, and presence
 * heartbeats stop rewriting unused indexes.
 *
 * Two layers:
 *   1. Structural promises of the migration (order, indexes, signatures, delete shapes, lock notes).
 *   2. Behaviour, on a migrated database:
 *      - the rollups the new functions write — one day per call, incrementally — equal, value for
 *        value, what V290's functions write for the same counts and ticks (V290's bodies are loaded
 *        from its file into pg_temp as the reference), including counts ingested by a transaction
 *        that started before the previous tick;
 *      - the purge deletes exactly the rows V290's purge deletes, in batches;
 *      - a purge with nothing to do reads index ranges only: no sequential scan of usage_hourly or
 *        usage_daily, and a handful of index tuples.
 *
 * Layer 2 needs `APIOME_DB_SCHEMA_TEST_URL` pointing at a database migrated to the current head
 * (CI's `schema` job in .github/workflows/apiome-db.yml starts one); without it the block is
 * skipped. Each test runs in a transaction that is rolled back. Locally:
 *
 *     createdb apiome_t && node dist/cli.js migrate --database-url postgresql://localhost/apiome_t
 *     APIOME_DB_SCHEMA_TEST_URL=postgresql://localhost/apiome_t yarn vitest run test/usage-sweep-incremental-rollup.test.ts
 */

import fs from "node:fs/promises";
import path from "node:path";

import pg from "pg";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V503__usage_sweep_incremental_rollup_7792.sql";
const PREVIOUS = "V502__retention_purges_7787.sql";
const V290 = "V290__usage_index_rdg_1_1.sql";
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

/** The body of one `create or replace function <name>(` … `$$ language` in collapsed code. */
function bodyOf(code: string, name: string): string {
  const start = code.indexOf(`create or replace function ${name}(`);
  expect(start, name).toBeGreaterThan(-1);
  return code.slice(start, code.indexOf("$$ language", start));
}

/** One `CREATE OR REPLACE FUNCTION <name>(` … `$$ LANGUAGE …;` statement of a migration file. */
function functionSql(sql: string, name: string): string {
  const start = sql.indexOf(`CREATE OR REPLACE FUNCTION ${name}(`);
  expect(start, name).toBeGreaterThan(-1);
  const end = sql.indexOf("$$ LANGUAGE", start);
  return sql.slice(start, sql.indexOf(";", end) + 1);
}

describe("V503: usage sweep incremental rollup", () => {
  let code = "";
  let raw = "";
  beforeAll(async () => {
    code = await codeOf(MIGRATION);
    raw = await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8");
  });

  it("follows V502", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    const previous = files.indexOf(PREVIOUS);
    expect(previous).toBeGreaterThan(-1);
    expect(files.indexOf(MIGRATION)).toBe(previous + 1);
  });

  it("sets its own search_path and states its lock impact and rollback", () => {
    expect(code).toContain("set search_path to apiome, public;");
    expect(raw).toContain("-- Lock impact:");
    expect(raw).toContain("-- Rollback notes:");
  });

  it("indexes the incremental rollup and the per-tenant purges, dropping each old index after its replacement", () => {
    for (const [create, drop] of [
      ["create index if not exists idx_usage_hourly_day_updated on usage_hourly (day, updated_at)", "drop index if exists idx_usage_hourly_day;"],
      ["create index if not exists idx_usage_field_daily_tenant_day on usage_field_daily (tenant_id, day)", "drop index if exists idx_usage_field_daily_day;"],
      ["create index if not exists idx_usage_unmatched_daily_tenant_day on usage_unmatched_daily (tenant_id, day)", "drop index if exists idx_usage_unmatched_daily_day;"],
    ]) {
      expect(code).toContain(create);
      expect(code.indexOf(drop)).toBeGreaterThan(code.indexOf(create));
    }
  });

  it("replaces rollup_usage_day's signature instead of overloading it", () => {
    expect(code).toContain("drop function if exists rollup_usage_day(date, timestamptz);");
    expect(code).toContain(
      "create or replace function rollup_usage_day( p_day date, p_now timestamptz default current_timestamp, p_since timestamptz default null )",
    );
  });

  it("finds the start day with a loose scan, not an anti-join over every hourly row", () => {
    const body = bodyOf(code, "usage_open_days");
    expect(body).toContain("with recursive hourly_days(day)");
    expect(body).toContain("where h.day > hd.day order by h.day limit 1");
    expect(bodyOf(code, "rollup_usage_days")).not.toContain("min(h.day)");
  });

  it("recomputes only the grains written since the previous rollup minus the grace", () => {
    expect(bodyOf(code, "rollup_usage_day")).toContain("a.updated_at >= $3");
    expect(bodyOf(code, "rollup_usage_open_day")).toContain("least(r.rolled_up_at, now()) - p_grace");
  });

  it("evaluates usage_retention once per purge and deletes by primary key or TID, oldest first", () => {
    const purge = bodyOf(code, "purge_usage");
    expect(purge.split("usage_retention(").length - 1).toBe(1);
    expect(purge).not.toContain("ctid in (");
    expect(purge).not.toContain("id in (");
    expect(purge.split("= any (array(").length - 1).toBe(3);
    expect(purge).toContain("order by h.hour limit v_batch");
    expect(purge).toContain("order by u.day limit v_batch");
    expect(purge).toContain("order by s.captured_at limit v_batch");
    expect(purge).toContain("d.day = h.day and d.finalized_at is not null");
    const helper = bodyOf(code, "purge_usage_tenant_days");
    expect(helper).toContain("where ctid = any (array(select row_id from doomed))");
    expect(helper).toContain("order by t.%2$i limit $3");
  });

  it("only purges the usage tables it names", () => {
    const helper = bodyOf(code, "purge_usage_tenant_days");
    expect(helper).toContain("raise exception 'purge_usage_tenant_days does not purge %'");
    expect(helper).toMatch(/format\(\$sql\$.*apiome\.%1\$i/);
  });

  it("drops the presence indexes nothing reads and leaves room for HOT heartbeats", () => {
    expect(code).toContain("drop index if exists idx_element_locks_expiry;");
    expect(code).toContain("drop index if exists idx_project_presence_seen;");
    expect(code).toContain("alter table element_locks set (fillfactor = 70);");
    expect(code).toContain("alter table project_presence set (fillfactor = 70);");
  });
});

/** The usage_daily columns compared between the V290 and V503 functions (all but id and computed_at). */
const DAILY_COLUMNS =
  "tenant_id, project_id, source_id, environment, day, version_record_id, operation_key, status_code, " +
  "consumer_binding_id, calls, latency_buckets, latency_sum_ms, latency_max_ms, auth_present_calls, " +
  "auth_unknown_calls, versioned_calls, version_unknown_calls, https_calls, request_bytes, response_bytes";

/** `sum((e.b = i)::int)` for each of the twelve latency buckets. */
const BUCKET_SUMS = Array.from({ length: 12 }, (_, i) => `sum((e.b = ${i + 1})::int)`).join(", ");

interface Seed {
  tenant: string;
  project: string;
  source: string;
}

describe.skipIf(!SCHEMA_TEST_URL)("V503 on a migrated database", () => {
  let client: pg.Client;
  let user = "";
  let free: Seed;
  let short: Seed;
  let forever: Seed;
  const version = "00000000-0000-4000-8000-00000000b001";
  const consumer = "00000000-0000-4000-8000-00000000c001";

  beforeAll(async () => {
    client = new pg.Client({ connectionString: SCHEMA_TEST_URL });
    await client.connect();
  });
  afterAll(async () => {
    await client.end();
  });

  beforeEach(async () => {
    await client.query("BEGIN");
    // The rollup bookkeeping is global (per day, not per tenant): start from empty tables.
    await client.query(
      "DELETE FROM apiome.usage_hourly; DELETE FROM apiome.usage_daily; DELETE FROM apiome.usage_rollup_days; " +
        "DELETE FROM apiome.usage_field_daily; DELETE FROM apiome.usage_unmatched_daily; " +
        "DELETE FROM apiome.usage_ingest_batch; DELETE FROM apiome.usage_sample",
    );
    const tag = Math.random().toString(36).slice(2, 10);
    user = (
      await client.query("INSERT INTO apiome.users (name, email, password) VALUES ('Sweep', $1, 'x') RETURNING id", [
        `usage-sweep-${tag}@apiome.local`,
      ])
    ).rows[0].id as string;
    free = await addTenant(null);
    short = await addTenant({ hourly: 2, rollup: 3 });
    forever = await addTenant({ hourly: -1, rollup: -1 });
    await loadLegacyFunctions();
  });
  afterEach(async () => {
    await client.query("ROLLBACK");
  });

  /** A tenant (no license: Free, 7 / 90 days; or the given retention) with one project and source. */
  async function addTenant(days: { hourly: number; rollup: number } | null): Promise<Seed> {
    const tag = Math.random().toString(36).slice(2, 10);
    const tenant = (
      await client.query("INSERT INTO apiome.tenants (name, slug) VALUES ('Usage', $1) RETURNING id", [`usage-${tag}`])
    ).rows[0].id as string;
    await client.query("DELETE FROM apiome.tenant_licenses WHERE tenant_id = $1", [tenant]);
    if (days !== null) {
      const license = (
        await client.query(
          `INSERT INTO apiome.licenses (name, license_type, seats) VALUES ($1, 'paid', $2::jsonb) RETURNING id`,
          [`usage ${tag}`, JSON.stringify({ usage_hourly_retention_days: days.hourly, usage_rollup_retention_days: days.rollup })],
        )
      ).rows[0].id as string;
      await client.query("INSERT INTO apiome.tenant_licenses (tenant_id, license_id) VALUES ($1, $2)", [tenant, license]);
    }
    const project = (
      await client.query("INSERT INTO apiome.projects (tenant_id, creator_id, name, slug) VALUES ($1, $2, 'Usage', $3) RETURNING id", [
        tenant,
        user,
        `usage-${tag}`,
      ])
    ).rows[0].id as string;
    const source = (
      await client.query("INSERT INTO apiome.usage_source (tenant_id, project_id, kind) VALUES ($1, $2, 'otlp') RETURNING id", [
        tenant,
        project,
      ])
    ).rows[0].id as string;
    return { tenant, project, source };
  }

  /** V290's rollup and purge functions, renamed into pg_temp, as the reference implementation. */
  async function loadLegacyFunctions(): Promise<void> {
    const sql = await fs.readFile(path.join(SCRIPTS_DIR, V290), "utf8");
    for (const name of ["rollup_usage_day", "rollup_usage_days", "purge_usage"]) {
      const statement = functionSql(sql, name)
        .replace(`CREATE OR REPLACE FUNCTION ${name}(`, `CREATE OR REPLACE FUNCTION pg_temp.legacy_${name}(`)
        .replaceAll("apiome.rollup_usage_day(", "pg_temp.legacy_rollup_usage_day(");
      await client.query(statement);
    }
  }

  /**
   * `n` calls spread evenly over [from, to) for one tenant, ingested at `ingestedAt` (updated_at),
   * added into usage_hourly the way ingest does (an upsert that adds to an existing grain). Four
   * operations and statuses, a version and a consumer on some grains, latencies and sizes that vary.
   */
  async function addHours(seed: Seed, from: string, to: string, n: number, ingestedAt: string): Promise<void> {
    await client.query(
      `INSERT INTO apiome.usage_hourly AS h (
         tenant_id, project_id, source_id, environment, hour, version_record_id, operation_key,
         status_code, consumer_binding_id, calls, latency_buckets, latency_sum_ms, latency_max_ms,
         auth_present_calls, https_calls, request_bytes, response_bytes, updated_at)
       SELECT $1, $2, $3, 'prod', e.hour, e.version_record_id, e.operation_key, e.status_code,
              e.consumer_binding_id, count(*), ARRAY[${BUCKET_SUMS}]::BIGINT[], sum(e.latency),
              max(e.latency), sum(e.auth), sum(e.https), sum(e.req), sum(e.resp), $7::timestamptz
       FROM (
         SELECT to_timestamp(floor(extract(epoch FROM $4::timestamptz + (($5::timestamptz - $4::timestamptz) * g / $6)) / 3600) * 3600) AS hour,
                CASE WHEN g % 3 = 0 THEN NULL ELSE $8::uuid END AS version_record_id,
                '/paths/~1op' || (g % 4) || '/get' AS operation_key,
                (ARRAY[200, 201, 404, 503])[1 + (g / 4) % 4] AS status_code,
                CASE WHEN g % 5 = 0 THEN $9::uuid END AS consumer_binding_id,
                1 + (g * 7) % 12 AS b,
                (g * 7919) % 2003 AS latency,
                g % 2 AS auth,
                (g % 3 = 0)::int AS https,
                (g * 31) % 4096 AS req,
                (g * 17) % 65536 AS resp
         FROM generate_series(0, $6 - 1) g
       ) e
       GROUP BY e.hour, e.version_record_id, e.operation_key, e.status_code, e.consumer_binding_id
       ON CONFLICT ON CONSTRAINT usage_hourly_grain_uq DO UPDATE SET
         calls = h.calls + EXCLUDED.calls,
         latency_buckets = apiome.usage_buckets_add(h.latency_buckets, EXCLUDED.latency_buckets),
         latency_sum_ms = h.latency_sum_ms + EXCLUDED.latency_sum_ms,
         latency_max_ms = GREATEST(h.latency_max_ms, EXCLUDED.latency_max_ms),
         auth_present_calls = h.auth_present_calls + EXCLUDED.auth_present_calls,
         https_calls = h.https_calls + EXCLUDED.https_calls,
         request_bytes = h.request_bytes + EXCLUDED.request_bytes,
         response_bytes = h.response_bytes + EXCLUDED.response_bytes,
         updated_at = EXCLUDED.updated_at`,
      [seed.tenant, seed.project, seed.source, from, to, n, ingestedAt, version, consumer],
    );
  }

  /** usage_daily and usage_rollup_days, comparable across runs. */
  async function rollups(): Promise<{ daily: unknown[]; days: unknown[] }> {
    const daily = await client.query(
      `SELECT ${DAILY_COLUMNS.replace("day,", "day::text,")} FROM apiome.usage_daily ORDER BY ${DAILY_COLUMNS}`,
    );
    const days = await client.query("SELECT day::text, rolled_up_at, finalized_at FROM apiome.usage_rollup_days ORDER BY day");
    return { daily: daily.rows, days: days.rows };
  }

  /** What apiome-rest's sweep does for its rollups: one call per open day. */
  async function rollUpLikeTheSweep(now: string, grace = "6 hours"): Promise<number> {
    const days = await client.query("SELECT d::text AS d FROM apiome.usage_open_days($1) d", [now]);
    for (const row of days.rows) {
      await client.query("SELECT apiome.rollup_usage_open_day($1, $2, $3)", [row.d, now, grace]);
    }
    return days.rowCount ?? 0;
  }

  async function seedHistory(): Promise<void> {
    await addHours(free, "2026-06-01T00:00:00Z", "2026-06-15T09:00:00Z", 3000, "2026-06-15T09:30:00Z");
    await addHours(short, "2026-06-10T00:00:00Z", "2026-06-15T09:00:00Z", 1000, "2026-06-15T09:30:00Z");
    await addHours(forever, "2026-06-05T00:00:00Z", "2026-06-15T09:00:00Z", 1000, "2026-06-15T09:30:00Z");
  }

  /**
   * Three ticks over a day and a half, with counts ingested between them — including counts added to
   * grains the previous tick already rolled up, and a transaction that started before a tick but
   * committed after it (updated_at before the tick).
   */
  async function scenario(rollUp: (now: string) => Promise<unknown>): Promise<{ daily: unknown[]; days: unknown[] }> {
    await rollUp("2026-06-15T10:00:00Z");
    await addHours(short, "2026-06-15T08:00:00Z", "2026-06-15T09:00:00Z", 40, "2026-06-15T09:58:00Z");
    await addHours(free, "2026-06-15T07:00:00Z", "2026-06-15T13:00:00Z", 400, "2026-06-15T12:55:00Z");
    await addHours(short, "2026-06-15T12:00:00Z", "2026-06-15T13:00:00Z", 50, "2026-06-15T12:58:00Z");
    await rollUp("2026-06-15T13:00:00Z");
    await addHours(forever, "2026-06-15T23:00:00Z", "2026-06-16T05:00:00Z", 300, "2026-06-16T05:10:00Z");
    await rollUp("2026-06-16T07:00:00Z");
    return rollups();
  }

  it("writes the same rollups as V290, value for value, over incremental ticks", async () => {
    await seedHistory();
    await client.query("SAVEPOINT before_ticks");
    const legacy = await scenario((now) => client.query("SELECT pg_temp.legacy_rollup_usage_days($1, INTERVAL '6 hours')", [now]));
    await client.query("ROLLBACK TO SAVEPOINT before_ticks");
    const sweep = await scenario(rollUpLikeTheSweep);
    await client.query("ROLLBACK TO SAVEPOINT before_ticks");
    const wrapper = await scenario((now) => client.query("SELECT apiome.rollup_usage_days($1, INTERVAL '6 hours')", [now]));

    expect(legacy.daily.length).toBeGreaterThan(100);
    expect(sweep).toEqual(legacy);
    expect(wrapper).toEqual(legacy);
  });

  it("recomputes only the grains written since the previous rollup minus the grace", async () => {
    await addHours(free, "2026-06-15T00:00:00Z", "2026-06-15T09:00:00Z", 600, "2026-06-15T09:00:00Z");
    await addHours(short, "2026-06-15T00:00:00Z", "2026-06-15T02:00:00Z", 60, "2026-06-15T02:00:00Z");
    await rollUpLikeTheSweep("2026-06-15T10:00:00Z");
    await addHours(free, "2026-06-15T10:00:00Z", "2026-06-15T11:00:00Z", 30, "2026-06-15T10:59:00Z");
    await rollUpLikeTheSweep("2026-06-15T11:00:00Z");

    const stamps = await client.query(
      "SELECT tenant_id, max(computed_at) AS computed_at FROM apiome.usage_daily WHERE day = '2026-06-15' GROUP BY tenant_id",
    );
    const byTenant = Object.fromEntries(stamps.rows.map((row) => [row.tenant_id, (row.computed_at as Date).toISOString()]));
    expect(byTenant[free.tenant]).toBe("2026-06-15T11:00:00.000Z");
    // The short tenant was last written at 02:00, before 10:00 − 6 h: its grains were left as they were.
    expect(byTenant[short.tenant]).toBe("2026-06-15T10:00:00.000Z");
  });

  it("finds the open days from the newest finalized day, reaching back to any hourly day not finalized", async () => {
    expect((await client.query("SELECT count(*)::int AS n FROM apiome.usage_open_days('2026-06-15T10:00:00Z')")).rows[0].n).toBe(0);
    await addHours(free, "2026-06-12T00:00:00Z", "2026-06-15T09:00:00Z", 300, "2026-06-15T09:00:00Z");
    const first = await client.query("SELECT d::text AS d FROM apiome.usage_open_days('2026-06-15T10:00:00Z') d");
    expect(first.rows.map((row) => row.d)).toEqual(["2026-06-12", "2026-06-13", "2026-06-14", "2026-06-15"]);

    await rollUpLikeTheSweep("2026-06-15T10:00:00Z");
    const next = await client.query("SELECT d::text AS d FROM apiome.usage_open_days('2026-06-15T11:00:00Z') d");
    expect(next.rows.map((row) => row.d)).toEqual(["2026-06-15"]);

    // Counts ingested late for a day before every rolled-up day are still found.
    await addHours(free, "2026-06-02T00:00:00Z", "2026-06-02T01:00:00Z", 3, "2026-06-15T10:30:00Z");
    const reach = await client.query("SELECT min(d)::text AS d FROM apiome.usage_open_days('2026-06-15T11:00:00Z') d");
    expect(reach.rows[0].d).toBe("2026-06-02");
  });

  /** One row a day for `days` days back from 2026-06-15 in each rollup-retention table, per tenant. */
  async function addDailyHistory(days: number): Promise<void> {
    for (const seed of [free, short, forever]) {
      await client.query(
        `INSERT INTO apiome.usage_field_daily (tenant_id, project_id, source_id, environment, day, operation_key,
           direction, status_code, pointer, calls_with_field, calls_sampled)
         SELECT $1, $2, $3, 'prod', date '2026-06-15' - g, '/paths/~1op/get', 'request', 200, '/name', 1, 2
         FROM generate_series(0, $4 - 1) g`,
        [seed.tenant, seed.project, seed.source, days],
      );
      await client.query(
        `INSERT INTO apiome.usage_unmatched_daily (tenant_id, project_id, source_id, environment, day, method,
           path_template, calls, first_seen_at, last_seen_at, calls_2xx)
         SELECT $1, $2, $3, 'prod', date '2026-06-15' - g, 'GET', '/unknown', 3,
                (date '2026-06-15' - g)::timestamp AT TIME ZONE 'UTC', (date '2026-06-15' - g)::timestamp AT TIME ZONE 'UTC', 3
         FROM generate_series(0, $4 - 1) g`,
        [seed.tenant, seed.project, seed.source, days],
      );
      await client.query(
        `INSERT INTO apiome.usage_ingest_batch (tenant_id, source_id, received_at, received, accepted, sampled_out,
           unmatched, rejected, batch_digest)
         SELECT $1, $2, ((date '2026-06-15' - g)::timestamp AT TIME ZONE 'UTC') + INTERVAL '12 hours', 4, 4, 0, 0, 0,
                md5($1::uuid::text || g) || md5(g || $1::uuid::text)
         FROM generate_series(0, $3 - 1) g`,
        [seed.tenant, seed.source, days],
      );
      await client.query(
        `INSERT INTO apiome.usage_sample (tenant_id, project_id, source_id, environment, captured_at, status_code, exchange)
         SELECT $1, $2, $3, 'prod', TIMESTAMPTZ '2026-06-16T06:00:00Z' - g * INTERVAL '1 day', 200, '{}'::jsonb
         FROM generate_series(0, 11) g`,
        [seed.tenant, seed.project, seed.source],
      );
    }
  }

  /** Every row of the six purged tables, keyed so two runs compare. */
  async function retained(): Promise<Record<string, string[]>> {
    const keys: Record<string, string> = {
      usage_hourly: "id::text",
      usage_daily: "id::text",
      usage_sample: "id::text",
      usage_ingest_batch: "id::text",
      usage_field_daily: "tenant_id::text || ' ' || day::text",
      usage_unmatched_daily: "tenant_id::text || ' ' || day::text",
    };
    const out: Record<string, string[]> = {};
    for (const [table, key] of Object.entries(keys)) {
      out[table] = (await client.query(`SELECT ${key} AS k FROM apiome.${table} ORDER BY 1`)).rows.map((row) => row.k as string);
    }
    return out;
  }

  it("purges exactly V290's rows, batch by batch, oldest first", async () => {
    await seedHistory();
    await addDailyHistory(100);
    const now = "2026-06-16T07:00:00Z";
    await rollUpLikeTheSweep(now);

    await client.query("SAVEPOINT before_purge");
    await client.query("SELECT pg_temp.legacy_purge_usage($1, 1000000)", [now]);
    const legacyKept = await retained();
    await client.query("ROLLBACK TO SAVEPOINT before_purge");

    const passes: Record<string, number>[] = [];
    for (;;) {
      const purged = (await client.query("SELECT apiome.purge_usage($1, 40) AS p", [now])).rows[0].p as Record<string, number>;
      passes.push(purged);
      if (Object.values(purged).every((n) => n < 40)) break;
    }
    const kept = await retained();
    expect(kept).toEqual(legacyKept);
    expect(passes.length).toBeGreaterThan(2);
    expect(passes[0].hourly).toBe(40);

    const oldest = await client.query("SELECT tenant_id, min(hour) AS oldest FROM apiome.usage_hourly GROUP BY tenant_id");
    const oldestBy = Object.fromEntries(oldest.rows.map((row) => [row.tenant_id, (row.oldest as Date).toISOString()]));
    expect(oldestBy[free.tenant] >= "2026-06-09T07:00:00.000Z").toBe(true);
    expect(oldestBy[short.tenant] >= "2026-06-14T07:00:00.000Z").toBe(true);
    expect(oldestBy[forever.tenant] < "2026-06-06T00:00:00.000Z").toBe(true);
    const fields = await client.query("SELECT tenant_id, min(day)::text AS oldest FROM apiome.usage_field_daily GROUP BY tenant_id");
    const fieldsBy = Object.fromEntries(fields.rows.map((row) => [row.tenant_id, row.oldest as string]));
    expect(fieldsBy[free.tenant]).toBe("2026-03-18");
    expect(fieldsBy[short.tenant]).toBe("2026-06-13");
    expect(fieldsBy[forever.tenant]).toBe("2026-03-08");
  });

  it("never purges an hourly row of a day that is not finalized", async () => {
    await addHours(short, "2026-06-10T00:00:00Z", "2026-06-11T00:00:00Z", 100, "2026-06-11T00:00:00Z");
    // Nothing rolled up yet: no day is final.
    expect((await client.query("SELECT apiome.purge_usage('2026-06-20T00:00:00Z', 1000) AS p")).rows[0].p.hourly).toBe(0);
  });

  it("refuses to purge a table that is not a usage day table", async () => {
    await client.query("SAVEPOINT refused");
    await expect(client.query("SELECT apiome.purge_usage_tenant_days('users', ARRAY[]::uuid[], ARRAY[]::date[], 1)")).rejects.toThrow(
      /does not purge users/,
    );
    await client.query("ROLLBACK TO SAVEPOINT refused");
  });

  it("reads index ranges only when there is nothing to purge", async () => {
    await seedHistory();
    const now = "2026-06-16T07:00:00Z";
    await rollUpLikeTheSweep(now);
    for (;;) {
      const purged = (await client.query("SELECT apiome.purge_usage($1, 1000000) AS p", [now])).rows[0].p as Record<string, number>;
      if (Object.values(purged).every((n) => n === 0)) break;
    }
    const tables = ["usage_hourly", "usage_daily"];
    for (const table of tables) {
      await client.query(`ANALYZE apiome.${table}`);
    }
    const stats = async () =>
      Object.fromEntries(
        (
          await client.query(
            "SELECT relname, seq_scan, coalesce(idx_tup_fetch, 0) + 0 AS fetched FROM pg_stat_xact_user_tables WHERE schemaname = 'apiome' AND relname = ANY($1)",
            [tables],
          )
        ).rows.map((row) => [row.relname, { seq: Number(row.seq_scan), fetched: Number(row.fetched) }]),
      );
    const before = await stats();
    await client.query("SELECT count(*) FROM apiome.usage_open_days($1)", [now]);
    expect((await client.query("SELECT apiome.purge_usage($1, 10000) AS p", [now])).rows[0].p).toEqual({
      hourly: 0,
      samples: 0,
      daily: 0,
      fields: 0,
      unmatched: 0,
      batches: 0,
    });
    const after = await stats();
    for (const table of tables) {
      const was = before[table] ?? { seq: 0, fetched: 0 };
      const is = after[table] ?? { seq: 0, fetched: 0 };
      expect(is.seq - was.seq, `${table} sequential scans`).toBe(0);
    }
    // Loose scans: a few index descents per retained day and per (tenant, project), not a pass over the rows.
    const hourly = (await client.query("SELECT count(*)::int AS n FROM apiome.usage_hourly")).rows[0].n as number;
    expect(hourly).toBeGreaterThan(1000);
    expect(after.usage_hourly.fetched - (before.usage_hourly?.fetched ?? 0)).toBeLessThan(100);
  });
});
