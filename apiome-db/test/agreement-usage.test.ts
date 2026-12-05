/**
 * Structural assertions over the agreement usage migration (CAG-2.4, #6984).
 *
 * V489 adds usage limits per shared class (`agreement_data_sharing.usage_limits`), the reported access
 * log (`agreement_usage_event`), the write-once alert claims (`agreement_usage_alert`) and the
 * per-agreement retention setting (`agreement_usage_config`). The behaviour (levels, breaches, the
 * retention purge) is checked against a real database by apiome-rest's
 * `tests/test_agreement_usage_store_db.py`.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V489__agreement_usage_6984.sql";

let lower = "";

beforeAll(async () => {
  lower = (await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8")).toLowerCase();
});

describe("V489 agreement usage", () => {
  it("is the migration after V488", async () => {
    const names = await listMigrationFiles(SCRIPTS_DIR);
    const index = names.findIndex((name: string) => name.endsWith(MIGRATION));
    expect(index).toBeGreaterThan(0);
    expect(names[index - 1]).toMatch(/V488__agreement_renewal_6983\.sql$/);
  });

  it("sets its own search path", () => {
    expect(lower).toContain("set search_path to apiome, public;");
  });

  it("adds usage limits to every shared class with a constant default", () => {
    expect(lower).toContain("add column if not exists usage_limits jsonb not null default '{}'::jsonb");
    expect(lower).toContain("check (jsonb_typeof(usage_limits) = 'object')");
  });

  it("names the agreement through its tenant and deletes the log with it", () => {
    for (const table of ["agreement_usage_event", "agreement_usage_alert", "agreement_usage_config"]) {
      expect(lower).toContain(`create table if not exists ${table} (`);
      expect(lower).toMatch(
        new RegExp(
          `constraint ${table}_agreement_fk\\s+foreign key \\(agreement_id, tenant_id\\)\\s+references agreement \\(id, tenant_id\\) on delete cascade`,
        ),
      );
    }
  });

  it("checks the vocabularies and bounds", () => {
    expect(lower).toContain("check (access_type in ('read', 'write', 'export'))");
    expect(lower).toContain("check (level in ('warning', 'exceeded'))");
    expect(lower).toContain("check (quantity between 1 and 1000000000)");
    expect(lower).toContain("check (archive_days between 0 and 3650)");
    expect(lower).toContain("default 365");
  });

  it("does not tie the access log to a deletable class schema", () => {
    expect(lower).toContain("class_schema_id uuid not null,");
    expect(lower).not.toMatch(/class_schema_id uuid[^,]*references/);
  });

  it("counts a retried report once and claims each alert once", () => {
    expect(lower).toMatch(/unique index if not exists uq_agreement_usage_event_external_id\s+on agreement_usage_event \(agreement_id, external_id\) where external_id is not null/);
    expect(lower).toContain("primary key (agreement_id, class_schema_id, access_type, day, level)");
  });

  it("keeps the log and the alerts write-once", () => {
    expect(lower).toMatch(
      /before update on apiome\.agreement_usage_event\s+for each row\s+execute function apiome\.agreement_usage_write_once\(\)/,
    );
    expect(lower).toMatch(
      /before update on apiome\.agreement_usage_alert\s+for each row\s+execute function apiome\.agreement_usage_write_once\(\)/,
    );
  });

  it("indexes every foreign key", () => {
    expect(lower).toMatch(/on agreement_usage_event \(tenant_id, agreement_id, occurred_at desc, id desc\)/);
    expect(lower).toMatch(/on agreement_usage_event \(reported_by\) where reported_by is not null/);
    expect(lower).toMatch(/on agreement_usage_alert \(tenant_id, agreement_id, day desc\)/);
    expect(lower).toMatch(/on agreement_usage_alert \(breach_id\) where breach_id is not null/);
    expect(lower).toMatch(/on agreement_usage_config \(tenant_id, agreement_id\)/);
    expect(lower).toMatch(/on agreement_usage_config \(updated_by\) where updated_by is not null/);
  });
});
