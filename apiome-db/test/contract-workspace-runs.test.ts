/**
 * Structural assertions over the workspace-runs migration (#7407, SCT-6.5).
 *
 * V473 serves the Contracts **Runs** page:
 *
 *   1. It sets its own search path first and comes after the contract-run migration.
 *   2. The tenant's runs are indexed by start time, newest first, with the id as the tie-break key.
 *   3. `runs` joins the reserved handles, in a named constraint added NOT VALID.
 *
 * `apiome-rest/tests/test_contract_workspace_runs_db.py` proves the read against a migrated database.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V473__contract_workspace_runs_7407.sql";

/** Comments and `COMMENT ON` prose removed, whitespace collapsed, lowercased. */
function statementsOf(sql: string): string {
  return sql
    .replace(/--[^\n]*/g, "")
    .replace(/COMMENT ON [\s\S]*?';\n/g, "")
    .replace(/\s+/g, " ")
    .toLowerCase();
}

let ddl = "";

beforeAll(async () => {
  ddl = statementsOf(await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8"));
});

describe("contract workspace runs migration (SCT-6.5)", () => {
  it("is present in scripts/ and ordered after the contract-run migration", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files).toContain(MIGRATION);
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(files.indexOf("V469__contract_runs_7387.sql"));
  });

  it("sets its own search path before changing anything", () => {
    expect(ddl.trim().startsWith("set search_path to apiome, public")).toBe(true);
  });

  it("indexes a tenant's runs newest first with the id as the tie-break", () => {
    expect(ddl).toContain(
      "create index if not exists idx_contract_run_workspace on contract_run (tenant_id, started_at desc, id desc)",
    );
  });

  it("reserves runs as a contract handle without validating existing rows", () => {
    expect(ddl).toContain("add constraint contract_slug_reserved_check");
    expect(ddl).toContain("check (slug not in ('check', 'check-trace', 'settings', 'runs')) not valid");
    expect(ddl).toContain("drop constraint %i");
  });
});
