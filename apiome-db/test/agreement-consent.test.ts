/**
 * Structural assertions over the agreement consent migration (CAG-2.2, #6982).
 *
 * V487 adds `agreement_consent` — the append-only log of consent grants for an agreement's data
 * sharing, where a revocation or an expiry is a new row — and `agreement_consent_notice`, the
 * write-once claim of a grant's 30-day expiry notice. The behaviour (which statuses take consent,
 * that a grant ends once, the aggregate status, the engine's expiry step) is checked against a real
 * database by apiome-rest's `tests/test_agreement_consent_store_db.py`.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V487__agreement_consent_6982.sql";

let lower = "";

beforeAll(async () => {
  lower = (await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8")).toLowerCase();
});

describe("V487 agreement consent", () => {
  it("is the migration after V486", async () => {
    const names = await listMigrationFiles(SCRIPTS_DIR);
    const index = names.findIndex((name: string) => name.endsWith(MIGRATION));
    expect(index).toBeGreaterThan(0);
    expect(names[index - 1]).toMatch(/V486__agreement_data_sharing_6981\.sql$/);
  });

  it("sets its own search path", () => {
    expect(lower).toContain("set search_path to apiome, public;");
  });

  it("names the agreement through its tenant and deletes the log with it", () => {
    expect(lower).toContain("create table if not exists agreement_consent (");
    expect(lower).toMatch(
      /constraint agreement_consent_agreement_fk\s+foreign key \(agreement_id, tenant_id\)\s+references agreement \(id, tenant_id\) on delete cascade/,
    );
  });

  it("checks the vocabularies", () => {
    expect(lower).toContain("check (status in ('active', 'revoked', 'expired'))");
    expect(lower).toContain("check (granting_party_kind in ('organization', 'data_subject'))");
    expect(lower).toContain("check (collection_method in ('explicit_opt_in', 'implied', 'contractual_obligation'))");
    expect(lower).toContain(
      "check (jsonb_typeof(evidence_urls) = 'array' and jsonb_array_length(evidence_urls) <= 10)",
    );
  });

  it("keeps the log append-only and ends a grant once", () => {
    expect(lower).toMatch(
      /before update on apiome\.agreement_consent\s+for each row\s+execute function apiome\.agreement_history_write_once\(\)/,
    );
    expect(lower).toContain("on agreement_consent (grant_id) where status <> 'active'");
    expect(lower).toContain("check ((status = 'active') = (grant_id = id))");
  });

  it("does not tie the append-only row to a deletable class schema", () => {
    expect(lower).toContain("class_schema_id uuid not null,");
    expect(lower).not.toMatch(/class_schema_id uuid[^,]*references/);
  });

  it("claims a 30-day notice once per grant", () => {
    expect(lower).toContain("grant_id uuid primary key references agreement_consent (id) on delete cascade");
    expect(lower).toContain("before update on apiome.agreement_consent_notice");
  });

  it("indexes every foreign key", () => {
    expect(lower).toMatch(/on agreement_consent \(tenant_id, agreement_id, recorded_at desc, id desc\)/);
    expect(lower).toMatch(/on agreement_consent \(grant_id\);/);
    expect(lower).toMatch(/on agreement_consent \(actor_id\) where actor_id is not null/);
    expect(lower).toMatch(/on agreement_consent_notice \(tenant_id, agreement_id\)/);
  });
});
