/**
 * Structural assertions over the standing CI recording migration (#7324, PFX-9.6).
 *
 * V463 stores what a recorded pact does next, per mocked version and consumer, and the pacts held
 * for review when they got looser:
 *
 *   1. It sets its own search path first and comes after the first-pact-path migration.
 *   2. Every table carries its tenant and goes with it; a setting goes with its version.
 *   3. A held pact is never lost: deleting the version keeps it, and a decision changes its status.
 *   4. The policy values and a held pact's status are checked; the document is stored as text.
 *   5. Every new foreign key is indexed.
 *
 * `apiome-rest/tests/test_pact_recording_db.py` proves the same rules against a migrated database.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V463__pact_recording_policy_7324.sql";

/** Comments and `COMMENT ON` prose removed, whitespace collapsed, lowercased. */
function statementsOf(sql: string): string {
  return sql
    .replace(/--[^\n]*/g, "")
    .replace(/COMMENT ON [\s\S]*?';\n/g, "")
    .replace(/\s+/g, " ")
    .toLowerCase();
}

/** The body of one `CREATE TABLE` statement. */
function tableOf(ddl: string, name: string): string {
  const start = ddl.indexOf(`create table if not exists ${name} (`);
  expect(start).toBeGreaterThanOrEqual(0);
  return ddl.slice(start, ddl.indexOf(");", start));
}

let ddl = "";

beforeAll(async () => {
  ddl = statementsOf(await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8"));
});

describe("pact recording policy migration (PFX-9.6)", () => {
  it("is present in scripts/ and ordered after the first-pact-path migration", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files).toContain(MIGRATION);
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(files.indexOf("V462__pact_setup_first_pact_mock_7321.sql"));
  });

  it("sets its own search path before changing anything", () => {
    expect(ddl.trim().startsWith("set search_path to apiome, public")).toBe(true);
  });

  it("removes every table's rows with the tenant", () => {
    for (const table of ["pact_recording_setting", "pact_held_pact"]) {
      expect(tableOf(ddl, table)).toContain("tenant_id uuid not null references tenants(id) on delete cascade");
    }
  });

  it("removes a setting with its version but keeps a held pact", () => {
    expect(tableOf(ddl, "pact_recording_setting")).toContain(
      "version_id uuid not null references versions(id) on delete cascade",
    );
    const held = tableOf(ddl, "pact_held_pact");
    expect(held).toContain("version_id uuid references versions(id) on delete set null");
    expect(held).toContain("project_slug text not null");
    expect(held).toContain("version_label text not null");
  });

  it("checks the policy values and keeps one setting per version and consumer", () => {
    const setting = tableOf(ddl, "pact_recording_setting");
    expect(setting).toContain("default 'tests-pass'");
    expect(setting).toContain("check (publish_when in ('tests-pass', 'always'))");
    expect(setting).toContain("default 'publish-notify'");
    expect(setting).toContain("check (if_looser in ('publish-notify', 'hold'))");
    expect(setting).toContain("unique (version_id, consumer)");
  });

  it("stores the held document as text and ties the decision to the status", () => {
    const held = tableOf(ddl, "pact_held_pact");
    expect(held).toContain("content text not null");
    expect(held).toContain("check (sha ~ '^[0-9a-f]{64}$')");
    expect(held).toContain("check (status in ('held', 'published', 'discarded'))");
    expect(held).toContain("check ((status = 'held') = (decided_at is null))");
  });

  it("indexes every new foreign key", () => {
    for (const index of [
      "on pact_recording_setting (tenant_id, updated_at desc)",
      "on pact_recording_setting (updated_by) where updated_by is not null",
      "on pact_held_pact (tenant_id, status, held_at desc)",
      "on pact_held_pact (version_id) where version_id is not null",
      "on pact_held_pact (held_by) where held_by is not null",
      "on pact_held_pact (decided_by) where decided_by is not null",
    ]) {
      expect(ddl).toContain(index);
    }
  });
});
