/**
 * Structural assertions over the agreement negotiation migration (CAG-1.4, #6978).
 *
 * V483 adds the append-only `agreement_comment` and `agreement_approval` tables, the `propose` and
 * `approve` event actions with the event's `party`, and gives every live term an id so a comment can
 * name its clause. The behaviour (threads, approvals per version, the activation gate) is checked
 * against a real database by apiome-rest's `tests/test_agreement_negotiation_store_db.py`.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V483__agreement_negotiation_6978.sql";

let lower = "";

beforeAll(async () => {
  lower = (await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8")).toLowerCase();
});

describe("V483 agreement negotiation", () => {
  it("is the migration after V482", async () => {
    const names = await listMigrationFiles(SCRIPTS_DIR);
    const index = names.findIndex((name: string) => name.endsWith(MIGRATION));
    expect(index).toBeGreaterThan(0);
    expect(names[index - 1]).toMatch(/V482__agreement_templates_6977\.sql$/);
  });

  it("sets its own search path", () => {
    expect(lower).toContain("set search_path to apiome, public;");
  });

  it("adds the propose and approve events and the party an approval is for", () => {
    expect(lower).toContain("alter table agreement_event add column if not exists party text;");
    expect(lower).toContain(
      "check (action in ('create', 'update', 'submit', 'activate', 'terminate', 'propose', 'approve'))",
    );
  });

  it("keeps comments inside their tenant and agreement, with bounded text", () => {
    expect(lower).toContain("create table if not exists agreement_comment");
    expect(lower).toMatch(
      /constraint agreement_comment_agreement_fk\s+foreign key \(agreement_id, tenant_id\)\s+references agreement \(id, tenant_id\) on delete cascade/,
    );
    expect(lower).toMatch(
      /constraint agreement_comment_parent_fk\s+foreign key \(parent_id, agreement_id\)\s+references agreement_comment \(id, agreement_id\) on delete cascade/,
    );
    expect(lower).toContain("check (btrim(body) <> '' and length(body) <= 4000)");
    expect(lower).toContain("on agreement_comment (tenant_id, agreement_id, created_at, id)");
  });

  it("lets a party approve a version once", () => {
    expect(lower).toContain("create table if not exists agreement_approval");
    expect(lower).toContain("constraint agreement_approval_once_key unique (agreement_id, version, party)");
    expect(lower).toMatch(
      /constraint agreement_approval_agreement_fk\s+foreign key \(agreement_id, tenant_id\)\s+references agreement \(id, tenant_id\) on delete cascade/,
    );
  });

  it("makes comments and approvals write-once, like versions and events", () => {
    expect(lower).toContain("when tg_table_name in ('agreement_version', 'agreement_comment') then 'author_id'");
    for (const table of ["agreement_comment", "agreement_approval"]) {
      expect(lower).toContain(`create trigger trg_${table}_write_once`);
      expect(lower).toContain(`before update on apiome.${table}`);
    }
    expect(lower).not.toMatch(/delete\s+from\s+(apiome\.)?agreement_(comment|approval)/);
  });

  it("indexes the user keys", () => {
    expect(lower).toContain("on agreement_comment (author_id) where author_id is not null");
    expect(lower).toContain("on agreement_approval (actor_id) where actor_id is not null");
  });

  it("gives only live terms without an id the next free term-<n>, in order", () => {
    expect(lower).toContain("update agreement as a");
    expect(lower).toContain("'term-' || (n.taken + n.nth)");
    expect(lower).toContain("with ordinality");
    expect(lower).toContain("order by n.ord");
    expect(lower).toContain("where coalesce(e ->> 'id', '') = ''");
    expect(lower).not.toMatch(/update\s+(apiome\.)?agreement_version/);
  });
});
