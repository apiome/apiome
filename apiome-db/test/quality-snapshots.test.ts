/**
 * QOT-1.1 (#7923), migration V506: quality history on the server.
 *
 * Two layers:
 *   1. Structural promises of the migration: it follows V505, sets its search path, creates
 *      apiome.quality_snapshot with the columns apiome-rest writes and the keyset indexes its reads
 *      use, backfills idempotently with source 'backfill' and unknown rule versions, and adds a
 *      batched, clamped purge that keeps each version's newest snapshot; the plan-check entries
 *      are listed.
 *   2. Behaviour, on a migrated database:
 *      - the backfill writes one snapshot per scored live version, from versions.quality_*, and a
 *        second run writes nothing;
 *      - the check constraints refuse an unknown source, a score out of range and a bad grade;
 *      - the purge deletes old snapshots oldest first and never a version's newest one;
 *      - deleting the version deletes its history.
 *
 * Layer 2 needs `APIOME_DB_SCHEMA_TEST_URL` pointing at a database migrated to the current head
 * (CI's `schema` job starts one); without it the block is skipped. Each test runs in a transaction
 * that is rolled back.
 */

import fs from "node:fs/promises";
import path from "node:path";

import pg from "pg";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";
import { defaultQueriesFile, loadPlanCheckSpec } from "../src/plan-check.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V506__quality_snapshots_7923.sql";
const PREVIOUS = "V505__pact_capture_field_usage_tenant_key_8082.sql";
const SCHEMA_TEST_URL = process.env.APIOME_DB_SCHEMA_TEST_URL?.trim() ?? "";

/** The migration's SQL with `--` comments stripped and whitespace collapsed, lower-cased. */
async function code(): Promise<string> {
  const sql = await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8");
  return sql
    .split("\n")
    .map((line) => line.split("--")[0])
    .join("\n")
    .replace(/\s+/g, " ")
    .toLowerCase();
}

/** The backfill statement as the migration runs it. */
async function backfillSql(): Promise<string> {
  const sql = await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8");
  const start = sql.indexOf("INSERT INTO apiome.quality_snapshot");
  return sql.slice(start, sql.indexOf(";", sql.indexOf("NOT EXISTS (SELECT 1 FROM apiome.quality_snapshot", start)) + 1);
}

