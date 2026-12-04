/**
 * Structural assertions over the agreement templates migration (CAG-1.3, #6977).
 *
 * V482 adds `legal_text` to agreements and their snapshots, the `agreement_template` table (built-ins
 * with no tenant, custom templates per tenant) and the five built-in templates. The rows' shapes are
 * checked against apiome-rest's model by `tests/test_agreement_template_model.py`; this suite checks
 * the DDL and that the five built-ins are there.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V482__agreement_templates_6977.sql";

let sql = "";
let lower = "";

beforeAll(async () => {
  sql = await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8");
  lower = sql.toLowerCase();
});

describe("V482 agreement templates", () => {
  it("is the migration after V481", async () => {
    const names = await listMigrationFiles(SCRIPTS_DIR);
    const index = names.findIndex((name: string) => name.endsWith(MIGRATION));
    expect(index).toBeGreaterThan(0);
    expect(names[index - 1]).toMatch(/V481__agreement_terms_shape_6976\.sql$/);
  });

  it("sets its own search path", () => {
    expect(lower).toContain("set search_path to apiome, public;");
  });

  it("adds an optional, bounded legal text to agreements and their snapshots", () => {
    expect(lower).toContain("alter table agreement add column if not exists legal_text text;");
    expect(lower).toContain("alter table agreement_version add column if not exists legal_text text;");
    expect(lower).toContain("check (legal_text is null or length(legal_text) <= 100000)");
  });

  it("keeps built-ins tenant-less and custom templates per tenant", () => {
    expect(lower).toContain("create table if not exists agreement_template");
    expect(lower).toContain("tenant_id uuid references tenants(id) on delete cascade");
    expect(lower).toContain("check (builtin = (tenant_id is null))");
    expect(lower).toMatch(/uq_agreement_template_builtin_name\s+on agreement_template \(lower\(name\)\) where tenant_id is null/);
    expect(lower).toMatch(
      /uq_agreement_template_tenant_name\s+on agreement_template \(tenant_id, lower\(name\)\) where tenant_id is not null/,
    );
  });

  it("checks the JSON kinds and the category vocabulary", () => {
    expect(lower).toContain("jsonb_typeof(parties_template) = 'array'");
    expect(lower).toContain("jsonb_typeof(terms_template) = 'array'");
    expect(lower).toContain("jsonb_typeof(placeholders) = 'array'");
    expect(lower).toContain("category in ('api', 'data_sharing', 'data_processing', 'internal', 'partner', 'other')");
  });

  it("indexes the user key", () => {
    expect(lower).toContain("on agreement_template (created_by) where created_by is not null");
  });

  it("seeds the five built-ins idempotently", () => {
    for (const name of [
      "Standard API Agreement",
      "Data Sharing Agreement",
      "Data Processing Agreement (DPA)",
      "Internal Service Level Agreement",
      "Partner Integration Agreement",
    ]) {
      expect(sql).toContain(`'${name}'`);
    }
    for (const category of ["'api'", "'data_sharing'", "'data_processing'", "'internal'", "'partner'"]) {
      expect(sql).toContain(`, ${category},`);
    }
    expect(lower).toContain("on conflict (id) do update set");
    expect(sql.match(/'c4a90000-0000-4000-8000-00000000000\d', NULL, true,/g)).toHaveLength(5);
  });
});
