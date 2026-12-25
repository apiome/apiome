/**
 * Structural assertions over the sample-project marker migration (REL-21, #8113).
 *
 * V509 adds `projects.is_sample`, backfills it, and has `provision_sample_project()` set it, so the
 * first-run checklist can leave the sample out without trusting a name people can change. This
 * suite is DB-free: it reads the migration, as `provision-sample-project.test.ts` does for V122.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V509__sample_project_marker_8113.sql";

let sql = "";

beforeAll(async () => {
  sql = await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8");
});

describe("sample-project marker migration", () => {
  it("adds the column, false by default, rerun-safe", () => {
    expect(sql).toMatch(/ADD COLUMN IF NOT EXISTS is_sample boolean NOT NULL DEFAULT false/);
  });

  it("backfills only the curated sample, by slug and description", () => {
    expect(sql).toMatch(/SET is_sample = true\s+WHERE slug = 'petstore-sample'\s+AND description = /);
  });

  it("makes the provisioning function set the marker and find the sample by it", () => {
    expect(sql).toMatch(/CREATE OR REPLACE FUNCTION apiome\.provision_sample_project\(/);
    expect(sql).toContain("(is_sample OR slug = 'petstore-sample')");
    expect(sql).toMatch(/\(tenant_id, creator_id, name, description, slug, enabled, is_sample\)/);
    expect(sql).toContain("'petstore-sample', true, true");
  });
});
