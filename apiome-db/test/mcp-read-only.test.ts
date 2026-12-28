/**
 * Structural assertions over the read-only MCP migration (REL-25, #8127).
 *
 * V519 drops the switches of the two MCP tools that wrote, and takes their ids out of the stored MCP
 * policies and keys. DB-free, like the rest of this suite; apiome-rest's `test_mcp_read_only_db.py`
 * checks the migrated schema.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const SEED_DIR = new URL("../seed/dev", import.meta.url).pathname;
const MIGRATION = "V519__mcp_read_only_8127.sql";

let code = "";

beforeAll(async () => {
  const sql = await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8");
  code = sql.replace(/--[^\n]*/g, "").replace(/\s+/g, " ");
});

describe("read-only MCP migration (#8127)", () => {
  it("runs after the migrations that added the switches and the key grants", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    for (const earlier of [
      "V162__mcp_api_key_capability_grants_4767.sql",
      "V457__pact_contract_settings_7312.sql",
      "V472__contract_agent_switch_7401.sql",
    ]) {
      expect(files.indexOf(MIGRATION)).toBeGreaterThan(files.indexOf(earlier));
    }
  });

  it("drops both switches and no other column", () => {
    expect(code.match(/DROP COLUMN IF EXISTS \w+/g)).toEqual([
      "DROP COLUMN IF EXISTS agent_run_start",
      "DROP COLUMN IF EXISTS agent_record",
    ]);
  });

  it("takes the two ids out of the stored policies and keys, whatever the ceiling says today", () => {
    expect(code).toContain(
      "DELETE FROM tenant_mcp_policy_tools WHERE tool_id IN ('contract_run_start', 'pact.record_deployment')",
    );
    expect(code).toMatch(
      /DISABLE TRIGGER trg_mcp_api_keys_capability_ceiling; UPDATE mcp_api_keys .*; ALTER TABLE mcp_api_keys ENABLE TRIGGER trg_mcp_api_keys_capability_ceiling;/,
    );
    expect(code).not.toContain("capability_mode");
  });

  it("leaves runs, deployments and the audit trail alone", () => {
    expect(code).not.toMatch(/access_audit|contract_run\b|deployed_version/);
  });

  it("is not undone by the dev seed", async () => {
    for (const file of await fs.readdir(SEED_DIR)) {
      const seed = await fs.readFile(path.join(SEED_DIR, file), "utf8");
      expect(seed, file).not.toMatch(/agent_run_start|agent_record|contract_run_start|pact\.record_deployment/);
    }
  });
});
