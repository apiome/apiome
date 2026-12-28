/**
 * Structural assertions over the read-only Agent access migration (REL-26, #8129).
 *
 * V520 switches off every write operation of every agent toolset, and adds the CHECK that keeps them off.
 * DB-free, like the rest of this suite; apiome-rest's `test_agent_access_read_only_db.py` runs it on a
 * migrated database.
 */

import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = fileURLToPath(new URL("../scripts", import.meta.url));
const SEED_DIR = fileURLToPath(new URL("../seed/dev", import.meta.url));
const MIGRATION = "V520__agent_access_read_only_8129.sql";
const CHECK = "ADD CONSTRAINT agent_toolset_tools_read_only_ck CHECK (NOT (write_op AND enabled))";

/** The statements only: `--` comments and `COMMENT ON` prose removed, whitespace collapsed. */
let code = "";

beforeAll(async () => {
  const sql = await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8");
  code = sql
    .replace(/--[^\n]*/g, "")
    .replace(/COMMENT ON [\s\S]*?;/g, "")
    .replace(/\s+/g, " ");
});

describe("read-only Agent access migration (#8129)", () => {
  it("runs after the migration that let a write operation be confirmed", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(files.indexOf("V270__agent_toolsets_agx_1_2.sql"));
  });

  it("switches off the write operations that are on, before the check that keeps them off", () => {
    const update = code.indexOf("UPDATE agent_toolset_tools SET enabled = false");
    expect(update).toBeGreaterThanOrEqual(0);
    expect(code.slice(update, code.indexOf(";", update))).toContain("WHERE write_op AND enabled");
    expect(code.indexOf(CHECK)).toBeGreaterThan(update);
  });

  it("drops the confirmation and no other column", () => {
    expect(code.match(/DROP COLUMN IF EXISTS \w+/g)).toEqual([
      "DROP COLUMN IF EXISTS write_confirmed_by",
      "DROP COLUMN IF EXISTS write_confirmed_at",
    ]);
  });

  it("leaves keys, usage and the audit trail alone", () => {
    expect(code).not.toMatch(/api_keys|agent_invocations|access_audit|DELETE FROM/);
  });

  it("is not undone by a later migration or the dev seed", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    for (const file of files.slice(files.indexOf(MIGRATION) + 1)) {
      const sql = await fs.readFile(path.join(SCRIPTS_DIR, file), "utf8");
      expect(sql, file).not.toContain("DROP CONSTRAINT IF EXISTS agent_toolset_tools_read_only_ck");
    }
    for (const file of await fs.readdir(SEED_DIR)) {
      expect(await fs.readFile(path.join(SEED_DIR, file), "utf8"), file).not.toContain("write_confirmed");
    }
  });
});
