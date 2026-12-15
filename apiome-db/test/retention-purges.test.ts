/**
 * RDB-18 (#7787), migration V500: retention that runs.
 *
 * Two layers:
 *   1. Structural promises of the migration: order, conventions, every purge batched and clamped,
 *      the old signatures replaced (not overloaded), the indexes, the retired sign-up tables
 *      dropped without CASCADE, and the plan-check entries.
 *   2. Behaviour, on a migrated database:
 *      - the regression the ticket reports: a negative retention made the old
 *        purge_preservation_claims (V184's body, loaded into pg_temp) delete every soft-deleted
 *        claim; the new one keeps everything inside one day;
 *      - each purge deletes only rows past its window, oldest first, at most a batch a call;
 *      - a closed webhook delivery is scrubbed of its body and URL token, an open one is not;
 *      - the sign-up queue tables are gone.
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
const MIGRATION = "V500__retention_purges_7787.sql";
const PREVIOUS = "V499__style_guide_builtin_reseed_without_data_contract_8016.sql";
const V184 = "V184__preservation_envelope_2352.sql";
const SCHEMA_TEST_URL = process.env.APIOME_DB_SCHEMA_TEST_URL?.trim() ?? "";

/** Purges that take `(p_retention_days, p_batch, p_now)`, with the column each orders by. */
const AGE_PURGES: Readonly<Record<string, string>> = {
  purge_verification_evidence: "created_at",
  purge_verification_target_audit: "created_at",
  purge_payload_analysis: "created_at",
  purge_conversion_evidence_snapshots: "created_at",
  purge_preservation_claims: "deleted_at",
  purge_provider_verification_reports: "created_at",
  purge_verification_schedule_runs: "created_at",
  purge_security_probe_reports: "created_at",
  purge_export_git_delivery_runs: "started_at",
  purge_export_webhook_delivery_runs: "started_at",
  purge_export_object_storage_delivery_runs: "started_at",
  purge_export_auto_runs: "created_at",
  purge_portal_magic_links: "expires_at",
  purge_portal_reader_sessions: "expires_at",
  purge_email_verification_tokens: "expires_at",
};

/** The nine purges that existed before V500 and the signature each had. */
const REPLACED: Readonly<Record<string, string>> = {
  purge_verification_evidence: "integer",
  purge_verification_target_audit: "integer",
  purge_payload_analysis: "integer",
  purge_conversion_evidence_snapshots: "integer",
  purge_preservation_claims: "integer",
  purge_mock_capture_exchanges: "",
  purge_provider_verification_reports: "integer",
  purge_verification_schedule_runs: "integer",
  purge_security_probe_reports: "integer",
};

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

/** The text of one function in `code`, from its CREATE to its `$$ language`. */
function bodyOf(code: string, name: string): string {
  const start = code.indexOf(`create or replace function ${name}(`);
  expect(start, name).toBeGreaterThan(-1);
  return code.slice(start, code.indexOf("$$ language", start));
}

