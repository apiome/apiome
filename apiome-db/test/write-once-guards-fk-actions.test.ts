/**
 * RDB-12 (#7781), migration V504: write-once guards let the database's own foreign-key actions
 * through.
 *
 * PostgreSQL runs ON DELETE SET NULL / CASCADE as ordinary UPDATE / DELETE statements on the
 * referencing table, so a guard that raises on every UPDATE or DELETE also refused them: deleting a
 * user, a project or a tenant failed, and the verification purges rolled back every time.
 *
 * Two layers:
 *   1. The migration's conventions (order, search_path, lock impact, rollback), read from the file.
 *   2. On a migrated database (`APIOME_DB_SCHEMA_TEST_URL`; skipped without it), each test in a
 *      rolled-back transaction:
 *      - a user, a version, two projects and a tenant, each referenced by one row of every guarded
 *        table, can be deleted, and the guarded rows are nulled or deleted as their keys say;
 *      - both verification purges run over run → report → scheduled run;
 *      - every other change is still refused, with the guard's message;
 *      - the catalog: each trigger running mcp_forbid_row_mutation() names exactly its table's
 *        SET NULL columns, so a SET NULL key added later without its argument fails here;
 *      - the two helpers, only_columns_nulled() and cascade_parent_gone(), on their own.
 */

import { randomBytes } from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";

import pg from "pg";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V504__write_once_guards_allow_fk_actions_7781.sql";
const PREVIOUS = "V503__usage_sweep_incremental_rollup_7792.sql";
const SCHEMA_TEST_URL = process.env.APIOME_DB_SCHEMA_TEST_URL?.trim() ?? "";

describe("V504: write-once guards allow foreign-key actions (#7781)", () => {
  let raw = "";
  beforeAll(async () => {
    raw = await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8");
  });

  it("follows V503 in order", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files.indexOf(MIGRATION)).toBe(files.indexOf(PREVIOUS) + 1);
  });

  it("sets its own search_path first and states its lock impact and rollback", () => {
    const code = raw.replace(/--[^\n]*/g, "");
    expect(code.trimStart().startsWith("SET search_path TO apiome, public;")).toBe(true);
    expect(raw).toContain("-- Lock impact:");
    expect(raw).toContain("-- Rollback notes:");
  });

  it("changes no row and drops no table", () => {
    const code = raw.replace(/--[^\n]*/g, "").toLowerCase();
    expect(code).not.toMatch(/\bdrop\s+(table|function|schema)\b/);
    expect(code).not.toMatch(/^\s*(update|delete|insert)\b/m);
  });
});

/** The guarded tables and the one row of each the fixture writes. */
interface Fixture {
  tenant: string;
  /** Creates the projects and versions; never deleted. */
  creator: string;
  /** Named by every guarded row; deleted by the user test. */
  actor: string;
  /** Source project of the conversion, owner of the slate site. */
  project: string;
  /** Revision of {@link project}; source of the conversion. */
  version: string;
  /** Target project of the conversion. */
  target: string;
  /** Guarded table → id of its fixture row. */
  rows: Record<string, string>;
}

