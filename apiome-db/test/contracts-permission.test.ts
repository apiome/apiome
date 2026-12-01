/**
 * Structural assertions over the Contracts permission migration (SCT-1.4, #7377).
 *
 * V467 adds the `contracts` RBAC resource to `apiome.seed_builtin_roles` (Editor: view / create /
 * edit; delete is the Contracts admin permission) and widens the `api_keys.scopes` vocabulary by
 * `contracts:check`, `contracts:read` and `contracts:write`. The runtime allowlist lives in
 * apiome-rest auth. DB-free contract tests pin the migration shape and the CLI vocabulary.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { API_KEY_SCOPE_VOCAB, normalizeApiKeyScopes } from "../src/commands/apikeys.js";
import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V467__contracts_permission_7377.sql";

let sql = "";
let lower = "";

beforeAll(async () => {
  sql = await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8");
  lower = sql.toLowerCase();
});

describe("contracts permission migration (SCT-1.4)", () => {
  it("is present in scripts/ and ordered after V466", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files).toContain(MIGRATION);
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(
      files.indexOf("V466__pact_foreign_key_indexes.sql"),
    );
  });

  it("targets the apiome schema", () => {
    expect(lower).toContain("set search_path to apiome, public");
  });

  it("widens the vocabulary by the three contracts scopes, keeping every earlier scope", () => {
    expect(lower).toMatch(
      /scopes\s*<@\s*array\[\s*'\*',\s*'diff:read',\s*'lint:read',\s*'agent:invoke',\s*'usage:ingest',\s*'registry:read',\s*'registry:write',\s*'pact:read',\s*'pact:publish',\s*'pact:verify',\s*'contracts:check',\s*'contracts:read',\s*'contracts:write'\s*\]/,
    );
  });

  it("keeps agent keys pinned to agent:invoke alone", () => {
    expect(lower).toMatch(/kind = 'agent' and scopes = array\['agent:invoke'\]::text\[\]/);
  });

  it("adds contracts to every built-in grid, without delete for Editor", () => {
    expect(lower).toContain("'consumer_contracts','teams','pacts','contracts']");
    expect(lower).toContain(
      "select v_editor, 'contracts', a from unnest(array['view','create','edit']) as a",
    );
    expect(lower).not.toContain(
      "v_editor, 'contracts', a from unnest(array['view','create','edit','delete']",
    );
    // The content resources (Editor's full CRUD) do not gain contracts.
    expect(lower).toMatch(
      /content_resources text\[\] := array\['projects','versions','classes','properties','paths','imports','api_keys'\]/,
    );
  });

  it("leaves the pacts grants as V432 set them", () => {
    expect(lower).toContain("select v_editor, 'pacts', a from unnest(array['view','create','edit']) as a");
  });

  it("reseeds every tenant and documents the scopes and the rollback", () => {
    expect(lower).toContain("perform apiome.seed_builtin_roles(t.id)");
    expect(lower).toMatch(/comment on column api_keys\.scopes is/);
    expect(lower).toContain("contracts added by #7377");
    expect(sql).toMatch(/SCT-1\.4/);
    expect(lower).toContain("rollback notes");
  });
});

describe("apikeys CLI vocabulary", () => {
  it("accepts each contracts scope alone and the CI preset", () => {
    for (const scope of ["contracts:check", "contracts:read", "contracts:write"]) {
      expect(API_KEY_SCOPE_VOCAB.has(scope)).toBe(true);
      expect(normalizeApiKeyScopes(scope)).toEqual([scope]);
    }
    expect(normalizeApiKeyScopes("contracts:check,contracts:read,contracts:write")).toEqual([
      "contracts:check",
      "contracts:read",
      "contracts:write",
    ]);
  });

  it("refuses an unknown contracts scope and names the allowed ones", () => {
    expect(() => normalizeApiKeyScopes("contracts:delete")).toThrow(
      /Invalid API key scope "contracts:delete"/,
    );
    expect(() => normalizeApiKeyScopes("contracts:delete")).toThrow(/contracts:check/);
  });

  it("still refuses * beside a contracts scope", () => {
    expect(() => normalizeApiKeyScopes("*,contracts:check")).toThrow(/must stand alone/);
  });
});
