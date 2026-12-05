/**
 * Structural assertions over the consent revocation and data recall migration (CAG-2.5, #6985).
 *
 * V490 adds the `partially_active` agreement status (with the `suspend` / `reinstate` events) and
 * `agreement_recall_notice`, the data recall a revocation sends: its deadline, the consumer's
 * acknowledgement and deletion confirmation, and the escalation. The behaviour (the cascade, the
 * status moves, the escalation) is checked against a real database by apiome-rest's
 * `tests/test_agreement_recall_store_db.py`.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V490__agreement_consent_recall_6985.sql";
const STATUSES = "'draft', 'in_review', 'active', 'expired', 'terminated', 'violated', 'partially_active'";

let lower = "";

beforeAll(async () => {
  lower = (await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8")).toLowerCase();
});

describe("V490 agreement consent recall", () => {
  it("is the migration after V489", async () => {
    const names = await listMigrationFiles(SCRIPTS_DIR);
    const index = names.findIndex((name: string) => name.endsWith(MIGRATION));
    expect(index).toBeGreaterThan(0);
    expect(names[index - 1]).toMatch(/V489__agreement_usage_6984\.sql$/);
  });

  it("sets its own search path", () => {
    expect(lower).toContain("set search_path to apiome, public;");
  });

  it("adds partially_active to the agreement and its events", () => {
    expect(lower).toContain(`constraint agreement_status_check\n    check (status in (${STATUSES}))`);
    expect(lower).toContain(`or from_status in (${STATUSES})`);
    expect(lower).toContain(`check (to_status in (${STATUSES}))`);
    expect(lower).toMatch(/'renew', 'opt_out', 'suspend', 'reinstate'\)\)/);
  });

  it("keeps the engine's end-date scan on every status in effect", () => {
    expect(lower).toContain("drop index if exists idx_agreement_in_effect_end;");
    expect(lower).toMatch(
      /on agreement \(effective_end, tenant_id\)\s+where status in \('active', 'violated', 'partially_active'\) and effective_end is not null/,
    );
  });

  it("names the agreement through its tenant and sends one notice per grant", () => {
    expect(lower).toContain("create table if not exists agreement_recall_notice (");
    expect(lower).toMatch(
      /constraint agreement_recall_notice_agreement_fk\s+foreign key \(agreement_id, tenant_id\)\s+references agreement \(id, tenant_id\) on delete cascade/,
    );
    expect(lower).toContain("constraint uq_agreement_recall_notice_grant unique (grant_id)");
  });

  it("checks the deadline and that each step is whole", () => {
    expect(lower).toContain("check (deadline_days between 1 and 365)");
    expect(lower).toContain("check (deadline_at > created_at)");
    expect(lower).toContain("check ((acknowledged_at is null) = (acknowledged_party is null))");
    expect(lower).toContain("check ((deletion_confirmed_at is null) = (deletion_party is null))");
    expect(lower).toContain("check (deletion_confirmed_at is null or acknowledged_at is not null)");
    expect(lower).toContain("check (breach_id is null or escalated_at is not null)");
  });

  it("does not tie the notice to a deletable class schema", () => {
    expect(lower).toContain("class_schema_id uuid not null,");
    expect(lower).not.toMatch(/class_schema_id uuid[^,]*references/);
  });

  it("writes each step once", () => {
    expect(lower).toMatch(
      /before update on apiome\.agreement_recall_notice\s+for each row\s+execute function apiome\.agreement_recall_notice_write_once\(\)/,
    );
    expect(lower).toContain("a sent notice is not changed");
    expect(lower).toContain("is already set");
  });

  it("indexes every foreign key and the engine's scan", () => {
    expect(lower).toMatch(/on agreement_recall_notice \(tenant_id, agreement_id, created_at desc, id desc\)/);
    expect(lower).toMatch(
      /on agreement_recall_notice \(deadline_at\)\s+where deletion_confirmed_at is null and escalated_at is null/,
    );
    expect(lower).toMatch(/on agreement_recall_notice \(revocation_id\)/);
    for (const column of ["breach_id", "created_by", "acknowledged_by", "deletion_confirmed_by"]) {
      expect(lower).toContain(`on agreement_recall_notice (${column}) where ${column} is not null`);
    }
  });
});
