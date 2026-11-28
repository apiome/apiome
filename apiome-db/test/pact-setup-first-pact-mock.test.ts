/**
 * Structural assertions over the first-pact path migration (#7321, PFX-9.3).
 *
 * V462 lets the **Set up contracts** page record `mock` — *Record it from the mock* — as the way
 * to the first pact:
 *
 *   1. It sets its own search path first and comes after the capture migration.
 *   2. The check constraint is replaced, not added beside the old one.
 *   3. The new check allows `mock`, `tests` and `spec`, and still NULL.
 *
 * `apiome-rest/tests/test_pact_setup_db.py` proves the same rule against a migrated database.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V462__pact_setup_first_pact_mock_7321.sql";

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

describe("first-pact path migration (PFX-9.3)", () => {
  it("is present in scripts/ and ordered after the consumer capture migration", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files).toContain(MIGRATION);
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(files.indexOf("V461__mock_consumer_capture_7319.sql"));
  });

  it("sets its own search path before changing anything", () => {
    expect(ddl.trim().startsWith("set search_path to apiome, public")).toBe(true);
  });

  it("replaces the old check instead of adding a second one", () => {
    const drop = ddl.indexOf("drop constraint if exists pact_setup_progress_first_pact_path_check");
    const add = ddl.indexOf("add constraint pact_setup_progress_first_pact_path_check");
    expect(drop).toBeGreaterThan(-1);
    expect(add).toBeGreaterThan(drop);
  });

  it("allows mock, tests and spec, and no path at all", () => {
    expect(ddl).toContain("check (first_pact_path is null or first_pact_path in ('mock', 'tests', 'spec'))");
  });
});
