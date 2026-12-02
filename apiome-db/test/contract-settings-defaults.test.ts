/**
 * Structural assertions over the Contracts settings migration (#7410, SCT-6.8).
 *
 * V474 adds the workspace defaults, ignore rules and publish-gate policy to `contract_settings`.
 * Each column needs a default (a workspace with no row and every existing row keep working), a
 * CHECK over its vocabulary, and the migration sets its own search path.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V474__contract_settings_defaults_7410.sql";

async function sql(): Promise<string> {
  return (await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8"))
    .replace(/--[^\n]*/g, "")
    .replace(/\s+/g, " ")
    .toLowerCase();
}

describe("contract settings defaults migration (SCT-6.8)", () => {
  it("is ordered after the agent-switch migration", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(files.indexOf("V472__contract_agent_switch_7401.sql"));
  });

  it("sets its own search path", async () => {
    expect((await sql()).trim().startsWith("set search_path to apiome, public")).toBe(true);
  });

  it("adds each column with its default and vocabulary", async () => {
    const text = await sql();
    expect(text).toContain("default_profile text not null default 'balanced'");
    expect(text).toContain("default_profile in ('strict', 'balanced', 'lenient')");
    expect(text).toContain("default_mode text not null default 'provider'");
    expect(text).toContain("default_mode in ('provider', 'consumer')");
    expect(text).toContain("ignore_rules jsonb not null default '[]'::jsonb");
    expect(text).toContain("jsonb_typeof(ignore_rules) = 'array'");
    expect(text).toContain("gate_policy text not null default 'warn'");
    expect(text).toContain("gate_policy in ('off', 'warn', 'block')");
  });
});
