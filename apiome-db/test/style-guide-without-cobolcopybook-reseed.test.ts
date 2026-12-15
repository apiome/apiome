/**
 * Structural assertions over the style-guide re-seed that drops the COBOL copybook rules
 * (#8015, SCP-3).
 *
 * Apiome no longer supports the mainframe record-layout formats, so the `cobolcopybook` lint pack
 * is gone from the rule registry. V498 rewrites the builtin seed as V401's list minus the twelve
 * `cobolcopybook.*` rules. These DB-free tests pin that nothing else changed; the authoritative
 * "seed equals live registry" check ran against V498 until V499 (#8016) superseded it: see
 * `apiome-rest/tests/test_style_guide_builtin_seed.py`.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V498__style_guide_builtin_reseed_without_cobolcopybook_8015.sql";
const PREVIOUS = "V401__style_guide_builtin_reseed_arazzo_fix_rules_5880.sql";

/** How many `cobolcopybook.*` rules V401 seeded. */
const REMOVED_RULE_COUNT = 12;

/** Every `(rule, severity)` row a seed script lists. */
function seededRows(sql: string): string[] {
  return [...sql.matchAll(/\('([A-Za-z0-9.\-]+)',\s*'(error|warning|info)'\)/g)].map(
    (m) => `${m[1]}=${m[2]}`,
  );
}

describe(`${MIGRATION} — builtin style guide without the COBOL copybook rules`, () => {
  let sql = "";
  let previous = "";

  beforeAll(async () => {
    sql = await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8");
    previous = await fs.readFile(path.join(SCRIPTS_DIR, PREVIOUS), "utf8");
  });

  it("is registered in the migration sequence", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    const names = files.map((f) => (typeof f === "string" ? f : f.name ?? f.file ?? ""));
    expect(names.some((name) => String(name).endsWith(MIGRATION))).toBe(true);
  });

  it("replaces the seed function, rewrites only the builtin guide and re-seeds every tenant", () => {
    const lower = sql.toLowerCase();
    expect(lower).toMatch(/create or replace function apiome\.seed_builtin_style_guide\(p_tenant uuid\)/);
    expect(lower).toMatch(/delete from apiome\.style_guide_rules where guide_id = v_guide/);
    expect(lower).toMatch(/where tenant_id = p_tenant and source = 'builtin'/);
    expect(lower).toMatch(/for t in select id from apiome\.tenants loop/);
  });

  it("seeds no cobolcopybook rule", () => {
    expect(seededRows(sql).filter((row) => row.startsWith("cobolcopybook."))).toEqual([]);
  });

  it("keeps every other rule V401 seeded, at the same severity", () => {
    const now = new Set(seededRows(sql));
    const kept = seededRows(previous).filter((row) => !row.startsWith("cobolcopybook."));
    for (const row of kept) expect(now.has(row)).toBe(true);
  });

  it("seeds every rule exactly once", () => {
    const ids = seededRows(sql).map((row) => row.split("=")[0]);
    expect(new Set(ids).size).toBe(ids.length);
    expect(ids.length).toBe(seededRows(previous).length - REMOVED_RULE_COUNT);
  });
});
