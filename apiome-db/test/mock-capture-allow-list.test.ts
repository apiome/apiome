/**
 * Structural assertions over the mock capture allow-list migration (#7730, RMK-6).
 *
 * V511 lets a workspace name the networks whose tagged mock calls are recorded without an API key:
 *
 *   1. It sets its own search path first and comes after V461, which made the settings table.
 *   2. The list is of `cidr`, is never null and is empty for every workspace, so nobody is allowed.
 *   3. The list is bounded and holds no null.
 *   4. A change to the list, and only that, notifies the mock on the channel it listens to.
 *
 * `apiome-rest/tests/test_pact_capture_db.py` proves the same rules against a migrated database.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V511__mock_capture_allow_list_7730.sql";

let ddl = "";

beforeAll(async () => {
  const sql = await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8");
  ddl = sql.replace(/--[^\n]*/g, "").replace(/\s+/g, " ").toLowerCase();
});

describe("mock capture allow-list migration (RMK-6)", () => {
  it("is present in scripts/ and ordered after the capture tables", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(files.indexOf("V461__mock_consumer_capture_7319.sql"));
  });

  it("sets its own search path before changing anything", () => {
    expect(ddl.trim().startsWith("set search_path to apiome, public")).toBe(true);
  });

  it("allows no address by default", () => {
    expect(ddl).toContain("add column if not exists capture_allowed_cidrs cidr[] not null default '{}'");
  });

  it("bounds the list and refuses a null in it", () => {
    expect(ddl).toContain(
      "check (cardinality(capture_allowed_cidrs) <= 100 and array_position(capture_allowed_cidrs, null) is null)",
    );
  });

  it("notifies the mock only when the list changes", () => {
    expect(ddl).toContain("pg_notify('apiome_mock_spec_published', v_tenant_slug || '/~capture/settings')");
    expect(ddl).toContain("when (cardinality(new.capture_allowed_cidrs) > 0)");
    expect(ddl).toContain("when (new.capture_allowed_cidrs is distinct from old.capture_allowed_cidrs)");
  });
});
