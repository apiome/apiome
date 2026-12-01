/**
 * Structural assertions over the saved-contract migration (#7385, SCT-3.1).
 *
 * V468 stores contracts, their cases and write-once revisions:
 *
 *   1. It sets its own search path first and comes after the Contracts permission migration.
 *   2. Every table carries its tenant, and every reference to a tenant-owned row is composite.
 *   3. Deleting a project nulls nothing: the binding has no ON DELETE action.
 *   4. The handle is unique among live contracts, and the route handles are reserved.
 *   5. The version policy, profile and mode vocabularies are checked; a contract holds at most 500 cases.
 *   6. Revisions are write-once.
 *   7. Every new foreign key is indexed.
 *
 * `apiome-rest/tests/test_contract_store_db.py` proves the same rules against a migrated database.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V468__contract_store_7385.sql";

/** Comments and `COMMENT ON` prose removed, whitespace collapsed, lowercased. */
function statementsOf(sql: string): string {
  return sql
    .replace(/--[^\n]*/g, "")
    .replace(/COMMENT ON [\s\S]*?';\n/g, "")
    .replace(/\s+/g, " ")
    .toLowerCase();
}

let ddl = "";

/** The body of one `CREATE TABLE` statement. */
function tableBody(name: string): string {
  const start = ddl.indexOf(`create table if not exists ${name} (`);
  expect(start).toBeGreaterThanOrEqual(0);
  return ddl.slice(start, ddl.indexOf(");", start));
}

beforeAll(async () => {
  ddl = statementsOf(await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8"));
});

describe("saved contract migration (SCT-3.1)", () => {
  it("is present in scripts/ and ordered after the Contracts permission migration", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files).toContain(MIGRATION);
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(files.indexOf("V467__contracts_permission_7377.sql"));
  });

  it("sets its own search path before changing anything", () => {
    expect(ddl.trim().startsWith("set search_path to apiome, public")).toBe(true);
  });

  it("keeps every row inside its tenant with composite keys", () => {
    for (const table of ["contract", "contract_case", "contract_revision"]) {
      expect(tableBody(table)).toContain("tenant_id uuid not null references tenants(id) on delete cascade");
    }
    const contract = tableBody("contract");
    expect(contract).toContain("unique (id, tenant_id)");
    expect(contract).toContain(
      "foreign key (owner_team_id, tenant_id) references teams (id, tenant_id) on delete set null (owner_team_id)",
    );
    expect(contract).toContain(
      "foreign key (consumer_id, tenant_id) references consumer (id, tenant_id) on delete set null (consumer_id)",
    );
    for (const child of ["contract_case", "contract_revision"]) {
      expect(tableBody(child)).toContain(
        "foreign key (contract_id, tenant_id) references contract (id, tenant_id) on delete cascade",
      );
    }
    expect(ddl).toContain("add constraint teams_id_tenant_key unique (id, tenant_id)");
  });

  it("never nulls the project binding", () => {
    const contract = tableBody("contract");
    expect(contract).toContain("project_id uuid not null");
    expect(contract).toMatch(/foreign key \(project_id, tenant_id\) references projects \(id, tenant_id\),/);
  });

  it("takes a handle only while it is live and reserves the route handles", () => {
    expect(ddl).toContain("on contract (tenant_id, slug) where deleted_at is null");
    expect(tableBody("contract")).toContain("check (slug not in ('check', 'check-trace', 'settings'))");
  });

  it("checks the policy, profile and mode vocabularies and caps the cases at 500", () => {
    const contract = tableBody("contract");
    expect(contract).toContain("version_policy in ('latest-published', 'every-version')");
    expect(contract).toContain("or version_policy ~ '^pinned:");
    expect(contract).toContain("check (profile in ('strict', 'balanced', 'lenient'))");
    expect(contract).toContain("check (mode in ('provider', 'consumer'))");
    const cases = tableBody("contract_case");
    expect(cases).toContain("check (position between 0 and 499)");
    expect(cases).toContain("unique (contract_id, position) deferrable initially deferred");
    expect(cases).toContain("check (expect in ('valid', 'invalid'))");
  });

  it("makes revisions write-once and numbers them per contract", () => {
    const revision = tableBody("contract_revision");
    expect(revision).toContain("unique (contract_id, number)");
    expect(revision).toContain("check (content_hash ~ '^[0-9a-f]{64}$')");
    expect(ddl).toContain(
      "create trigger trg_contract_revision_write_once before update on apiome.contract_revision for each row execute function apiome.contract_revision_write_once()",
    );
  });

  it("indexes every new foreign key", () => {
    for (const index of [
      "on contract (tenant_id, project_id)",
      "on contract (owner_team_id, tenant_id) where owner_team_id is not null",
      "on contract (consumer_id, tenant_id) where consumer_id is not null",
      "on contract_case (tenant_id, contract_id)",
      "on contract_revision (tenant_id, contract_id)",
    ]) {
      expect(ddl).toContain(index);
    }
  });
});
