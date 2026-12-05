/**
 * Structural assertions over the agreement renewal migration (CAG-2.3, #6983).
 *
 * V488 adds `agreement_renewal_config` (manual or auto, notice lead times, the decision deadline) and
 * `agreement_renewal` (the renewal history: auto-renewals of the same agreement, manual successor
 * drafts), widens the renewal-notice lead times and adds the `renew` / `opt_out` events. The behaviour
 * (scheduling, the 14-day opt-out window, applying a renewal, successors) is checked against a real
 * database by apiome-rest's `tests/test_agreement_renewal_store_db.py`.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V488__agreement_renewal_6983.sql";

let lower = "";

beforeAll(async () => {
  lower = (await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8")).toLowerCase();
});

describe("V488 agreement renewal", () => {
  it("is the migration after V487", async () => {
    const names = await listMigrationFiles(SCRIPTS_DIR);
    const index = names.findIndex((name: string) => name.endsWith(MIGRATION));
    expect(index).toBeGreaterThan(0);
    expect(names[index - 1]).toMatch(/V487__agreement_consent_6982\.sql$/);
  });

  it("sets its own search path", () => {
    expect(lower).toContain("set search_path to apiome, public;");
  });

  it("adds the renew and opt_out events without dropping the earlier ones", () => {
    expect(lower).toContain(
      "check (action in ('create', 'update', 'submit', 'activate', 'terminate', 'propose', 'approve', 'sign',\n" +
        "                      'expire', 'violate', 'restore', 'renew', 'opt_out'))",
    );
  });

  it("makes the notice lead times configurable", () => {
    expect(lower).toContain("check (days_before between 1 and 365)");
    expect(lower).toContain("notice_days integer[] not null default '{90,60,30,7}'");
    expect(lower).toContain("check (mode in ('manual', 'auto'))");
    expect(lower).toContain("check (decision_days between 1 and 365)");
  });

  it("names both agreements through their tenant and deletes with them", () => {
    expect(lower).toMatch(
      /constraint agreement_renewal_config_agreement_fk\s+foreign key \(agreement_id, tenant_id\)\s+references agreement \(id, tenant_id\) on delete cascade/,
    );
    expect(lower).toMatch(
      /constraint agreement_renewal_agreement_fk\s+foreign key \(agreement_id, tenant_id\)\s+references agreement \(id, tenant_id\) on delete cascade/,
    );
    expect(lower).toMatch(
      /constraint agreement_renewal_new_agreement_fk\s+foreign key \(new_agreement_id, tenant_id\)\s+references agreement \(id, tenant_id\) on delete cascade/,
    );
  });

  it("keeps one renewal in progress, one auto decision per end date and one renewed agreement per successor", () => {
    expect(lower).toContain("on agreement_renewal (agreement_id) where status in ('scheduled', 'pending')");
    expect(lower).toContain("on agreement_renewal (agreement_id, previous_end) where renewal_type = 'auto'");
    expect(lower).toContain(
      "on agreement_renewal (new_agreement_id, tenant_id) where new_agreement_id is not null",
    );
  });

  it("checks the vocabularies", () => {
    expect(lower).toContain("check (renewal_type in ('auto', 'manual'))");
    expect(lower).toContain("check (status in ('scheduled', 'pending', 'renewed', 'opted_out', 'cancelled'))");
    expect(lower).toContain("check ((status = 'renewed') = (renewed_at is not null))");
  });

  it("indexes every foreign key", () => {
    expect(lower).toMatch(/on agreement_renewal_config \(tenant_id, agreement_id\)/);
    expect(lower).toMatch(/on agreement_renewal_config \(updated_by\) where updated_by is not null/);
    expect(lower).toMatch(/on agreement_renewal \(tenant_id, agreement_id, created_at desc, id desc\)/);
    expect(lower).toMatch(/on agreement_renewal \(requested_by\) where requested_by is not null/);
    expect(lower).toMatch(/on agreement_renewal \(decided_by\) where decided_by is not null/);
  });
});
