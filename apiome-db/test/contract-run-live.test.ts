/**
 * Structural assertions over the contract live-run column (#7421, SCT-8.4).
 *
 * V478 adds one nullable JSON column to `contract_run`: the verification target a live run sent
 * its requests to. Existing runs read NULL — a run that checks the stored cases.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V478__contract_run_live_7421.sql";

describe("contract run live migration (SCT-8.4)", () => {
  it("is listed, sets its own search path and adds a nullable column that names a target", async () => {
    expect(await listMigrationFiles(SCRIPTS_DIR)).toContain(MIGRATION);
    const sql = (await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8"))
      .replace(/--[^\n]*/g, "")
      .replace(/\s+/g, " ")
      .trim();
    expect(sql.startsWith("SET search_path TO apiome, public")).toBe(true);
    expect(sql).toContain("ALTER TABLE contract_run ADD COLUMN IF NOT EXISTS live JSONB;");
    expect(sql).not.toMatch(/live JSONB NOT NULL/);
    // A JSON value without a target must fail the check, not pass it as NULL.
    expect(sql).toContain("CHECK (live IS NULL OR COALESCE(jsonb_typeof(live->'target') = 'object', FALSE))");
  });
});
