/**
 * Structural assertions over the agreement lifecycle migration (CAG-1.6, #6980).
 *
 * V485 adds the `agreement_breach` table (a reported breach of a clause, open until resolved), the
 * write-once `agreement_renewal_notice` table (which 90 / 60 / 30 day notices were sent), the
 * engine's `expire` / `violate` / `restore` event actions and the index its end-date scan uses. The
 * behaviour (an open breach makes an agreement violated, an end date in the past expires it, a
 * notice is claimed once) is checked against a real database by apiome-rest's
 * `tests/test_agreement_lifecycle_store_db.py`.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V485__agreement_lifecycle_6980.sql";

let lower = "";

beforeAll(async () => {
  lower = (await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8")).toLowerCase();
});

describe("V485 agreement lifecycle", () => {
  it("is the migration after V484", async () => {
    const names = await listMigrationFiles(SCRIPTS_DIR);
    const index = names.findIndex((name: string) => name.endsWith(MIGRATION));
    expect(index).toBeGreaterThan(0);
    expect(names[index - 1]).toMatch(/V484__agreement_signing_6979\.sql$/);
  });

  it("sets its own search path", () => {
    expect(lower).toContain("set search_path to apiome, public;");
  });

  it("adds the engine's moves beside the earlier event actions", () => {
    expect(lower).toMatch(
      /check \(action in \('create', 'update', 'submit', 'activate', 'terminate', 'propose', 'approve', 'sign',\s+'expire', 'violate', 'restore'\)\)/,
    );
  });

  it("indexes agreements in effect by end date", () => {
    expect(lower).toMatch(
      /create index if not exists idx_agreement_in_effect_end\s+on agreement \(effective_end, tenant_id\)\s+where status in \('active', 'violated'\) and effective_end is not null/,
    );
  });

  it("records which clause was breached, what was observed, when and by whom", () => {
    expect(lower).toContain("create table if not exists agreement_breach");
    for (const column of [
      "term_id text not null",
      "observed double precision",
      "occurred_at timestamp with time zone not null default current_timestamp",
      "reported_by uuid references users(id) on delete set null",
      "reported_at timestamp with time zone not null default current_timestamp",
      "resolved_at timestamp with time zone",
      "resolved_by uuid references users(id) on delete set null",
    ]) {
      expect(lower).toContain(column);
    }
    expect(lower).toMatch(
      /constraint agreement_breach_agreement_fk\s+foreign key \(agreement_id, tenant_id\)\s+references agreement \(id, tenant_id\) on delete cascade/,
    );
  });

  it("keeps the resolution columns together and lets a breach be resolved once", () => {
    expect(lower).toContain("constraint agreement_breach_resolved_together_check");
    expect(lower).toContain("create trigger trg_agreement_breach_resolve_once");
    expect(lower).toContain("before update on apiome.agreement_breach");
    expect(lower).toContain("if old.resolved_at is null and new.resolved_at is not null");
    expect(lower).not.toMatch(/delete\s+from\s+(apiome\.)?agreement_breach/);
  });

  it("sends a renewal notice once per end date and threshold", () => {
    expect(lower).toContain("create table if not exists agreement_renewal_notice");
    expect(lower).toContain("check (days_before in (90, 60, 30))");
    expect(lower).toContain(
      "constraint agreement_renewal_notice_pkey primary key (agreement_id, effective_end, days_before)",
    );
    expect(lower).toContain("create trigger trg_agreement_renewal_notice_write_once");
    expect(lower).toContain("before update on apiome.agreement_renewal_notice");
    expect(lower).toMatch(
      /constraint agreement_renewal_notice_agreement_fk\s+foreign key \(agreement_id, tenant_id\)\s+references agreement \(id, tenant_id\) on delete cascade/,
    );
  });

  it("indexes the foreign keys and the open breaches", () => {
    expect(lower).toContain("on agreement_breach (tenant_id, agreement_id, reported_at desc, id desc)");
    expect(lower).toContain("on agreement_breach (agreement_id, term_id) where resolved_at is null");
    expect(lower).toContain("on agreement_breach (reported_by) where reported_by is not null");
    expect(lower).toContain("on agreement_breach (resolved_by) where resolved_by is not null");
    expect(lower).toContain("on agreement_renewal_notice (tenant_id, agreement_id)");
  });

  it("changes no existing agreement, version or signature", () => {
    expect(lower).not.toMatch(/update\s+(apiome\.)?agreement\b/);
    expect(lower).not.toMatch(/(insert\s+into|update)\s+(apiome\.)?agreement_(version|approval|comment|signature)/);
  });
});