describe("V500: retention purges (#7787)", () => {
  let code = "";
  let raw = "";
  beforeAll(async () => {
    code = await codeOf(MIGRATION);
    raw = (await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8")).toLowerCase();
  });

  it("follows V499 in order", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files.indexOf(MIGRATION)).toBe(files.indexOf(PREVIOUS) + 1);
  });

  it("sets its own search_path and states its lock impact and rollback", () => {
    expect(code).toContain("set search_path to apiome, public");
    expect(code.indexOf("set search_path to apiome, public")).toBeLessThan(code.indexOf("create index"));
    expect(raw).toContain("lock impact:");
    expect(raw).toContain("rollback notes:");
  });

  it("bounds every age-ordered purge by a batch, oldest first, with a retention of at least a day", () => {
    for (const [name, column] of Object.entries(AGE_PURGES)) {
      const body = bodyOf(code, name);
      expect(body, name).toContain("p_batch integer default 10000");
      expect(body, name).toContain("p_now timestamptz default current_timestamp");
      expect(body, name).toContain("p_now - (greatest(p_retention_days, 1) * interval '1 day')");
      expect(body, name).toContain("limit greatest(p_batch, 1)");
      expect(body, name).toMatch(new RegExp(`order by [a-z]+\\.${column} limit`));
      // No cutoff may be built from the raw argument: that is what deleted everything.
      expect(body.replaceAll("greatest(p_retention_days, 1)", ""), name).not.toContain("p_retention_days *");
      expect(body, name).not.toContain("|| ' days'");
    }
  });

  it("batches the capture purge by each row's own expiry", () => {
    const body = bodyOf(code, "purge_mock_capture_exchanges");
    expect(body).toContain("p_batch integer default 10000");
    expect(body).toContain("where m.expires_at <= p_now order by m.expires_at limit greatest(p_batch, 1)");
  });

  it("replaces the nine old signatures instead of overloading them", () => {
    for (const [name, args] of Object.entries(REPLACED)) {
      const drop = code.indexOf(`drop function if exists ${name}(${args});`);
      expect(drop, name).toBeGreaterThan(-1);
      expect(drop, name).toBeLessThan(code.indexOf(`create or replace function ${name}(`));
    }
  });

  it("keeps what the payload-analysis and snapshot purges may delete", () => {
    const analysis = bodyOf(code, "purge_payload_analysis");
    expect(analysis).toContain("newer.analysis_sequence > pa.analysis_sequence");
    expect(analysis).toContain("v.deleted_at is not null and v.deleted_at < v_cutoff");
    const snapshots = bodyOf(code, "purge_conversion_evidence_snapshots");
    expect(snapshots).toContain("cp.projection_manifest_hash = s.manifest_hash");
    expect(snapshots).toContain("not exists");
  });

  it("indexes the column each purge orders by, idempotently and without CONCURRENTLY", () => {
    for (const index of [
      "idx_verification_run_created_at on verification_run (created_at)",
      "idx_verification_target_audit_created_at on verification_target_audit (created_at)",
      "idx_provider_verification_report_created_at on provider_verification_report (created_at)",
      "idx_verification_schedule_run_created_at on verification_schedule_run (created_at)",
      "idx_security_probe_reports_created_at on security_probe_reports (created_at)",
      "idx_export_git_delivery_runs_started_at on export_git_delivery_runs (started_at)",
      "idx_export_webhook_delivery_runs_started_at on export_webhook_delivery_runs (started_at)",
      "idx_export_object_storage_delivery_runs_started_at on export_object_storage_delivery_runs (started_at)",
      "idx_export_auto_runs_created_at on export_auto_runs (created_at)",
      "idx_portal_magic_links_expires_at on portal_magic_links (expires_at)",
      "idx_portal_reader_sessions_expires_at on portal_reader_sessions (expires_at)",
      "idx_email_verification_token_expires_at on email_verification_token (expires_at)",
      "idx_export_webhook_delivery_runs_unscrubbed on export_webhook_delivery_runs (started_at) " +
        "where payload is not null and status in ('delivered', 'failed')",
    ]) {
      expect(code).toContain(`create index if not exists ${index}`);
    }
    expect(code).not.toContain("concurrently");
    expect(code).not.toContain("create unique index");
    for (const name of code.matchAll(/create index if not exists ([a-z0-9_]+)/g)) {
      expect(name[1].length, name[1]).toBeLessThanOrEqual(63);
    }
  });

  it("lets a closed webhook delivery drop its body, and scrubs in batches", () => {
    expect(code).toContain("alter table export_webhook_delivery_runs alter column payload drop not null;");
    const body = bodyOf(code, "scrub_export_webhook_delivery_runs");
    expect(body).toContain("set payload = null, target_url = apiome.export_webhook_scrubbed_url(target_url)");
    expect(body).toContain("r.payload is not null and r.status in ('delivered', 'failed')");
    expect(body).toContain("limit greatest(p_batch, 1)");
  });

  it("drops the retired sign-up tables and their trigger function, never with CASCADE", () => {
    const drops = [...code.matchAll(/drop table if exists apiome\.([a-z0-9_]+);/g)].map((m) => m[1]);
    expect(drops).toEqual(["legacy_signup_invitation", "signup"]);
    expect(code).toContain("drop function if exists apiome.signup_read_only();");
    expect(code.indexOf("drop table if exists apiome.signup;")).toBeLessThan(
      code.indexOf("drop function if exists apiome.signup_read_only();"),
    );
    expect(code).not.toMatch(/\bdrop\b[^;]*\bcascade\b/);
  });

  it("changes no row itself: the scheduled jobs delete, in batches", () => {
    const statements = code.split(/\$\$ language (?:plpgsql|sql)[a-z ]*;/).map((part) => part.split("$$")[0]);
    for (const outside of statements) {
      expect(outside).not.toMatch(/\bdelete from\b/);
      expect(outside).not.toMatch(/\bupdate apiome\./);
    }
  });

  it("is measured by a plan-check entry for every index it adds", async () => {
    const spec = await loadPlanCheckSpec(defaultQueriesFile());
    const entries = spec.queries.filter((q) => q.name.startsWith("retention."));
    const sql = entries.map((q) => q.sql).join("\n");
    for (const [table, column] of [
      ["verification_run", "created_at"],
      ["verification_target_audit", "created_at"],
      ["provider_verification_report", "created_at"],
      ["verification_schedule_run", "created_at"],
      ["security_probe_reports", "created_at"],
      ["export_git_delivery_runs", "started_at"],
      ["export_webhook_delivery_runs", "started_at"],
      ["export_object_storage_delivery_runs", "started_at"],
      ["export_auto_runs", "created_at"],
      ["portal_magic_links", "expires_at"],
      ["portal_reader_sessions", "expires_at"],
      ["email_verification_token", "expires_at"],
    ]) {
      expect(sql, table).toMatch(new RegExp(`FROM apiome\\.${table} [a-z] WHERE [a-z]\\.${column} < \\$1`));
    }
    expect(sql).toContain("r.payload IS NOT NULL AND r.status IN ('delivered', 'failed')");
    for (const entry of entries) {
      expect(entry.known, entry.name).toBeUndefined();
      expect(entry.allowSeqScan, entry.name).toBeUndefined();
    }
  });
});

