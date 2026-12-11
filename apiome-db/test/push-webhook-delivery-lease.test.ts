/**
 * JOB-1.8 (#7906), migration V497: the lease-expiry index of push webhook deliveries (#7537).
 *
 * apiome-rest takes back deliveries left `processing` by a worker that stopped
 * (Database.reclaim_stale_push_webhook_deliveries). These DB-free tests pin the index that scan
 * reads, the migration's conventions and the plan-check entry that measures the scan; the reclaim
 * itself is tested against Postgres in apiome-rest (tests/test_push_webhook_lease_db.py).
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";
import { defaultQueriesFile, loadPlanCheckSpec } from "../src/plan-check.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V497__push_webhook_delivery_lease_7906.sql";
const PREVIOUS = "V496__shared_job_table_7900.sql";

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

describe("V497: push webhook delivery lease (#7537)", () => {
  let code = "";
  let raw = "";
  beforeAll(async () => {
    code = await codeOf(MIGRATION);
    raw = (await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8")).toLowerCase();
  });

  it("follows V496 in order", async () => {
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

  it("indexes in-flight deliveries by claim time, as the reclaim scan reads them", () => {
    expect(code).toContain(
      "create index if not exists idx_push_webhook_delivery_events_processing " +
        "on apiome.push_webhook_delivery_events (updated_at) where status = 'processing'",
    );
  });

  it("is measured by a plan-check entry that reads the new index's predicate", async () => {
    const spec = await loadPlanCheckSpec(defaultQueriesFile());
    const entry = spec.queries.find((q) => q.name === "sweep.push_webhook_reclaim_stale");
    expect(entry).toBeDefined();
    expect(entry?.sql).toContain("FROM apiome.push_webhook_delivery_events WHERE status = 'processing'");
    expect(entry?.sql).toContain("ORDER BY updated_at ASC FOR UPDATE SKIP LOCKED");
    expect(entry?.known).toBeUndefined();
    expect(entry?.allowSeqScan).toBeUndefined();
  });
});
