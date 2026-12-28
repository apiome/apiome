/**
 * Structural assertions over the plan's project and API Library limits (REL-24, #8118).
 *
 * V518 adds the plan key `max_library_items` and `apiome.plan_item_room`, the one function both
 * services ask before a project or a library item is added. DB-free, like the rest of this suite;
 * apiome-rest's `test_plan_limits_db.py` and apiome-ui's `plan-limits-db.test.ts` run it.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const SEED_DIR = new URL("../seed/dev", import.meta.url).pathname;
const MIGRATION = "V518__plan_item_limits_8118.sql";

let sql = "";

beforeAll(async () => {
  sql = await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8");
});

describe("plan item limits migration (#8118)", () => {
  it("runs after the Free plan's project limit (V508)", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(
      files.indexOf("V508__free_plan_five_projects_sample_uncounted_8116.sql"),
    );
  });

  it("gives every plan as many library items as projects, and keeps a value already set", () => {
    expect(sql).toMatch(
      /jsonb_set\(seats, '\{max_library_items\}', seats -> 'max_projects'\)[\s\S]*?NOT seats \? 'max_library_items'/,
    );
  });

  it("adds the copy on user_entitlements with the Free default", () => {
    expect(sql).toContain("ADD COLUMN max_library_items INTEGER NOT NULL DEFAULT 5");
  });

  it("holds the count still, in one lock order, before it counts", () => {
    const lock = sql.indexOf("PERFORM pg_advisory_xact_lock");
    expect(lock).toBeGreaterThan(0);
    expect(sql.indexOf("SELECT count(*)::integer")).toBeGreaterThan(lock);
    expect(sql).toMatch(/ORDER BY 1\s+\) k;/);
    // A STABLE function would count from the snapshot taken before it waited for the lock.
    expect(sql).toMatch(/LANGUAGE plpgsql\s+VOLATILE/);
  });

  it("removes and hides nothing that is stored", () => {
    const code = sql.replace(/--.*$/gm, "");
    expect(code).not.toMatch(/DELETE\s+FROM|UPDATE\s+apiome\.projects/i);
  });

  it("is mirrored by the dev seed", async () => {
    const licence = await fs.readFile(path.join(SEED_DIR, "004_license.sql"), "utf8");
    expect(licence).toContain('"max_library_items":5');
    const entitlements = await fs.readFile(path.join(SEED_DIR, "009_entitlements.sql"), "utf8");
    expect(entitlements).toContain("max_library_items");
  });
});
