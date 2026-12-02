/**
 * Structural assertions over the contract agent-switch migration (#7401, SCT-5.6).
 *
 * V472 adds `contract_settings.agent_run_start`: whether an MCP agent may start a contract run.
 * It must be off by default (a workspace with no row and every existing row), set its own search
 * path, and come after the migration that created `contract_settings`.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V472__contract_agent_switch_7401.sql";

describe("contract agent-switch migration (SCT-5.6)", () => {
  it("is ordered after the contract-run migration that creates contract_settings", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files).toContain(MIGRATION);
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(files.indexOf("V469__contract_runs_7387.sql"));
  });

  it("adds the switch off by default under its own search path", async () => {
    const sql = (await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8"))
      .replace(/--[^\n]*/g, "")
      .replace(/\s+/g, " ")
      .toLowerCase();
    expect(sql.trim().startsWith("set search_path to apiome, public")).toBe(true);
    expect(sql).toContain(
      "alter table contract_settings add column if not exists agent_run_start boolean not null default false",
    );
  });
});