describe("V506: quality snapshots", () => {
  let sql = "";
  beforeAll(async () => {
    sql = await code();
  });

  it("follows V505 and sets its own search path", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files.indexOf(MIGRATION)).toBe(files.indexOf(PREVIOUS) + 1);
    expect(sql).toMatch(/^\s*set search_path to apiome, public;/);
  });

  it("creates the table apiome-rest writes, with its checks", () => {
    expect(sql).toContain("create table if not exists apiome.quality_snapshot (");
    for (const column of [
      "tenant_id uuid not null references apiome.tenants (id) on delete cascade",
      "project_id uuid not null references apiome.projects (id) on delete cascade",
      "version_id uuid not null references apiome.versions (id) on delete cascade",
      "taken_at timestamptz not null default now()",
      "actor_id uuid references apiome.users (id) on delete set null",
      "score smallint not null",
      "axis_scores jsonb not null default '{}'::jsonb",
      "severity_counts jsonb not null default '{}'::jsonb",
      "rule_counts jsonb not null default '{}'::jsonb",
      "style_guide_revision_id uuid",
      "policy_version_id uuid",
      "rules_versions_known boolean not null default true",
      "coverage jsonb",
      "incomplete boolean not null default false",
    ]) {
      expect(sql, column).toContain(column);
    }
    expect(sql).toContain(
      "check (source in ('import', 'edit', 'publish', 'scheduled', 'ci', 'repository', 'backfill'))",
    );
    expect(sql).toContain("check (score between 0 and 100)");
    expect(sql).toContain("check (grade in ('a', 'b', 'c', 'd', 'f'))");
  });

  it("indexes the three keyset reads, the purge and the actor foreign key", () => {
    expect(sql).toContain("on apiome.quality_snapshot (project_id, taken_at desc, id desc)");
    expect(sql).toContain("on apiome.quality_snapshot (tenant_id, taken_at desc, id desc)");
    expect(sql).toContain("on apiome.quality_snapshot (version_id, taken_at desc, id desc)");
    expect(sql).toContain("on apiome.quality_snapshot (taken_at)");
    expect(sql).toContain("on apiome.quality_snapshot (actor_id) where actor_id is not null");
  });

  it("backfills idempotently, as 'backfill' with unknown rule versions and no coverage", async () => {
    const backfill = (await backfillSql()).toLowerCase();
    expect(backfill).toContain("'backfill'");
    expect(backfill).toContain("where v.quality_score is not null");
    expect(backfill).toContain("and v.deleted_at is null");
    expect(backfill).toContain("not exists (select 1 from apiome.quality_snapshot s where s.version_id = v.id)");
    // rules_versions_known = false, coverage = NULL, incomplete = false, in that order.
    expect(backfill.replace(/\s+/g, " ")).toMatch(/false, null, false from apiome\.versions v/);
  });

  it("purges in batches, clamps the retention and keeps each version's newest snapshot", () => {
    const start = sql.indexOf("create or replace function purge_quality_snapshots(");
    const body = sql.slice(start, sql.indexOf("$$ language", start));
    expect(body).toContain("p_retention_days integer default 730");
    expect(body).toContain("greatest(p_retention_days, 1)");
    expect(body).toContain("limit greatest(p_batch, 1)");
    expect(body).toContain("order by s.taken_at");
    expect(body).toContain("(newer.taken_at, newer.id) > (s.taken_at, s.id)");
  });

  it("lists its reads and the purge's batch in the plan check", async () => {
    const spec = await loadPlanCheckSpec(defaultQueriesFile());
    const names = spec.queries.map((q) => q.name);
    for (const name of [
      "rest.quality_history_project",
      "rest.quality_history_tenant",
      "rest.quality_as_of",
      "quality.purge_snapshots_batch",
    ]) {
      expect(names, name).toContain(name);
    }
  });
});

