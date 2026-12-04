/**
 * Structural assertions over the agreements migration (CAG-1.1, #6975).
 *
 * V480 adds `agreement`, `agreement_version` (write-once snapshots) and `agreement_event`
 * (append-only lifecycle log), the `agreements` RBAC resource and the `agreements:read` /
 * `agreements:write` API key scopes. DB-free tests pin the migration's shape; the behaviour is
 * exercised against a real database by apiome-rest's `test_agreement_store_db.py`.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { API_KEY_SCOPE_VOCAB, normalizeApiKeyScopes } from "../src/commands/apikeys.js";
import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V480__agreements_6975.sql";

let sql = "";
let lower = "";

/**
 * The body of one `CREATE TABLE IF NOT EXISTS <name> (...)` statement, lower-cased.
 *
 * @param name - The table name.
 * @returns The text between the statement's opening parenthesis and its closing `);`.
 */
function tableBody(name: string): string {
  const start = lower.indexOf(`create table if not exists ${name} (`);
  expect(start).toBeGreaterThanOrEqual(0);
  return lower.slice(start, lower.indexOf("\n);", start));
}

beforeAll(async () => {
  sql = await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8");
  lower = sql.toLowerCase();
});

describe("agreements migration (CAG-1.1)", () => {
  it("is present in scripts/ and ordered after V479", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files).toContain(MIGRATION);
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(
      files.indexOf("V479__contract_schema_cases_7481.sql"),
    );
  });

  it("targets the apiome schema and documents the rollback", () => {
    expect(lower).toContain("set search_path to apiome, public");
    expect(lower).toContain("rollback notes");
    expect(sql).toMatch(/CAG-1\.1/);
  });

  it("keeps every table inside its tenant", () => {
    for (const table of ["agreement", "agreement_version", "agreement_event"]) {
      expect(tableBody(table)).toContain(
        "tenant_id uuid not null references tenants(id) on delete cascade",
      );
    }
    expect(tableBody("agreement")).toContain("constraint agreement_id_tenant_key unique (id, tenant_id)");
    for (const child of ["agreement_version", "agreement_event"]) {
      expect(tableBody(child)).toMatch(
        /foreign key \(agreement_id, tenant_id\)\s+references agreement \(id, tenant_id\) on delete cascade/,
      );
    }
  });

  it("checks the status vocabulary and the JSON shapes", () => {
    const agreement = tableBody("agreement");
    expect(agreement).toContain(
      "status in ('draft', 'in_review', 'active', 'expired', 'terminated', 'violated')",
    );
    expect(agreement).toContain("jsonb_typeof(parties) = 'array'");
    expect(agreement).toContain("jsonb_typeof(terms) = 'array'");
    expect(agreement).toContain("effective_end >= effective_start");
    expect(tableBody("agreement_event")).toContain(
      "action in ('create', 'update', 'submit', 'activate', 'terminate')",
    );
  });

  it("numbers versions per agreement and hashes their content", () => {
    const version = tableBody("agreement_version");
    expect(version).toContain("constraint agreement_version_number_key unique (agreement_id, number)");
    expect(version).toContain("content_hash ~ '^[0-9a-f]{64}$'");
  });

  it("makes versions and events write-once", () => {
    expect(lower).toContain("create or replace function apiome.agreement_history_write_once()");
    expect(lower).toMatch(/before update on apiome\.agreement_version\s+for each row/);
    expect(lower).toMatch(/before update on apiome\.agreement_event\s+for each row/);
    expect(lower).toContain("errcode = 'restrict_violation'");
  });

  it("refuses to delete an agreement that is not a draft", () => {
    expect(lower).toContain("create or replace function apiome.agreement_delete_draft_only()");
    expect(lower).toMatch(/before delete on apiome\.agreement\s+for each row/);
  });

  it("indexes the list, the filters and every foreign key", () => {
    expect(lower).toContain("on agreement (tenant_id, created_at desc, id desc)");
    expect(lower).toContain("on agreement (tenant_id, status)");
    expect(lower).toContain("on agreement using gin (parties jsonb_path_ops)");
    expect(lower).toContain("on agreement_version (tenant_id, agreement_id)");
    expect(lower).toContain("on agreement_event (tenant_id, agreement_id, at desc)");
    for (const column of [
      "agreement (created_by)",
      "agreement (updated_by)",
      "agreement_version (author_id)",
      "agreement_event (actor_id)",
    ]) {
      expect(lower).toContain(`on ${column} where`);
    }
  });

  it("widens the scope vocabulary by the two agreements scopes, keeping every earlier scope", () => {
    expect(lower).toMatch(
      /scopes\s*<@\s*array\[\s*'\*',\s*'diff:read',\s*'lint:read',\s*'agent:invoke',\s*'usage:ingest',\s*'registry:read',\s*'registry:write',\s*'pact:read',\s*'pact:publish',\s*'pact:verify',\s*'contracts:check',\s*'contracts:read',\s*'contracts:write',\s*'agreements:read',\s*'agreements:write'\s*\]/,
    );
  });

  it("adds agreements to every built-in grid, without delete for Editor", () => {
    expect(lower).toContain("'teams','pacts','contracts','agreements']");
    expect(lower).toContain(
      "select v_editor, 'agreements', a from unnest(array['view','create','edit']) as a",
    );
    expect(lower).toContain(
      "select v_editor, 'contracts', a from unnest(array['view','create','edit']) as a",
    );
    expect(lower).toMatch(
      /content_resources text\[\] := array\['projects','versions','classes','properties','paths','imports','api_keys'\]/,
    );
    expect(lower).toContain("perform apiome.seed_builtin_roles(t.id)");
    expect(lower).toContain("agreements added by #6975");
  });
});

describe("apikeys CLI vocabulary (agreements)", () => {
  it("accepts each agreements scope alone and together", () => {
    for (const scope of ["agreements:read", "agreements:write"]) {
      expect(API_KEY_SCOPE_VOCAB.has(scope)).toBe(true);
      expect(normalizeApiKeyScopes(scope)).toEqual([scope]);
    }
    expect(normalizeApiKeyScopes("agreements:read,agreements:write")).toEqual([
      "agreements:read",
      "agreements:write",
    ]);
  });

  it("refuses an unknown agreements scope", () => {
    expect(() => normalizeApiKeyScopes("agreements:delete")).toThrow(
      /Invalid API key scope "agreements:delete"/,
    );
  });
});
