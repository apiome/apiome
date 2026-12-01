/**
 * Structural assertions over the contract run-queue migration (#7388, SCT-3.4).
 *
 * V470 lets `latest-published` / `every-version` contracts run themselves when the spec changes:
 *
 *   1. It sets its own search path first and comes after the contract-run migration.
 *   2. The queue and the event outbox carry their tenant; every new reference is composite except
 *      the queued version (versions carries no tenant).
 *   3. Enqueueing is idempotent: one open row per (contract, version, content stamp); the
 *      (revision, spec stamp) pair a run checks is indexed for the duplicate check.
 *   4. A verification schedule is a deployment's or a contract's — exactly one.
 *   5. Runs record the policy target they answer for; `contract.verdict.changed` is the only event.
 *   6. The claim, the draft debounce, retention and every new foreign key are indexed.
 *
 * `apiome-rest/tests/test_contract_automation_db.py` proves the same rules against a migrated database.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V470__contract_run_queue_7388.sql";

/** Comments and `COMMENT ON` prose removed, whitespace collapsed, lowercased. */
function statementsOf(sql: string): string {
  return sql
    .replace(/--[^\n]*/g, "")
    .replace(/COMMENT ON [\s\S]*?';\n/g, "")
    .replace(/\s+/g, " ")
    .toLowerCase();
}

let ddl = "";

/** The body of one `CREATE TABLE` statement. */
function tableBody(name: string): string {
  const start = ddl.indexOf(`create table if not exists ${name} (`);
  expect(start).toBeGreaterThanOrEqual(0);
  return ddl.slice(start, ddl.indexOf(");", start));
}

beforeAll(async () => {
  ddl = statementsOf(await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8"));
});

describe("contract run-queue migration (SCT-3.4)", () => {
  it("is present in scripts/ and ordered after the contract-run migration", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files).toContain(MIGRATION);
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(files.indexOf("V469__contract_runs_7387.sql"));
  });

  it("sets its own search path before changing anything", () => {
    expect(ddl.trim().startsWith("set search_path to apiome, public")).toBe(true);
  });

  it("keeps every row inside its tenant with composite keys", () => {
    for (const table of ["contract_run_queue", "contract_event"]) {
      const body = tableBody(table);
      expect(body).toContain("tenant_id uuid not null references tenants(id) on delete cascade");
      expect(body).toContain("unique (id, tenant_id)");
      expect(body).toContain("foreign key (contract_id, tenant_id) references contract (id, tenant_id) on delete cascade");
      expect(body).toContain(
        "foreign key (run_id, tenant_id) references contract_run (id, tenant_id) on delete set null (run_id)",
      );
    }
    const queue = tableBody("contract_run_queue");
    expect(queue).toContain("version_id uuid not null references versions(id) on delete cascade");
    expect(queue).toContain(
      "foreign key (schedule_id, tenant_id) references verification_schedule (id, tenant_id) on delete set null (schedule_id)",
    );
  });

  it("makes enqueueing idempotent and indexes the duplicate check", () => {
    expect(ddl).toContain(
      "create unique index if not exists idx_contract_run_queue_open on contract_run_queue (contract_id, version_id, version_stamp) where state in ('queued', 'running')",
    );
    expect(ddl).toContain("on contract_run (revision_id, spec_sha256)");
    const queue = tableBody("contract_run_queue");
    expect(queue).toContain("trigger in ('publish', 'schedule', 'draft-change')");
    expect(queue).toContain("state in ('queued', 'running', 'done', 'skipped', 'error')");
  });

  it("makes a schedule a deployment's or a contract's, never both", () => {
    expect(ddl).toContain("alter table verification_schedule add column if not exists contract_id uuid");
    expect(ddl).toContain("alter table verification_schedule alter column target_id drop not null");
    expect(ddl).toContain(
      "foreign key (contract_id, tenant_id) references contract (id, tenant_id) on delete cascade",
    );
    expect(ddl).toContain(
      "check ((target_id is null) <> (contract_id is null) and (target_id is null) = (target_slug is null))",
    );
    expect(ddl).toContain(
      "on verification_schedule (contract_id) where contract_id is not null and deleted_at is null",
    );
  });

  it("records the policy target of a run and only the verdict-change event", () => {
    expect(ddl).toContain("alter table contract_run add column if not exists policy_target varchar(320)");
    expect(tableBody("contract_event")).toContain("event_type in ('contract.verdict.changed')");
  });

  it("indexes the reads and every new foreign key", () => {
    for (const index of [
      "on contract_run (contract_id, policy_target, number desc) where policy_target is not null",
      "on contract_run_queue (due_at, id) where state = 'queued'",
      "on contract_run_queue (contract_id, version_id, created_at desc) where trigger = 'draft-change'",
      "on contract_run_queue (finished_at) where finished_at is not null",
      "on contract_run_queue (version_id)",
      "on contract_run_queue (schedule_id, tenant_id) where schedule_id is not null",
      "on contract_run_queue (run_id, tenant_id) where run_id is not null",
      "on contract_event (created_at, id) where delivered_at is null",
      "on contract_event (tenant_id, contract_id, created_at desc)",
      "on contract_event (run_id, tenant_id) where run_id is not null",
    ]) {
      expect(ddl).toContain(index);
    }
  });
});