describe.skipIf(!SCHEMA_TEST_URL)("V500 on a migrated database", () => {
  let client: pg.Client;
  let tenant = "";
  let user = "";
  const NOW = "2026-06-15T12:00:00Z";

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
    tenant = await one("INSERT INTO apiome.tenants (name, slug) VALUES ('Retention', $1) RETURNING id", [
      `retention-${tag}`,
    ]);
    user = await one("INSERT INTO apiome.users (name, email, password) VALUES ('Retention', $1, 'x') RETURNING id", [
      `retention-${tag}@apiome.local`,
    ]);
  });
  afterEach(async () => {
    await client.query("ROLLBACK");
  });

  /** Run a statement and return the first column of its first row, as text. */
  async function one(sql: string, params: unknown[] = []): Promise<string> {
    const { rows } = await client.query({ text: sql, values: params, rowMode: "array" });
    return String(rows[0][0]);
  }

  /** `SELECT apiome.<fn>(<args>)` as a number. */
  async function call(fn: string, args: unknown[]): Promise<number> {
    const places = args.map((_, i) => `$${i + 1}`).join(", ");
    return Number(await one(`SELECT apiome.${fn}(${places})`, args));
  }

  /** An instant `days` before {@link NOW}. */
  function daysAgo(days: number): string {
    return new Date(Date.parse(NOW) - days * 86_400_000).toISOString();
  }

  /** A project and one revision of it, for rows that hang off either. */
  async function addVersion(): Promise<{ project: string; version: string }> {
    const project = await one(
      "INSERT INTO apiome.projects (tenant_id, creator_id, name, slug) VALUES ($1, $2, 'Orders', $3) RETURNING id",
      [tenant, user, `orders-${Math.random().toString(36).slice(2, 10)}`],
    );
    const version = await one(
      "INSERT INTO apiome.versions (project_id, creator_id, version_id) VALUES ($1, $2, '1.0.0') RETURNING id",
      [project, user],
    );
    return { project, version };
  }

  /** Preservation claims of one revision, soft-deleted `deletedDaysAgo` days ago (null = live). */
  async function addClaims(version: string, deletedDaysAgo: (number | null)[]): Promise<void> {
    for (const [i, days] of deletedDaysAgo.entries()) {
      await client.query(
        `INSERT INTO apiome.version_preservation_claims (tenant_id, version_id, pointer, payload, deleted_at)
         VALUES ($1, $2, $3, '{}'::jsonb, $4)`,
        [tenant, version, `/x-kept/${i}`, days === null ? null : daysAgo(days)],
      );
    }
  }

  /** How many rows of `table` match `where` (by default: this test's tenant's rows). */
  async function count(table: string, where = "tenant_id = $1", params: unknown[] = [tenant]): Promise<number> {
    return Number(await one(`SELECT count(*) FROM apiome.${table} WHERE ${where}`, params));
  }

  it("no longer deletes everything on a negative retention (the old function did)", async () => {
    // The counts below are of the whole table: start from an empty one (rolled back with the test).
    await client.query("DELETE FROM apiome.version_preservation_claims");
    const { version } = await addVersion();
    await addClaims(version, [0.1, 0.5, 10, null]);

    // V184's body, as released: the cutoff is now - (days * 1 day), so -5 puts it in the future.
    const v184 = await fs.readFile(path.join(SCRIPTS_DIR, V184), "utf8");
    const start = v184.indexOf("CREATE OR REPLACE FUNCTION apiome.purge_preservation_claims(");
    const legacy = v184
      .slice(start, v184.indexOf(";", v184.indexOf("$$ LANGUAGE", start)) + 1)
      .replace("apiome.purge_preservation_claims(", "pg_temp.legacy_purge_preservation_claims(");
    await client.query(legacy);
    await client.query("SAVEPOINT before_legacy");
    await client.query("SELECT pg_temp.legacy_purge_preservation_claims(-5)");
    expect(await count("version_preservation_claims", "tenant_id = $1 AND deleted_at IS NOT NULL")).toBe(0);
    await client.query("ROLLBACK TO SAVEPOINT before_legacy");

    // The new one clamps to one day: only the claim deleted 10 days ago goes.
    for (const days of [-5, -3650, 0]) {
      await client.query("SAVEPOINT attempt");
      expect(await call("purge_preservation_claims", [days, 10000, NOW])).toBe(1);
      expect(await count("version_preservation_claims", "tenant_id = $1 AND deleted_at IS NOT NULL")).toBe(2);
      expect(await count("version_preservation_claims", "tenant_id = $1 AND deleted_at IS NULL")).toBe(1);
      await client.query("ROLLBACK TO SAVEPOINT attempt");
    }
  });

  it("still answers the one-argument call the earlier release made", async () => {
    const { version } = await addVersion();
    await addClaims(version, [400]);
    expect(Number(await one("SELECT apiome.purge_preservation_claims(30)"))).toBeGreaterThanOrEqual(1);
    expect(await count("version_preservation_claims")).toBe(0);
  });

  it("purges in batches, oldest first, and stops at the window", async () => {
    await client.query("DELETE FROM apiome.version_preservation_claims");
    const { version } = await addVersion();
    await addClaims(version, [50, 40, 31, 29, 1, null]);
    expect(await call("purge_preservation_claims", [30, 2, NOW])).toBe(2);
    const left = await client.query(
      `SELECT pointer FROM apiome.version_preservation_claims
        WHERE tenant_id = $1 AND deleted_at IS NOT NULL ORDER BY deleted_at`,
      [tenant],
    );
    expect(left.rows.map((r) => r.pointer)).toEqual(["/x-kept/2", "/x-kept/3", "/x-kept/4"]);
    expect(await call("purge_preservation_claims", [30, 2, NOW])).toBe(1);
    expect(await call("purge_preservation_claims", [30, 2, NOW])).toBe(0);
    // A batch of zero or less still makes progress, one row at a time.
    await addClaims(version, [90]);
    expect(await call("purge_preservation_claims", [30, 0, NOW])).toBe(1);
  });

  it("purges the verification-target audit ledger by age and keeps rows inside the window", async () => {
    for (const days of [500, 400, 10]) {
      await client.query(
        `INSERT INTO apiome.verification_target_audit (tenant_id, target_slug, action, outcome, created_at)
         VALUES ($1, 'staging', 'target.resolve', 'success', $2)`,
        [tenant, daysAgo(days)],
      );
    }
    expect(await call("purge_verification_target_audit", [365, 10000, NOW])).toBeGreaterThanOrEqual(2);
    expect(await count("verification_target_audit")).toBe(1);
  });

  /** One export webhook delivery run started `days` ago. */
  async function addWebhookRun(days: number, status: string, url: string): Promise<string> {
    return one(
      `INSERT INTO apiome.export_webhook_delivery_runs
         (tenant_id, job_id, artifact_id, target_url, status, artifact_delivery, payload, payload_sha256,
          signature, max_attempts, started_at, finished_at)
       VALUES ($1, 'job-1', 'artifact-1', $2, $3::text, 'inline', '\\x7b7d', repeat('a', 64),
               'sha256=' || repeat('b', 64), 5, $4::timestamptz,
               CASE WHEN $3::text IN ('delivered', 'failed') THEN $4::timestamptz END)
       RETURNING id`,
      [tenant, url, status, daysAgo(days)],
    );
  }

  it("scrubs the body and URL token of closed webhook deliveries only", async () => {
    const delivered = await addWebhookRun(3, "delivered", "https://hooks.example.com/in?token=s3cret#frag");
    const failed = await addWebhookRun(2, "failed", "https://hooks.example.com/plain");
    const retrying = await addWebhookRun(1, "retrying", "https://hooks.example.com/in?token=s3cret");

    expect(await call("scrub_export_webhook_delivery_runs", [1])).toBe(1);
    expect(await call("scrub_export_webhook_delivery_runs", [10000])).toBeGreaterThanOrEqual(1);
    const rows = await client.query(
      `SELECT id::text AS id, payload IS NULL AS scrubbed, target_url, payload_sha256, signature
         FROM apiome.export_webhook_delivery_runs WHERE tenant_id = $1`,
      [tenant],
    );
    const byId = Object.fromEntries(rows.rows.map((r) => [r.id, r]));
    expect(byId[delivered]).toMatchObject({ scrubbed: true, target_url: "https://hooks.example.com/in?redacted" });
    expect(byId[failed]).toMatchObject({ scrubbed: true, target_url: "https://hooks.example.com/plain" });
    expect(byId[retrying]).toMatchObject({
      scrubbed: false,
      target_url: "https://hooks.example.com/in?token=s3cret",
    });
    // What was sent stays on record.
    expect(byId[delivered].payload_sha256).toBe("a".repeat(64));
    expect(byId[delivered].signature).toBe(`sha256=${"b".repeat(64)}`);
    // Nothing of this tenant is left to scrub.
    await call("scrub_export_webhook_delivery_runs", [10000]);
    expect(await count("export_webhook_delivery_runs", "tenant_id = $1 AND payload IS NULL")).toBe(2);
  });

  it("redacts a URL's query and fragment and leaves a plain URL alone", async () => {
    const scrub = (url: string) => one("SELECT apiome.export_webhook_scrubbed_url($1)", [url]);
    expect(await scrub("https://h.example/p?a=1&b=2")).toBe("https://h.example/p?redacted");
    expect(await scrub("https://h.example/p?a=1#frag?x")).toBe("https://h.example/p?redacted");
    expect(await scrub("https://h.example/p#frag")).toBe("https://h.example/p");
    expect(await scrub("https://h.example/p")).toBe("https://h.example/p");
    expect(await scrub("https://h.example/p?redacted")).toBe("https://h.example/p?redacted");
  });

  it("purges export delivery runs and auto-export runs by start time", async () => {
    const { project } = await addVersion();
    for (const days of [200, 100, 10, 0.5]) {
      await addWebhookRun(days, "delivered", "https://hooks.example.com/in");
      await client.query(
        `INSERT INTO apiome.export_git_delivery_runs (tenant_id, job_id, artifact_id, mode, status, started_at)
         VALUES ($1, 'job-1', 'artifact-1', 'pr', 'opened', $2)`,
        [tenant, daysAgo(days)],
      );
      await client.query(
        `INSERT INTO apiome.export_object_storage_delivery_runs
           (tenant_id, job_id, artifact_id, bucket, status, started_at)
         VALUES ($1, 'job-1', 'artifact-1', 'exports', 'delivered', $2)`,
        [tenant, daysAgo(days)],
      );
      await client.query(
        `INSERT INTO apiome.export_auto_runs
           (tenant_id, project_id, version_record_id, preset_name, halt_at, status, created_at)
         VALUES ($1, $2, 'v1', 'nightly', 'critical', 'delivered', $3)`,
        [tenant, project, daysAgo(days)],
      );
    }
    for (const [fn, table] of [
      ["purge_export_webhook_delivery_runs", "export_webhook_delivery_runs"],
      ["purge_export_git_delivery_runs", "export_git_delivery_runs"],
      ["purge_export_object_storage_delivery_runs", "export_object_storage_delivery_runs"],
      ["purge_export_auto_runs", "export_auto_runs"],
    ]) {
      await call(fn, [90, 10000, NOW]);
      expect(await count(table), table).toBe(2);
      // A negative retention is one day, not "everything": the run started 12 hours ago stays.
      await call(fn, [-30, 10000, NOW]);
      expect(await count(table), table).toBe(1);
    }
  });

  it("purges portal sign-in links and reader sessions a while after they expire", async () => {
    const membership = await one(
      "INSERT INTO apiome.portal_memberships (tenant_id, user_id, source) VALUES ($1, $2, 'magic_link') RETURNING id",
      [tenant, user],
    );
    for (const [i, days] of [40, 8, 6, 0.01].entries()) {
      await client.query(
        `INSERT INTO apiome.portal_magic_links (tenant_id, membership_id, lookup_prefix, token_hash, expires_at)
         VALUES ($1, $2, $3, 'hash', $4)`,
        [tenant, membership, `r7787${i}${Math.random().toString(36).slice(2, 10)}`, daysAgo(days)],
      );
      await client.query(
        `INSERT INTO apiome.portal_reader_sessions (membership_id, token_hash, expires_at)
         VALUES ($1, encode(sha256($2::bytea), 'hex'), $3)`,
        [membership, `r7787-${i}-${Math.random()}`, daysAgo(days)],
      );
    }
    await call("purge_portal_magic_links", [7, 10000, NOW]);
    expect(await count("portal_magic_links")).toBe(2);
    await call("purge_portal_reader_sessions", [30, 10000, NOW]);
    expect(await count("portal_reader_sessions", "membership_id = $1", [membership])).toBe(3);
    await call("purge_portal_reader_sessions", [-1, 10000, NOW]);
    expect(await count("portal_reader_sessions", "membership_id = $1", [membership])).toBe(1);
  });

  it("purges expired e-mail verification links with their pending password hash", async () => {
    for (const [i, days] of [30, 8, 2].entries()) {
      await client.query(
        `INSERT INTO apiome.email_verification_token
           (user_id, token_hash, expires_at, created_at, pending_password_hash, pending_name)
         VALUES ($1, encode(sha256($2::bytea), 'hex'), $3::timestamptz, $3::timestamptz - interval '1 day', $4, 'Ada')`,
        [user, `r7787-${i}-${Math.random()}`, daysAgo(days), `$2b$12$${"h".repeat(53)}`],
      );
    }
    await call("purge_email_verification_tokens", [7, 10000, NOW]);
    expect(await count("email_verification_token", "user_id = $1", [user])).toBe(1);
  });

  it("has dropped the sign-up queue and its trigger function", async () => {
    const { rows } = await client.query(
      `SELECT to_regclass('apiome.signup') AS signup,
              to_regclass('apiome.legacy_signup_invitation') AS ledger,
              to_regproc('apiome.signup_read_only') AS guard`,
    );
    expect(rows[0]).toEqual({ signup: null, ledger: null, guard: null });
  });

  it("leaves exactly one signature of every purge", async () => {
    const names = [...Object.keys(AGE_PURGES), "purge_mock_capture_exchanges", "scrub_export_webhook_delivery_runs"];
    const { rows } = await client.query(
      `SELECT p.proname AS name, count(*)::int AS n
         FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = 'apiome' AND p.proname = ANY($1::text[])
        GROUP BY 1`,
      [names],
    );
    expect(Object.fromEntries(rows.map((r) => [r.name, r.n]))).toEqual(Object.fromEntries(names.map((n) => [n, 1])));
  });
});
