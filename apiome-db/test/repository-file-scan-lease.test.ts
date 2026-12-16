/**
 * JOB-1.8 (#7906), migration V500: the lease-expiry index of repository file-scan jobs (#7538).
 *
 * apiome-rest takes back scan jobs left `running` by a worker that stopped
 * (Database.reclaim_stale_repository_file_scan_jobs). These DB-free tests pin the index that scan
 * reads, the migration's conventions and the plan-check entry that measures the scan; the reclaim
 * itself is tested against Postgres in apiome-rest (tests/test_repository_file_scan_lease_db.py).
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";
import { defaultQueriesFile, loadPlanCheckSpec } from "../src/plan-check.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V500__repository_file_scan_lease_7538.sql";
const PREVIOUS = "V499__style_guide_builtin_reseed_without_data_contract_8016.sql";

/** The migration's SQL with `--` comments stripped and whitespace collapsed, lower-cased. */
async function codeOf(file: string): Promise<string> {
  const sql = await fs.readFile(path.join(SCRIPTS_DIR, file), "utf8");
  return sql
    .split("\n")
    .map((line) => line.split("--")[0])
    .join("\n")
    .replace(/\s+/g, " ")
    .toLowerCase();
}

describe("V500: repository file-scan lease (#7538)", () => {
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
    expect(raw).toContain("lock impact:");
    expect(raw).toContain("rollback notes:");
  });

  it("only adds an index: no table is altered, rewritten or dropped", () => {
    expect(code).not.toMatch(/\balter table\b/);
    expect(code).not.toMatch(/\bdrop\b/);
    expect(code).not.toMatch(/\bdelete\b|\bupdate\b/);
  });

  it("indexes running scan jobs by claim time, as the reclaim scan reads them", () => {
    expect(code).toContain(
      "create index if not exists idx_tenant_repo_file_scan_jobs_running " +
        "on apiome.tenant_repository_file_scan_jobs (started_at) where status = 'running'",
    );
  });

  it("is measured by a plan-check entry that reads the new index's predicate", async () => {
    const spec = await loadPlanCheckSpec(defaultQueriesFile());
    const entry = spec.queries.find((q) => q.name === "sweep.repository_file_scan_reclaim_stale");
    expect(entry).toBeDefined();
    expect(entry?.sql).toContain("FROM apiome.tenant_repository_file_scan_jobs j");
    expect(entry?.sql).toContain("WHERE j.status = 'running'");
    expect(entry?.sql).toContain("ORDER BY j.started_at ASC FOR UPDATE OF j SKIP LOCKED");
    expect(entry?.known).toBeUndefined();
    expect(entry?.allowSeqScan).toBeUndefined();
  });
});
