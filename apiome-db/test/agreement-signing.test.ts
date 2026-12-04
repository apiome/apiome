/**
 * Structural assertions over the agreement signing migration (CAG-1.5, #6979).
 *
 * V484 adds the immutable `agreement_signature` table, the write-once `agreement_signed_document`
 * table holding the signed PDF, and the `sign` event action. The behaviour (signing after approval,
 * once per party and version, the last signature activating the agreement) is checked against a
 * real database by apiome-rest's `tests/test_agreement_signing_store_db.py`.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V484__agreement_signing_6979.sql";

let lower = "";

beforeAll(async () => {
  lower = (await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8")).toLowerCase();
});

describe("V484 agreement signing", () => {
  it("is the migration after V483", async () => {
    const names = await listMigrationFiles(SCRIPTS_DIR);
    const index = names.findIndex((name: string) => name.endsWith(MIGRATION));
    expect(index).toBeGreaterThan(0);
    expect(names[index - 1]).toMatch(/V483__agreement_negotiation_6978\.sql$/);
  });

  it("sets its own search path", () => {
    expect(lower).toContain("set search_path to apiome, public;");
  });

  it("adds the sign event beside the earlier actions", () => {
    expect(lower).toContain(
      "check (action in ('create', 'update', 'submit', 'activate', 'terminate', 'propose', 'approve', 'sign'))",
    );
  });

  it("records who signed, when, from where and the acknowledgment", () => {
    expect(lower).toContain("create table if not exists agreement_signature");
    for (const column of [
      "party text not null",
      "version integer not null",
      "signer_user_id uuid references users(id) on delete set null",
      "signer_name text not null",
      "signed_at timestamp with time zone not null default current_timestamp",
      "ip_address inet",
      "acknowledgment_text text not null",
    ]) {
      expect(lower).toContain(column);
    }
    expect(lower).toMatch(
      /constraint agreement_signature_agreement_fk\s+foreign key \(agreement_id, tenant_id\)\s+references agreement \(id, tenant_id\) on delete cascade/,
    );
  });

  it("lets a party sign a version once", () => {
    expect(lower).toContain("constraint agreement_signature_once_key unique (agreement_id, version, party)");
  });

  it("makes signatures immutable, like the rest of the history", () => {
    expect(lower).toContain("when tg_table_name = 'agreement_signature' then 'signer_user_id'");
    expect(lower).toContain("when tg_table_name in ('agreement_version', 'agreement_comment') then 'author_id'");
    expect(lower).toContain("create trigger trg_agreement_signature_write_once");
    expect(lower).toContain("before update on apiome.agreement_signature");
    expect(lower).not.toMatch(/delete\s+from\s+(apiome\.)?agreement_signature/);
  });

  it("stores one write-once signed PDF per agreement with its hash", () => {
    expect(lower).toContain("create table if not exists agreement_signed_document");
    expect(lower).toContain("agreement_id uuid primary key");
    expect(lower).toContain("content bytea not null");
    expect(lower).toContain("check (octet_length(content) between 1 and 10485760)");
    expect(lower).toContain("check (sha256 ~ '^[0-9a-f]{64}$')");
    expect(lower).toContain("create trigger trg_agreement_signed_document_write_once");
    expect(lower).toContain("before update on apiome.agreement_signed_document");
    expect(lower).toMatch(
      /constraint agreement_signed_document_agreement_fk\s+foreign key \(agreement_id, tenant_id\)\s+references agreement \(id, tenant_id\) on delete cascade/,
    );
  });

  it("indexes the foreign keys", () => {
    expect(lower).toContain("on agreement_signature (tenant_id, agreement_id)");
    expect(lower).toContain("on agreement_signature (signer_user_id) where signer_user_id is not null");
    expect(lower).toContain("on agreement_signed_document (tenant_id)");
  });

  it("changes no existing agreement, version or approval", () => {
    expect(lower).not.toMatch(/update\s+(apiome\.)?agreement\b/);
    expect(lower).not.toMatch(/(insert\s+into|update)\s+(apiome\.)?agreement_(version|approval|comment)/);
  });
});
