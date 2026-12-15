/**
 * #7572, migration V500: what the change-driven contract draft sweep reads.
 *
 * apiome-rest's draft sweep (`app.contract_automation.enqueue_draft_changes`) used to join every
 * automatic contract to every draft on every tick. It now reads only the revisions whose content
 * changed and the automatic contracts edited since its watermark. These DB-free tests pin the
 * tables, trigger and indexes it reads, the migration's conventions and the plan-check entry; the
 * sweep itself is tested against Postgres in apiome-rest (tests/test_contract_automation_db.py).
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";
import { defaultQueriesFile, loadPlanCheckSpec } from "../src/plan-check.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V500__contract_draft_sweep_watermark_7572.sql";
const PREVIOUS = "V499__style_guide_builtin_reseed_without_data_contract_8016.sql";

/** The migration's SQL with `--` comments and `COMMENT ON` prose stripped, whitespace collapsed, lower-cased. */
async function codeOf(file: string): Promise<string> {
  const sql = await fs.readFile(path.join(SCRIPTS_DIR, file), "utf8");
  return sql
    .split("\n")
    .map((line) => line.split("--")[0])
    .join("\n")
    .replace(/COMMENT ON [\s\S]*?';\n/g, "")
    .replace(/\s+/g, " ")
    .toLowerCase();
}

describe("V500: contract draft sweep watermark (#7572)", () => {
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
    expect(code.trim().startsWith("set search_path to apiome, public")).toBe(true);
    expect(raw).toContain("lock impact:");
    expect(raw).toContain("rollback notes:");
  });

  it("leaves versions and the content-stamp function as they are", () => {
    expect(code).not.toMatch(/\balter table\b/);
    expect(code).not.toContain("bump_version_content_stamp");
    expect(code).not.toMatch(/\bdelete from\b|\bupdate apiome\.versions\b/);
  });

  it("records when a revision is created or its content stamp moves, once per change", () => {
    expect(code).toContain(
      "create table if not exists apiome.version_content_changes ( " +
        "version_id uuid primary key references apiome.versions(id) on delete cascade, " +
        "changed_at timestamp with time zone not null )",
    );
    expect(code).toContain("on conflict (version_id) do update set changed_at = excluded.changed_at");
    expect(code).toContain("clock_timestamp()");
    expect(code).toContain(
      "create trigger trg_versions_content_changed after update on apiome.versions for each row " +
        "when (new.content_stamp is distinct from old.content_stamp)",
    );
    expect(code).toContain("create trigger trg_versions_content_created after insert on apiome.versions for each row");
  });

  it("indexes both sources of the sweep", () => {
    expect(code).toContain(
      "create index if not exists idx_version_content_changes_changed_at on apiome.version_content_changes (changed_at)",
    );
    expect(code).toContain(
      "create index if not exists idx_contract_automatic_updated_at on apiome.contract (updated_at) " +
        "where deleted_at is null and version_policy in ('latest-published', 'every-version')",
    );
  });

  it("keeps the watermark in a one-row table", () => {
    expect(code).toContain("create table if not exists apiome.contract_draft_sweep (");
    expect(code).toContain("id boolean primary key default true constraint contract_draft_sweep_one_row check (id)");
    expect(code).toContain("watermark timestamp with time zone not null");
  });

  it("is measured by a plan-check entry that reads both indexed sources", async () => {
    const spec = await loadPlanCheckSpec(defaultQueriesFile());
    const entry = spec.queries.find((q) => q.name === "sweep.contract_draft_candidates");
    expect(entry).toBeDefined();
    expect(entry?.sql).toContain("FROM apiome.version_content_changes ch WHERE ch.changed_at >= $1::timestamptz");
    expect(entry?.sql).toContain("c.updated_at >= $1::timestamptz");
    expect(entry?.known).toBeUndefined();
  });
});
