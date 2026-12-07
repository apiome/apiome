/**
 * Structural assertions over the MCP catalog and mocks permission migration (RCH-3, #7526).
 *
 * V491 adds the `mcp_catalog` and `mocks` RBAC resources to `apiome.seed_builtin_roles`:
 * Owner / Admin hold every action (and `mcp_catalog:publish`, the elevated grant), Editor edits the
 * catalog without delete or publish and manages mocks in full, Viewer views. apiome-rest's guard
 * asks for them; DB-free tests pin the migration shape.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V491__mcp_catalog_mocks_permissions_7526.sql";

let lower = "";

beforeAll(async () => {
  lower = (await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8")).toLowerCase();
});

describe("mcp_catalog and mocks permission migration (RCH-3)", () => {
  it("is present in scripts/ and ordered after V490", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files).toContain(MIGRATION);
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(
      files.indexOf("V490__agreement_consent_recall_6985.sql"),
    );
  });

  it("targets the apiome schema", () => {
    expect(lower).toContain("set search_path to apiome, public");
  });

  it("adds both resources to every built-in grid, keeping every earlier resource", () => {
    expect(lower).toContain(
      "all_resources text[] := array['projects','versions','classes','properties','paths','types','imports','members','api_keys','billing','lint_findings','verification_targets','verification_evidence','consumer_contracts','teams','pacts','contracts','agreements','mcp_catalog','mocks']",
    );
  });

  it("gives Editor full CRUD on mocks but not on the catalog", () => {
    expect(lower).toContain(
      "content_resources text[] := array['projects','versions','classes','properties','paths','imports','api_keys','mocks']",
    );
    expect(lower).toContain(
      "select v_editor, 'mcp_catalog', a from unnest(array['view','create','edit']) as a",
    );
    expect(lower).not.toContain("v_editor, 'mcp_catalog', 'publish'");
  });

  it("keeps mcp_catalog:publish with Owner and Admin", () => {
    expect(lower).toContain("values (v_owner, 'mcp_catalog', 'publish')");
    expect(lower).toContain("values (v_admin, 'mcp_catalog', 'publish')");
  });

  it("leaves the earlier grants as V480 set them", () => {
    for (const resource of ["pacts", "contracts", "agreements", "consumer_contracts"]) {
      expect(lower).toContain(
        `select v_editor, '${resource}', a from unnest(array['view','create','edit']) as a`,
      );
    }
    expect(lower).toContain("values (v_admin, 'document_store', 'manage')");
    expect(lower).toContain("values (v_owner, 'versions', 'publish')");
  });

  it("reseeds every tenant and documents the resources and the rollback", () => {
    expect(lower).toContain("perform apiome.seed_builtin_roles(t.id)");
    expect(lower).toContain("mcp_catalog and mocks added by #7526");
    expect(lower).toMatch(/comment on column apiome\.role_permissions\.resource is[\s\S]*mcp_catalog, mocks/);
    expect(lower).toContain("rollback:");
  });
});