describe.skipIf(!SCHEMA_TEST_URL)("V504 on a migrated database", () => {
  let client: pg.Client;
  let f: Fixture;

  beforeAll(async () => {
    client = new pg.Client({ connectionString: SCHEMA_TEST_URL });
    await client.connect();
  });
  afterAll(async () => {
    await client.end();
  });

  beforeEach(async () => {
    await client.query("BEGIN");
    f = await seed();
  });
  afterEach(async () => {
    await client.query("ROLLBACK");
  });

  /**
   * Run a statement and return the first column of its first row, as text.
   *
   * @param sql - Statement, with `$n` placeholders.
   * @param params - Values for the placeholders.
   * @returns The first column of the first row.
   */
  async function one(sql: string, params: unknown[] = []): Promise<string> {
    const { rows } = await client.query({ text: sql, values: params, rowMode: "array" });
    return String(rows[0][0]);
  }

  /**
   * Run a statement inside a savepoint and return the error it raised, rolling back to the savepoint.
   *
   * @param sql - Statement expected to fail.
   * @param params - Values for its placeholders.
   * @returns The database error, or undefined when the statement succeeded.
   */
  async function refusal(sql: string, params: unknown[] = []): Promise<pg.DatabaseError | undefined> {
    await client.query("SAVEPOINT attempt");
    try {
      await client.query(sql, params);
      return undefined;
    } catch (error) {
      return error as pg.DatabaseError;
    } finally {
      await client.query("ROLLBACK TO SAVEPOINT attempt");
    }
  }

  /**
   * The column that identifies a fixture row: `id`, except where the key is something else.
   *
   * @param table - Guarded table name.
   * @returns Column name.
   */
  function keyOf(table: string): string {
    // conversion_evidence_snapshot is keyed by (tenant_id, manifest_hash); the fixture's hash is random.
    return table === "conversion_evidence_snapshot" ? "manifest_hash" : "id";
  }

  /**
   * Whether the fixture row of `table` still exists.
   *
   * @param table - Guarded table name.
   * @returns True when the row is there.
   */
  async function exists(table: string): Promise<boolean> {
    return (await one(`SELECT count(*) FROM apiome.${table} WHERE ${keyOf(table)} = $1`, [f.rows[table]])) === "1";
  }

  /**
   * One column of the fixture row of `table`.
   *
   * @param table - Guarded table name.
   * @param column - Column to read.
   * @returns Its value as text, or null.
   */
  async function columnOf(table: string, column: string): Promise<string | null> {
    const { rows } = await client.query(`SELECT ${column}::text AS v FROM apiome.${table} WHERE ${keyOf(table)} = $1`, [
      f.rows[table],
    ]);
    return rows[0]?.v ?? null;
  }

  /**
   * Insert a row and remember its id under `table`.
   *
   * @param rows - Where ids are collected.
   * @param table - Table the statement inserts into (the key it is remembered under).
   * @param sql - An INSERT … RETURNING id.
   * @param params - Values for its placeholders.
   * @returns The new row's id.
   */
  async function add(rows: Record<string, string>, table: string, sql: string, params: unknown[]): Promise<string> {
    rows[table] = await one(sql, params);
    return rows[table];
  }

  /**
   * One tenant whose actor user is named by one row of every guarded table.
   *
   * @returns The ids of the fixture.
   */
  async function seed(): Promise<Fixture> {
    const tag = Math.random().toString(36).slice(2, 10);
    const sha = `sha256:${"a".repeat(64)}`;
    const rows: Record<string, string> = {};
    const tenant = await one("INSERT INTO apiome.tenants (name, slug) VALUES ('Guards', $1) RETURNING id", [
      `guards-${tag}`,
    ]);
    const creator = await one(
      "INSERT INTO apiome.users (name, email, password) VALUES ('Creator', $1, 'x') RETURNING id",
      [`creator-${tag}@apiome.local`],
    );
    const actor = await one("INSERT INTO apiome.users (name, email, password) VALUES ('Actor', $1, 'x') RETURNING id", [
      `actor-${tag}@apiome.local`,
    ]);
    const project = await one(
      "INSERT INTO apiome.projects (tenant_id, creator_id, name, slug) VALUES ($1, $2, 'Orders', $3) RETURNING id",
      [tenant, creator, `orders-${tag}`],
    );
    const version = await one(
      "INSERT INTO apiome.versions (project_id, creator_id, version_id) VALUES ($1, $2, '1.0.0') RETURNING id",
      [project, creator],
    );
    const target = await one(
      "INSERT INTO apiome.projects (tenant_id, creator_id, name, slug) VALUES ($1, $2, 'Orders gRPC', $3) RETURNING id",
      [tenant, creator, `orders-grpc-${tag}`],
    );

    // Revisions and conversions.
    await add(
      rows,
      "version_overlays",
      `INSERT INTO apiome.version_overlays
         (tenant_id, version_record_id, position, name, source, document, content_fingerprint, created_by)
       VALUES ($1, $2, 0, 'Overlay', 'manual', '{}'::jsonb, $3, $4) RETURNING id`,
      [tenant, version, sha, actor],
    );
    await add(
      rows,
      "conversion_provenance",
      `INSERT INTO apiome.conversion_provenance
         (tenant_id, source_project_id, source_version_id, target_project_id, created_by)
       VALUES ($1, $2, $3, $4, $5) RETURNING id`,
      [tenant, project, version, target, actor],
    );
    await add(
      rows,
      "conversion_evidence_snapshot",
      `INSERT INTO apiome.conversion_evidence_snapshot
         (tenant_id, manifest_hash, schema_version, conversion_mode, target_format, manifest, created_by)
       VALUES ($1, $2, '1', 'convert', 'openapi', '{}'::jsonb, $3) RETURNING manifest_hash`,
      [tenant, randomBytes(32).toString("hex"), actor],
    );
    await add(
      rows,
      "payload_analysis",
      `INSERT INTO apiome.payload_analysis
         (tenant_id, project_id, version_id, analysis_sequence, schema_version, content_fingerprint,
          analyzer_key, analyzer_version, status, status_reason, created_by)
       VALUES ($1, $2, $3, 1, '1', 'fp', 'json', '1', 'unavailable', 'no payload', $4) RETURNING id`,
      [tenant, project, version, actor],
    );

    // Policies.
    for (const table of ["import_export_quality_policies", "intake_secret_scrub_policies", "verification_policies"]) {
      await add(
        rows,
        table,
        `INSERT INTO apiome.${table} (tenant_id, version_number, content_fingerprint, actor_user_id)
         VALUES ($1, 1, 'fp', $2) RETURNING id`,
        [tenant, actor],
      );
    }
    await add(
      rows,
      "verification_policy_evaluations",
      `INSERT INTO apiome.verification_policy_evaluations
         (tenant_id, policy_version_id, policy_content_fingerprint, purpose, passed, enforcement, actor_user_id)
       VALUES ($1, $2, 'fp', 'publish', true, 'advisory', $3) RETURNING id`,
      [tenant, rows.verification_policies, actor],
    );

    // Style guides and lint.
    const guide = await one("INSERT INTO apiome.style_guides (tenant_id, name) VALUES ($1, 'Guide') RETURNING id", [
      tenant,
    ]);
    await add(
      rows,
      "style_guide_revisions",
      `INSERT INTO apiome.style_guide_revisions
         (guide_id, tenant_id, revision_number, change_kind, name, content_fingerprint, snapshot_fingerprint, actor_user_id)
       VALUES ($1, $2, 1, 'created', 'Guide', 'fp', 'fp', $3) RETURNING id`,
      [guide, tenant, actor],
    );
    await add(
      rows,
      "style_guide_policy_versions",
      `INSERT INTO apiome.style_guide_policy_versions (guide_id, tenant_id, version_number, content_fingerprint, actor_user_id)
       VALUES ($1, $2, 1, 'fp', $3) RETURNING id`,
      [guide, tenant, actor],
    );
    const decision = await one(
      "INSERT INTO apiome.lint_finding_decisions (tenant_id, source_fingerprint) VALUES ($1, 'fp') RETURNING id",
      [tenant],
    );
    await add(
      rows,
      "lint_finding_decision_events",
      `INSERT INTO apiome.lint_finding_decision_events (decision_id, tenant_id, after_state, actor_user_id, policy_version_id)
       VALUES ($1, $2, 'acknowledged', $3, $4) RETURNING id`,
      [decision, tenant, actor, rows.style_guide_policy_versions],
    );
    await add(
      rows,
      "lint_axis_evaluations",
      `INSERT INTO apiome.lint_axis_evaluations (subject_type, version_record_id, algorithm_id)
       VALUES ('catalog_revision', $1, 'apiome') RETURNING id`,
      [version],
    );
    await add(
      rows,
      "lint_evidence_runs",
      `INSERT INTO apiome.lint_evidence_runs (subject_type, version_record_id, scanner_id, outcome)
       VALUES ('catalog_revision', $1, 'spectral', 'passed') RETURNING id`,
      [version],
    );
    await add(
      rows,
      "lint_policy_evaluations",
      `INSERT INTO apiome.lint_policy_evaluations
         (subject_type, version_record_id, policy_version_id, policy_content_fingerprint, passed,
          axis_evaluation_id, evidence_run_id)
       VALUES ('catalog_revision', $1, $2, 'fp', true, $3, $4) RETURNING id`,
      [version, rows.style_guide_policy_versions, rows.lint_axis_evaluations, rows.lint_evidence_runs],
    );

    // Verification: target → audit, run → report → scheduled run.
    const verificationTarget = await one(
      `INSERT INTO apiome.verification_target (tenant_id, slug, name, environment, base_url)
       VALUES ($1, 'staging', 'Staging', 'staging', 'https://staging.example.com') RETURNING id`,
      [tenant],
    );
    await add(
      rows,
      "verification_target_audit",
      `INSERT INTO apiome.verification_target_audit (tenant_id, target_id, target_slug, action, outcome, actor_id)
       VALUES ($1, $2, 'staging', 'target.create', 'success', $3) RETURNING id`,
      [tenant, verificationTarget, actor],
    );
    await add(
      rows,
      "verification_run",
      `INSERT INTO apiome.verification_run
         (tenant_id, target_id, suite_digest, target_slug, target_environment, target_base_url, runner_name,
          started_at, finished_at, duration_ms, outcome, recorded_by, created_at)
       VALUES ($1, $2, $3, 'staging', 'staging', 'https://staging.example.com', 'test',
               now() - interval '800 days', now() - interval '800 days', 0, 'passed', $4,
               now() - interval '800 days')
       RETURNING id`,
      [tenant, verificationTarget, sha, actor],
    );
    await add(
      rows,
      "provider_verification_report",
      `INSERT INTO apiome.provider_verification_report
         (tenant_id, run_id, target_id, version_ref, suite_digest, target_slug, target_environment,
          target_base_url, outcome, created_by, created_at)
       VALUES ($1, $2, $3, 'orders/1.0.0', $4, 'staging', 'staging', 'https://staging.example.com', 'passed', $5,
               now() - interval '800 days')
       RETURNING id`,
      [tenant, rows.verification_run, verificationTarget, sha, actor],
    );
    const schedule = await one(
      `INSERT INTO apiome.verification_schedule (tenant_id, slug, name, version_ref, target_id, target_slug, cadence_seconds)
       VALUES ($1, 'nightly', 'Nightly', 'orders/1.0.0', $2, 'staging', 86400) RETURNING id`,
      [tenant, verificationTarget],
    );
    await add(
      rows,
      "verification_schedule_run",
      `INSERT INTO apiome.verification_schedule_run (tenant_id, schedule_id, status, report_id)
       VALUES ($1, $2, 'passed', $3) RETURNING id`,
      [tenant, schedule, rows.provider_verification_report],
    );

    // Slate: site → environment → audits and a release; connection → preview build → its ledgers.
    const site = await one(
      "INSERT INTO apiome.slate_sites (tenant_id, project_id, name, slug) VALUES ($1, $2, 'Docs', $3) RETURNING id",
      [tenant, project, `docs-${tag}`],
    );
    const environment = await one(
      "INSERT INTO apiome.slate_environments (tenant_id, site_id, kind, name) VALUES ($1, $2, 'production', 'Production') RETURNING id",
      [tenant, site],
    );
    const subjects: Record<string, string> = {
      slate_cache_audit: "preset",
      slate_function_audit: "policy",
      slate_insight_audit: "policy",
      slate_security_audit: "policy",
    };
    for (const [table, subject] of Object.entries(subjects)) {
      // slate_insight_audit names its actor by key; the others by kind.
      const actorColumn = table === "slate_insight_audit" ? "actor_key" : "actor_kind";
      const actorValue = table === "slate_insight_audit" ? "ada" : "user";
      await add(
        rows,
        table,
        `INSERT INTO apiome.${table} (tenant_id, environment_id, actor_id, actor_name, ${actorColumn}, subject_kind, summary)
         VALUES ($1, $2, $3, 'Ada', $4, $5, 'Changed') RETURNING id`,
        [tenant, environment, actor, actorValue, subject],
      );
    }
    await add(
      rows,
      "slate_releases",
      `INSERT INTO apiome.slate_releases
         (tenant_id, site_id, environment_id, release_ref, source_commit, source_ref, source_message,
          actor_id, actor_name, actor_kind)
       VALUES ($1, $2, $3, 'r1', 'abc123', 'main', 'Ship it', $4, 'Ada', 'user') RETURNING id`,
      [tenant, site, environment, actor],
    );
    await add(
      rows,
      "slate_release_audit",
      `INSERT INTO apiome.slate_release_audit (tenant_id, release_id, actor_id, actor_name, actor_kind, summary)
       VALUES ($1, $2, $3, 'Ada', 'user', 'Created') RETURNING id`,
      [tenant, rows.slate_releases, actor],
    );
    const connection = await one(
      `INSERT INTO apiome.slate_git_connections
         (tenant_id, site_id, provider, repo_owner, repo_name, repo_full_name, preview_host)
       VALUES ($1, $2, 'github', 'acme', 'docs', $3, 'preview.example.com') RETURNING id`,
      [tenant, site, `acme/docs-${tag}`],
    );
    const build = await one(
      `INSERT INTO apiome.slate_preview_builds
         (tenant_id, connection_id, site_id, source_commit, source_ref, source_digest, immutable_url)
       VALUES ($1, $2, $3, 'abc123', 'main', $4, 'https://preview.example.com/abc123') RETURNING id`,
      [tenant, connection, site, sha],
    );
    await add(
      rows,
      "slate_preview_audit",
      `INSERT INTO apiome.slate_preview_audit (tenant_id, preview_build_id, actor_name, actor_kind, summary)
       VALUES ($1, $2, 'GitHub', 'automation', 'Built') RETURNING id`,
      [tenant, build],
    );
    await add(
      rows,
      "slate_provider_status_deliveries",
      `INSERT INTO apiome.slate_provider_status_deliveries (tenant_id, preview_build_id, state)
       VALUES ($1, $2, 'pending') RETURNING id`,
      [tenant, build],
    );

    // Repositories: repository → webhook subscription → received event.
    const repository = await one(
      `INSERT INTO apiome.tenant_repositories (tenant_id, source, provider, clone_url, clone_url_normalized)
       VALUES ($1, 'public_url', 'github', $2, $2) RETURNING id`,
      [tenant, `https://github.com/acme/api-${tag}.git`],
    );
    const subscription = await one(
      `INSERT INTO apiome.repository_webhook_subscription (tenant_id, repository_id, provider, repo_full_name)
       VALUES ($1, $2, 'github', 'acme/api') RETURNING id`,
      [tenant, repository],
    );
    await add(
      rows,
      "repository_webhook_event",
      `INSERT INTO apiome.repository_webhook_event (tenant_id, repository_id, subscription_id, provider, outcome)
       VALUES ($1, $2, $3, 'github', 'ignored') RETURNING id`,
      [tenant, repository, subscription],
    );

    return { tenant, creator, actor, project, version, target, rows };
  }

  /** Guarded table → the column that names the fixture's actor user. */
  const ACTOR_COLUMNS: Readonly<Record<string, string>> = {
    version_overlays: "created_by",
    conversion_provenance: "created_by",
    conversion_evidence_snapshot: "created_by",
    payload_analysis: "created_by",
    import_export_quality_policies: "actor_user_id",
    intake_secret_scrub_policies: "actor_user_id",
    verification_policies: "actor_user_id",
    verification_policy_evaluations: "actor_user_id",
    style_guide_revisions: "actor_user_id",
    style_guide_policy_versions: "actor_user_id",
    lint_finding_decision_events: "actor_user_id",
    verification_target_audit: "actor_id",
    verification_run: "recorded_by",
    provider_verification_report: "created_by",
    slate_cache_audit: "actor_id",
    slate_function_audit: "actor_id",
    slate_insight_audit: "actor_id",
    slate_security_audit: "actor_id",
    slate_releases: "actor_id",
    slate_release_audit: "actor_id",
  };

  it("deletes a user named by every guarded row, keeping the rows and clearing the reference", async () => {
    await client.query("DELETE FROM apiome.users WHERE id = $1", [f.actor]);
    for (const [table, column] of Object.entries(ACTOR_COLUMNS)) {
      expect(await exists(table), table).toBe(true);
      expect(await columnOf(table, column), `${table}.${column}`).toBeNull();
    }
  });

  it("deletes a revision a conversion, an overlay and lint evidence come from", async () => {
    await client.query("DELETE FROM apiome.versions WHERE id = $1", [f.version]);
    // The conversion keeps its record of where it came from, without the revision.
    expect(await exists("conversion_provenance")).toBe(true);
    expect(await columnOf("conversion_provenance", "source_version_id")).toBeNull();
    expect(await columnOf("conversion_provenance", "source_project_id")).toBe(f.project);
    // What belonged to the revision goes with it.
    for (const table of ["version_overlays", "payload_analysis", "lint_policy_evaluations", "lint_evidence_runs"]) {
      expect(await exists(table), table).toBe(false);
    }
  });

  it("permanently deletes the source and the target project of a conversion", async () => {
    await client.query("DELETE FROM apiome.projects WHERE id = $1", [f.project]);
    expect(await columnOf("conversion_provenance", "source_project_id")).toBeNull();
    expect(await columnOf("conversion_provenance", "source_version_id")).toBeNull();
    // The project's slate site went, and with it every ledger under it.
    for (const table of [
      "slate_cache_audit",
      "slate_function_audit",
      "slate_insight_audit",
      "slate_security_audit",
      "slate_releases",
      "slate_release_audit",
      "slate_preview_audit",
      "slate_provider_status_deliveries",
    ]) {
      expect(await exists(table), table).toBe(false);
    }

    await client.query("DELETE FROM apiome.projects WHERE id = $1", [f.target]);
    expect(await exists("conversion_provenance")).toBe(false);
  });

  it("hard-deletes a tenant that holds a row in every guarded table", async () => {
    // Not a guard: lint_policy_evaluations.policy_version_id is ON DELETE RESTRICT, so the tenant's
    // policy versions cannot go before the evaluations that cite them. Hard-delete paths blocked by
    // RESTRICT / NO ACTION keys are RDB-13 (#7782); the evaluation is removed first here.
    await client.query("DELETE FROM apiome.lint_policy_evaluations WHERE id = $1", [f.rows.lint_policy_evaluations]);
    await client.query("DELETE FROM apiome.tenants WHERE id = $1", [f.tenant]);
    for (const table of Object.keys(f.rows)) {
      expect(await exists(table), table).toBe(false);
    }
  });

  it("deletes a verification target, keeping its audit, runs and reports", async () => {
    await client.query("DELETE FROM apiome.verification_schedule WHERE tenant_id = $1", [f.tenant]);
    await client.query("DELETE FROM apiome.verification_target WHERE tenant_id = $1", [f.tenant]);
    for (const table of ["verification_target_audit", "verification_run", "provider_verification_report"]) {
      expect(await exists(table), table).toBe(true);
      expect(await columnOf(table, "target_id"), table).toBeNull();
    }
  });

  it("purges verification evidence whose report a scheduled run points at", async () => {
    expect(Number(await one("SELECT apiome.purge_verification_evidence(365)"))).toBeGreaterThanOrEqual(1);
    expect(await exists("verification_run")).toBe(false);
    expect(await exists("provider_verification_report")).toBe(false);
    // The scheduled run stays: the fact that a run happened outlives its report.
    expect(await exists("verification_schedule_run")).toBe(true);
    expect(await columnOf("verification_schedule_run", "report_id")).toBeNull();
  });

  it("purges provider verification reports a scheduled run points at", async () => {
    expect(Number(await one("SELECT apiome.purge_provider_verification_reports(365)"))).toBeGreaterThanOrEqual(1);
    expect(await exists("provider_verification_report")).toBe(false);
    expect(await exists("verification_run")).toBe(true);
    expect(await columnOf("verification_schedule_run", "report_id")).toBeNull();
  });

  it("still refuses every change a caller makes to a guarded row", async () => {
    const cases: [string, unknown[], string, string][] = [
      // [statement, params, SQLSTATE, message fragment]
      ["UPDATE apiome.verification_run SET runner_name = 'other' WHERE id = $1", [f.rows.verification_run],
        "23001", "is immutable"],
      ["UPDATE apiome.verification_run SET recorded_by = $2 WHERE id = $1", [f.rows.verification_run, f.creator],
        "23001", "is immutable"],
      ["UPDATE apiome.verification_run SET runner_name = 'other', recorded_by = NULL WHERE id = $1",
        [f.rows.verification_run], "23001", "is immutable"],
      ["UPDATE apiome.verification_run SET recorded_by = recorded_by WHERE id = $1", [f.rows.verification_run],
        "23001", "is immutable"],
      ["UPDATE apiome.version_overlays SET created_by = $2 WHERE id = $1", [f.rows.version_overlays, f.creator],
        "23001", "write-once"],
      ["UPDATE apiome.version_overlays SET name = 'Renamed', created_by = NULL WHERE id = $1",
        [f.rows.version_overlays], "23001", "write-once"],
      ["UPDATE apiome.conversion_provenance SET target_project_id = $2 WHERE id = $1",
        [f.rows.conversion_provenance, f.project], "23001", "append-only"],
      ["DELETE FROM apiome.conversion_provenance WHERE id = $1", [f.rows.conversion_provenance], "23001",
        "append-only"],
      ["DELETE FROM apiome.repository_webhook_event WHERE id = $1", [f.rows.repository_webhook_event], "23514",
        "append-only"],
      ["UPDATE apiome.slate_cache_audit SET summary = 'x' WHERE id = $1", [f.rows.slate_cache_audit], "23514",
        "append-only"],
      ["DELETE FROM apiome.slate_cache_audit WHERE id = $1", [f.rows.slate_cache_audit], "23514", "append-only"],
      ["DELETE FROM apiome.slate_release_audit WHERE id = $1", [f.rows.slate_release_audit], "23514", "append-only"],
      ["DELETE FROM apiome.slate_preview_audit WHERE id = $1", [f.rows.slate_preview_audit], "23514", "append-only"],
      ["UPDATE apiome.slate_provider_status_deliveries SET state = 'success' WHERE id = $1",
        [f.rows.slate_provider_status_deliveries], "23514", "append-only"],
      ["UPDATE apiome.slate_releases SET actor_id = $2 WHERE id = $1", [f.rows.slate_releases, f.creator], "23514",
        "actor_id"],
      ["UPDATE apiome.verification_schedule_run SET status = 'failed' WHERE id = $1",
        [f.rows.verification_schedule_run], "23001", "is immutable"],
    ];
    for (const [sql, params, code, message] of cases) {
      const error = await refusal(sql, params);
      expect(error, sql).toBeDefined();
      expect(error?.code, sql).toBe(code);
      expect(error?.message, sql).toContain(message);
    }
  });

  it("names every SET NULL column of a table in its mcp_forbid_row_mutation() trigger, and nothing else", async () => {
    const { rows } = await client.query<{ table: string; args: string[]; setnull: string[] }>(`
      SELECT t.tgrelid::regclass::text AS table,
             COALESCE((SELECT array_agg(a ORDER BY a)
                         FROM unnest(string_to_array(rtrim(encode(t.tgargs, 'escape'), E'\\\\000'), E'\\\\000')) a
                        WHERE a <> ''), '{}') AS args,
             COALESCE((SELECT array_agg(att.attname::text ORDER BY att.attname::text)
                         FROM pg_constraint c
                         JOIN pg_attribute att ON att.attrelid = c.conrelid AND att.attnum = ANY (c.conkey)
                        WHERE c.conrelid = t.tgrelid AND c.contype = 'f' AND c.confdeltype = 'n'), '{}') AS setnull
      FROM pg_trigger t
      WHERE NOT t.tgisinternal AND t.tgfoid = 'apiome.mcp_forbid_row_mutation()'::regprocedure`);
    expect(rows.length).toBe(29);
    for (const row of rows) {
      expect(row.args, row.table).toEqual(row.setnull);
    }
  });

  it("lets through only a change of the named columns to NULL", async () => {
    const nulled = (oldRow: object, newRow: object, columns: string[] | null) =>
      one("SELECT apiome.only_columns_nulled($1::jsonb, $2::jsonb, $3::text[])", [oldRow, newRow, columns]);
    expect(await nulled({ a: 1, b: 2 }, { a: null, b: 2 }, ["a"])).toBe("true");
    expect(await nulled({ a: 1, b: 2 }, { a: null, b: null }, ["a", "b"])).toBe("true");
    expect(await nulled({ a: 1, b: 2 }, { a: null, b: 2 }, ["a", "b"])).toBe("true");
    expect(await nulled({ a: 1, b: 2 }, { a: 3, b: 2 }, ["a"])).toBe("false");
    expect(await nulled({ a: 1, b: 2 }, { a: null, b: 3 }, ["a"])).toBe("false");
    expect(await nulled({ a: 1, b: 2 }, { a: 1, b: 2 }, ["a"])).toBe("false");
    expect(await nulled({ a: 1, b: 2 }, { a: null, b: 2 }, [])).toBe("false");
    expect(await nulled({ a: 1, b: 2 }, { a: null, b: 2 }, null)).toBe("false");
  });

  it("tells a cascaded delete from a caller's delete", async () => {
    /** cascade_parent_gone() of the fixture row of `table`, with `changes` merged into it. */
    const gone = (table: string, changes: object = {}) =>
      one(
        `SELECT apiome.cascade_parent_gone($1::regclass, to_jsonb(r) || $3::jsonb) FROM apiome.${table} r WHERE id = $2`,
        [`apiome.${table}`, f.rows[table], changes],
      );
    const missing = "00000000-0000-4000-8000-000000000000";
    // Every parent is there: a caller's delete.
    expect(await gone("slate_cache_audit")).toBe("false");
    expect(await gone("repository_webhook_event")).toBe("false");
    expect(await gone("conversion_provenance")).toBe("false");
    // One cascade parent is gone: the delete its ON DELETE CASCADE runs.
    expect(await gone("slate_cache_audit", { environment_id: missing })).toBe("true");
    expect(await gone("repository_webhook_event", { subscription_id: missing })).toBe("true");
    expect(await gone("conversion_provenance", { target_project_id: missing })).toBe("true");
    // A SET NULL parent being gone is not a cascade, and a NULL reference has no parent.
    expect(await gone("conversion_provenance", { source_project_id: missing })).toBe("false");
    expect(await gone("repository_webhook_event", { subscription_id: null })).toBe("false");
  });
});
