/**
 * Structural assertions over the contract-run migration (#7387, SCT-3.3).
 *
 * V469 stores runs of saved contracts, their checked cases and the workspace's run retention:
 *
 *   1. It sets its own search path first and comes after the saved-contract migration.
 *   2. Every table carries its tenant; the contract, revision and run references are composite.
 *      The version is the one single-column reference (versions carries no tenant).
 *   3. A run names its revision and the spec stamp; triggers, states and verdicts are checked.
 *   4. Finished runs are immutable and run cases write-once.
 *   5. Retention defaults to 200 runs / 180 days.
 *   6. The history, latest-per-version and retention reads are indexed, as is every new foreign key.
 *
 * `apiome-rest/tests/test_contract_runs_db.py` proves the same rules against a migrated database.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V469__contract_runs_7387.sql";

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

describe("contract run migration (SCT-3.3)", () => {
  it("is present in scripts/ and ordered after the saved-contract migration", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files).toContain(MIGRATION);
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(files.indexOf("V468__contract_store_7385.sql"));
  });

  it("sets its own search path before changing anything", () => {
    expect(ddl.trim().startsWith("set search_path to apiome, public")).toBe(true);
  });

  it("keeps every row inside its tenant with composite keys", () => {
    for (const table of ["contract_run", "contract_run_case"]) {
      expect(tableBody(table)).toContain("tenant_id uuid not null references tenants(id) on delete cascade");
    }
    expect(tableBody("contract_settings")).toContain(
      "tenant_id uuid primary key references tenants(id) on delete cascade",
    );
    const run = tableBody("contract_run");
    expect(run).toContain("unique (id, tenant_id)");
    expect(run).toContain("foreign key (contract_id, tenant_id) references contract (id, tenant_id) on delete cascade");
    expect(run).toContain(
      "foreign key (revision_id, tenant_id) references contract_revision (id, tenant_id) on delete cascade",
    );
    expect(run).toContain("version_id uuid references versions(id) on delete set null");
    expect(tableBody("contract_run_case")).toContain(
      "foreign key (run_id, tenant_id) references contract_run (id, tenant_id) on delete cascade",
    );
  });

  it("names the revision and the spec stamp, and checks the vocabularies", () => {
    const run = tableBody("contract_run");
    expect(run).toContain("revision_id uuid not null");
    expect(run).toContain("spec_sha256 char(64) not null");
    expect(run).toContain("check (trigger in ('manual', 'cli', 'publish', 'schedule', 'draft-change'))");
    expect(run).toContain("check (state in ('running', 'complete', 'error'))");
    expect(run).toContain("verdict is null or verdict in ('passed', 'failed', 'unchecked')");
    expect(run).toContain("check ((state = 'complete') = (verdict is not null))");
    expect(run).toContain("unique (contract_id, number)");
    expect(run).toContain("check (cases_done between 0 and case_count)");
  });

  it("makes finished runs immutable and run cases write-once", () => {
    expect(ddl).toContain(
      "create trigger trg_contract_run_immutable before update on apiome.contract_run for each row execute function apiome.contract_run_immutable()",
    );
    expect(ddl).toContain(
      "create trigger trg_contract_run_case_write_once before update on apiome.contract_run_case for each row execute function apiome.contract_run_case_write_once()",
    );
    expect(ddl).toContain("if old.state = 'running' then return new;");
  });

  it("defaults retention to 200 runs and 180 days", () => {
    const settings = tableBody("contract_settings");
    expect(settings).toContain("run_keep_count integer not null default 200");
    expect(settings).toContain("run_keep_days integer not null default 180");
  });

  it("indexes the reads and every new foreign key", () => {
    for (const index of [
      "on contract_run (tenant_id, contract_id, number desc)",
      "on contract_run (version_id, contract_id, number desc) where version_id is not null",
      "on contract_run (revision_id, tenant_id)",
      "on contract_run (started_at) where state = 'running'",
      "on contract_run (created_at, id)",
      "on contract_run_case (run_id, tenant_id)",
      "on contract_run_case (tenant_id)",
    ]) {
      expect(ddl).toContain(index);
    }
  });
});