describe.skipIf(!SCHEMA_TEST_URL)("V506 on a migrated database", () => {
  let client: pg.Client;
  let tenant = "";
  let project = "";
  let version = "";

  beforeAll(async () => {
    client = new pg.Client({ connectionString: SCHEMA_TEST_URL });
    await client.connect();
  });
  afterAll(async () => {
    await client.end();
  });

  beforeEach(async () => {
    await client.query("BEGIN");
    const tag = Math.random().toString(36).slice(2, 10);
    tenant = (
      await client.query("INSERT INTO apiome.tenants (name, slug) VALUES ('Quality', $1) RETURNING id", [`quality-${tag}`])
    ).rows[0].id as string;
    const user = (
      await client.query("INSERT INTO apiome.users (name, email, password) VALUES ('Quality', $1, 'x') RETURNING id", [
        `quality-${tag}@apiome.local`,
      ])
    ).rows[0].id as string;
    project = (
      await client.query(
        "INSERT INTO apiome.projects (tenant_id, creator_id, name, slug) VALUES ($1, $2, 'Quality', $3) RETURNING id",
        [tenant, user, `quality-${tag}`],
      )
    ).rows[0].id as string;
    version = (
      await client.query(
        `INSERT INTO apiome.versions (project_id, creator_id, version_id, description, quality_score, quality_grade,
                                      quality_report_fingerprint, quality_report)
         VALUES ($1, $2, '1.0.0', 'Quality', 84, 'B', 'fp-1', $3::jsonb) RETURNING id`,
        [
          project,
          user,
          JSON.stringify({
            categories: [{ name: "naming", score: 90 }, { name: "documentation", score: 70 }],
            severity_counts: { error: 0, warning: 3 },
            rule_hits: { "naming.property-name": 3 },
            source_fingerprint: "sha256:abc",
          }),
        ],
      )
    ).rows[0].id as string;
    // A version without a score is not backfilled.
    await client.query(
      "INSERT INTO apiome.versions (project_id, creator_id, version_id, description) VALUES ($1, $2, '2.0.0', 'Unscored')",
      [project, user],
    );
  });
  afterEach(async () => {
    await client.query("ROLLBACK");
  });

  it("backfills one snapshot per scored version, once", async () => {
    const backfill = await backfillSql();
    await client.query(backfill);
    await client.query(backfill);
    const rows = (await client.query("SELECT * FROM apiome.quality_snapshot WHERE project_id = $1", [project])).rows;
    expect(rows).toHaveLength(1);
    const [row] = rows;
    expect(row.version_id).toBe(version);
    expect(row.tenant_id).toBe(tenant);
    expect(row.source).toBe("backfill");
    expect([row.score, row.grade]).toEqual([84, "B"]);
    expect(row.axis_scores).toEqual({ naming: 90, documentation: 70 });
    expect(row.severity_counts).toEqual({ error: 0, warning: 3 });
    expect(row.rule_counts).toEqual({ "naming.property-name": 3 });
    expect(row.source_fingerprint).toBe("sha256:abc");
    expect(row.rules_versions_known).toBe(false);
    expect(row.coverage).toBeNull();
  });

  it("refuses an unknown source, a score out of range and a bad grade", async () => {
    for (const [source, score, grade] of [
      ["nightly", 50, "D"],
      ["edit", 101, "A"],
      ["edit", 50, "E"],
    ] as const) {
      await client.query("SAVEPOINT bad_row");
      await expect(
        client.query(
          "INSERT INTO apiome.quality_snapshot (tenant_id, project_id, version_id, source, score, grade) VALUES ($1, $2, $3, $4, $5, $6)",
          [tenant, project, version, source, score, grade],
        ),
      ).rejects.toThrow(/quality_snapshot_/);
      await client.query("ROLLBACK TO SAVEPOINT bad_row");
    }
  });

  it("purges old snapshots oldest first and keeps each version's newest", async () => {
    const now = "2026-12-24T00:00:00Z";
    for (const daysAgo of [1000, 900, 800]) {
      await client.query(
        `INSERT INTO apiome.quality_snapshot (tenant_id, project_id, version_id, taken_at, source, score, grade)
         VALUES ($1, $2, $3, $4::timestamptz - $5 * interval '1 day', 'edit', 70, 'C')`,
        [tenant, project, version, now, daysAgo],
      );
    }
    const first = (await client.query("SELECT apiome.purge_quality_snapshots(730, 1, $1) AS n", [now])).rows[0].n;
    expect(first).toBe(1);
    const second = (await client.query("SELECT apiome.purge_quality_snapshots(730, 100, $1) AS n", [now])).rows[0].n;
    expect(second).toBe(1);
    const left = (
      await client.query("SELECT taken_at FROM apiome.quality_snapshot WHERE version_id = $1", [version])
    ).rows;
    expect(left).toHaveLength(1);
    expect(new Date(left[0].taken_at).toISOString()).toBe(
      new Date(Date.parse(now) - 800 * 86_400_000).toISOString(),
    );
    const clamped = (await client.query("SELECT apiome.purge_quality_snapshots(-5, 100, $1) AS n", [now])).rows[0].n;
    expect(clamped).toBe(0);
  });

  it("deletes a version's history with the version", async () => {
    await client.query(
      "INSERT INTO apiome.quality_snapshot (tenant_id, project_id, version_id, source, score, grade) VALUES ($1, $2, $3, 'import', 90, 'A')",
      [tenant, project, version],
    );
    await client.query("DELETE FROM apiome.versions WHERE id = $1", [version]);
    const left = (await client.query("SELECT 1 FROM apiome.quality_snapshot WHERE version_id = $1", [version])).rows;
    expect(left).toHaveLength(0);
  });
});
