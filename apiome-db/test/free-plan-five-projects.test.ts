/**
 * Structural assertions over the Free-plan migration (REL-23, #8116).
 *
 * V508 lets a new person on Free import: it marks the sample project (`projects.is_sample`) so
 * plan limits can leave it out, raises Free to 5 projects, makes versions unlimited on every
 * seeded plan, and keeps any limit an operator changed. DB-free, like the rest of this suite;
 * apiome-ui's `plan-limits-db.test.ts` runs the migrated database end to end.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const SEED_DIR = new URL("../seed/dev", import.meta.url).pathname;
const MIGRATION = "V508__free_plan_five_projects_sample_uncounted_8116.sql";

let sql = "";
let lower = "";

beforeAll(async () => {
  sql = await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8");
  lower = sql.toLowerCase();
});

describe("Free plan migration (#8116)", () => {
  it("runs after the quota limits (V195) and the sample project (V122)", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files).toContain(MIGRATION);
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(files.indexOf("V195__license_quota_limits_64.sql"));
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(
      files.indexOf("V122__provision_sample_project_petstore.sql"),
    );
  });

  it("adds the sample flag and back-fills the samples already made", () => {
    expect(lower).toContain("add column if not exists is_sample boolean not null default false");
    expect(sql).toMatch(/SET\s+is_sample = true\s+WHERE\s+slug = 'petstore-sample'/);
  });

  it("makes provision_sample_project set the flag, and not add a second sample after a rename", () => {
    expect(lower).toContain("create or replace function apiome.provision_sample_project(");
    expect(sql).toContain("(slug = 'petstore-sample' OR is_sample)");
    expect(sql).toContain("slug, enabled, is_sample)");
    expect(sql).toContain("'petstore-sample', true, true");
  });

  it("raises Free to 5 projects only where the seeded 1 is still in place", () => {
    expect(sql).toMatch(
      /jsonb_set\(seats, '\{max_projects\}', '5'::jsonb\)[\s\S]*?name = 'Free'[\s\S]*?seats ->> 'max_projects' = '1'/,
    );
  });

  it("makes versions unlimited on Free and Paid only where the seeded value is still in place", () => {
    expect(sql).toMatch(
      /'\{max_versions\}', '-1'::jsonb\)[\s\S]*?name = 'Free'[\s\S]*?seats ->> 'max_versions' = '3'/,
    );
    expect(sql).toMatch(
      /'\{max_versions\}', '-1'::jsonb\)[\s\S]*?name = 'Paid'[\s\S]*?seats ->> 'max_versions' = '50'/,
    );
  });

  it("never overwrites a whole seats object, so other operator-set keys stay", () => {
    expect(lower).not.toMatch(/set\s+seats\s*=\s*'\{/);
    expect(lower).not.toMatch(/\|\|\s*seats/);
  });

  it("moves the copied limits on user_entitlements, and their column defaults", () => {
    expect(sql).toMatch(/SET\s+max_projects = 5\s+WHERE\s+plan_code = 'free' AND max_projects = 1/);
    expect(sql).toMatch(/SET\s+max_versions = -1\s+WHERE\s+plan_code = 'free' AND max_versions = 3/);
    expect(sql).toMatch(/SET\s+max_versions = -1\s+WHERE\s+plan_code = 'paid' AND max_versions = 50/);
    expect(lower).toContain("alter column max_projects set default 5");
    expect(lower).toContain("alter column max_versions set default -1");
  });

  it("gives the dev seed's Free licence the same limits", async () => {
    const seed = await fs.readFile(path.join(SEED_DIR, "004_license.sql"), "utf8");
    expect(seed).toContain('"max_projects":5,"max_versions":-1');
  });
});
