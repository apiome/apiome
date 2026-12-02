/**
 * Structural assertions over the contract event delivery migration (#7414, SCT-7.3).
 *
 * V475 lets a worker read the `contract_event` outbox: a second event type, a claim, and no
 * announcement of events raised before there was a consumer. Unowned findings gains the kind
 * `contract` and keeps every kind it had.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V475__contract_events_delivery_7414.sql";

async function sql(file: string = MIGRATION): Promise<string> {
  return (await fs.readFile(path.join(SCRIPTS_DIR, file), "utf8"))
    .replace(/--[^\n]*/g, "")
    .replace(/\s+/g, " ")
    .toLowerCase();
}

describe("contract event delivery migration (SCT-7.3)", () => {
  it("is ordered after the outbox and sets its own search path", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(files.indexOf("V470__contract_run_queue_7388.sql"));
    expect((await sql()).trim().startsWith("set search_path to apiome, public")).toBe(true);
  });

  it("admits both event types and adds the claim", async () => {
    const text = await sql();
    expect(text).toContain("event_type in ('contract.verdict.changed', 'contract.run.completed')");
    expect(text).toContain("add column if not exists claimed_at timestamp with time zone");
    expect(text).toContain("add column if not exists attempts smallint not null default 0");
  });

  it("marks the events raised before the upgrade as handled", async () => {
    expect(await sql()).toContain(
      "update contract_event set delivered_at = current_timestamp where delivered_at is null",
    );
  });

  it("keeps every unowned-findings kind and adds contract", async () => {
    const kinds = (text: string): string[] => {
      const check = text.slice(text.indexOf("add constraint unowned_findings_kind_check"));
      return [...check.slice(0, check.indexOf(";")).matchAll(/'([a-z_]+)'/g)].map((match) => match[1]);
    };
    const before = kinds(await sql("V451__pacticipant_owners_6956.sql"));
    expect(before).toContain("pacticipant");
    expect(kinds(await sql())).toEqual([...before, "contract"]);
  });
});
