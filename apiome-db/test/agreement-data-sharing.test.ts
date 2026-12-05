/**
 * Structural assertions over the agreement data-sharing migration (CAG-2.1, #6981).
 *
 * V486 adds the `agreement_data_sharing` table (one shared schema class of an agreement, with its
 * included properties, access level and handling requirements) and the `data_sharing` column of
 * the write-once `agreement_version` snapshot. The behaviour (only a draft's definition changes,
 * each change writes the next version, a class schema of another workspace is refused) is checked
 * against a real database by apiome-rest's `tests/test_agreement_data_sharing_store_db.py`.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V486__agreement_data_sharing_6981.sql";

let lower = "";

beforeAll(async () => {
  lower = (await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8")).toLowerCase();
});

describe("V486 agreement data sharing", () => {
  it("is the migration after V485", async () => {
    const names = await listMigrationFiles(SCRIPTS_DIR);
    const index = names.findIndex((name: string) => name.endsWith(MIGRATION));
    expect(index).toBeGreaterThan(0);
    expect(names[index - 1]).toMatch(/V485__agreement_lifecycle_6980\.sql$/);
  });

  it("sets its own search path", () => {
    expect(lower).toContain("set search_path to apiome, public;");
  });

  it("snapshots the definition in each agreement version", () => {
    expect(lower).toContain("alter table agreement_version add column if not exists data_sharing jsonb;");
  });

  it("names the agreement through its tenant and deletes elements with it", () => {
    expect(lower).toContain("create table if not exists agreement_data_sharing");
    expect(lower).toMatch(
      /constraint agreement_data_sharing_agreement_fk\s+foreign key \(agreement_id, tenant_id\)\s+references agreement \(id, tenant_id\) on delete cascade/,
    );
  });

  it("keeps an element readable when its class schema is deleted", () => {
    expect(lower).toContain("class_schema_id uuid references class_schema(id) on delete set null");
    for (const column of ["project_slug text not null", "version_label text not null", "class_name text not null"]) {
      expect(lower).toContain(column);
    }
  });

  it("checks the access level and the shapes of the JSON columns", () => {
    expect(lower).toContain("check (access_level in ('read', 'write', 'aggregate_only'))");
    expect(lower).toContain(
      "check (jsonb_typeof(included_properties) = 'array' and jsonb_array_length(included_properties) > 0)",
    );
    expect(lower).toContain("check (jsonb_typeof(handling_requirements) = 'object')");
  });

  it("shares a class once per agreement and keeps the order", () => {
    expect(lower).toContain("unique (agreement_id, position)");
    expect(lower).toContain("unique (agreement_id, class_schema_id)");
  });

  it("indexes every foreign key", () => {
    expect(lower).toMatch(/on agreement_data_sharing \(tenant_id, agreement_id, position\)/);
    expect(lower).toMatch(/on agreement_data_sharing \(class_schema_id\) where class_schema_id is not null/);
  });
});
