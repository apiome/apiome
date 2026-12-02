/**
 * Structural assertions over the public payload check switch (#7416, SCT-7.5).
 *
 * V477 adds one column to `projects`, on by default, so every existing project offers the check
 * until its owner turns it off.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V477__project_public_payload_check_7416.sql";

describe("project public payload check migration (SCT-7.5)", () => {
  it("is listed, sets its own search path and adds the switch, on by default", async () => {
    expect(await listMigrationFiles(SCRIPTS_DIR)).toContain(MIGRATION);
    const sql = (await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8"))
      .replace(/--[^\n]*/g, "")
      .replace(/\s+/g, " ")
      .trim();
    expect(sql.startsWith("SET search_path TO apiome, public")).toBe(true);
    expect(sql).toContain("ADD COLUMN IF NOT EXISTS public_payload_check BOOLEAN NOT NULL DEFAULT TRUE");
  });
});
