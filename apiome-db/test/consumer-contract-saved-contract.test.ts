/**
 * Structural assertions over the saved-contract surface migration (#7415, SCT-7.4).
 *
 * V476 lets a saved contract declare a consumer's surface beside the one the consumer declared or
 * published: a fourth source, a reference that goes with the contract, and one current revision per origin.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V476__consumer_contract_saved_contract_7415.sql";

async function sql(): Promise<string> {
  return (await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8"))
    .replace(/--[^\n]*/g, "")
    .replace(/\s+/g, " ")
    .toLowerCase();
}

describe("saved-contract surface migration (SCT-7.4)", () => {
  it("is ordered after the saved contracts and sets its own search path", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(files.findIndex((file) => file.startsWith("V468__")));
    expect((await sql()).trim().startsWith("set search_path to apiome, public")).toBe(true);
  });

  it("keeps every source and adds contract, tied to the saved contract", async () => {
    const text = await sql();
    expect(text).toContain("check (source in ('pact', 'manual', 'agent', 'contract'))");
    expect(text).toContain("check ((source = 'contract') = (saved_contract_id is not null))");
    expect(text).toContain(
      "foreign key (saved_contract_id, tenant_id) references contract (id, tenant_id) on delete cascade",
    );
  });

  it("allows one current revision per origin", async () => {
    const text = await sql();
    expect(text.indexOf("drop index if exists idx_consumer_contract_current")).toBeLessThan(
      text.indexOf("create unique index if not exists idx_consumer_contract_current"),
    );
    expect(text).toContain("on consumer_contract (consumer_id) where is_current and saved_contract_id is null");
    expect(text).toContain(
      "on consumer_contract (consumer_id, saved_contract_id) where is_current and saved_contract_id is not null",
    );
  });
});
