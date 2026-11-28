/**
 * Structural assertions over the pact stub migration (#7325, PFX-9.7).
 *
 * V464 stores the stubs the hosted mock serves from published pacts, and tells the mock when one
 * must be compiled again:
 *
 *   1. It sets its own search path first and comes after the recording-policy migration.
 *   2. A stub carries its tenant and names its provider by (id, tenant_id); both cascade.
 *   3. The name is a URL segment, unique per provider; fallback and sources are checked.
 *   4. Deleting the fallback version clears it rather than deleting the stub.
 *   5. Every new foreign key is indexed.
 *   6. The notify function is wired to every table a compiled stub reads.
 *
 * `apiome-rest/tests/test_pact_stub_db.py` proves the same rules against a migrated database.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V464__pact_stub_7325.sql";

/** Comments and `COMMENT ON` prose removed, whitespace collapsed, lowercased. */
function statementsOf(sql: string): string {
  return sql
    .replace(/--[^\n]*/g, "")
    .replace(/COMMENT ON [\s\S]*?';\n/g, "")
    .replace(/\s+/g, " ")
    .toLowerCase();
}

let ddl = "";
let table = "";

beforeAll(async () => {
  ddl = statementsOf(await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8"));
  const start = ddl.indexOf("create table if not exists pact_stub (");
  table = ddl.slice(start, ddl.indexOf(");", start));
});

describe("pact stub migration (PFX-9.7)", () => {
  it("is present in scripts/ and ordered after the recording-policy migration", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files).toContain(MIGRATION);
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(files.indexOf("V463__pact_recording_policy_7324.sql"));
  });

  it("sets its own search path before changing anything", () => {
    expect(ddl.trim().startsWith("set search_path to apiome, public")).toBe(true);
  });

  it("keeps a stub inside its tenant and removes it with the tenant and the provider", () => {
    expect(table).toContain("tenant_id uuid not null references tenants(id) on delete cascade");
    expect(table).toContain(
      "foreign key (provider_id, tenant_id) references pacticipant (id, tenant_id) on delete cascade",
    );
  });

  it("checks the name, the sources and the fallback", () => {
    expect(table).toContain("check (name ~ '^[a-z0-9][a-z0-9-]{0,62}$')");
    expect(table).toContain("unique (provider_id, tenant_id, name)");
    expect(table).toContain("jsonb_typeof(sources) = 'array' and jsonb_array_length(sources) between 1 and 10");
    expect(table).toContain("default 'spec'");
    expect(table).toContain("check (fallback in ('spec', 'not-implemented'))");
  });

  it("clears the fallback version instead of deleting the stub", () => {
    expect(table).toContain("fallback_version_id uuid references versions(id) on delete set null");
  });

  it("indexes every new foreign key", () => {
    for (const index of [
      "on pact_stub (tenant_id, updated_at desc)",
      "on pact_stub (fallback_version_id) where fallback_version_id is not null",
      "on pact_stub (updated_by) where updated_by is not null",
    ]) {
      expect(ddl).toContain(index);
    }
  });

  it("notifies the mock from every table a compiled stub reads", () => {
    expect(ddl).toContain("pg_notify('apiome_pact_stub_changed', tenant)");
    for (const source of [
      "pact_stub",
      "pact_publication",
      "pacticipant_branch_version",
      "pacticipant_version",
      "pacticipant",
      "deployed_version",
      "released_version",
    ]) {
      expect(ddl).toMatch(
        new RegExp(`create trigger pact_stub_notify after [a-z_, ]+ on ${source} for each row execute function apiome.pact_stub_notify\\(\\)`),
      );
    }
  });
});
