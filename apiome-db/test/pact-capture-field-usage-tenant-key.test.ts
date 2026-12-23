/**
 * Structural assertions over the field usage tenant key migration (REL-2, #8082).
 *
 * V505 closes a single-column reference V465 (PFX-9.8, #7326) left between two tenant-carrying
 * tables:
 *
 *   1. It sets its own search path first and comes after V504.
 *   2. The capture session gains UNIQUE (id, tenant_id), so a composite reference can name it.
 *   3. Field usage names its session through (session_id, tenant_id), ON DELETE CASCADE as before,
 *      and the single-column key it replaces is dropped.
 *   4. The new reference is indexed, led by its columns (the #7195 coverage gate).
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V505__pact_capture_field_usage_tenant_key_8082.sql";
const PREVIOUS = "V504__write_once_guards_allow_fk_actions_7781.sql";

/** Comments and `COMMENT ON` prose removed, whitespace collapsed, lowercased. */
function statementsOf(sql: string): string {
  return sql
    .replace(/--[^\n]*/g, "")
    .replace(/COMMENT ON [\s\S]*?';\n/g, "")
    .replace(/\s+/g, " ")
    .toLowerCase();
}

let ddl = "";

beforeAll(async () => {
  ddl = statementsOf(await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8"));
});

describe("V505: field usage names a session of its own tenant (#8082)", () => {
  it("is present in scripts/ and ordered after V504", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files).toContain(MIGRATION);
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(files.indexOf(PREVIOUS));
  });

  it("sets its own search path before changing anything", () => {
    expect(ddl.trim().startsWith("set search_path to apiome, public")).toBe(true);
  });

  it("gives the capture session a key on (id, tenant_id)", () => {
    expect(ddl).toContain(
      "add constraint mock_consumer_capture_session_id_tenant_key unique (id, tenant_id)",
    );
  });

  it("replaces the single-column session reference with a composite one", () => {
    expect(ddl).toContain("drop constraint if exists mock_consumer_capture_field_usage_session_id_fkey");
    expect(ddl).toContain(
      "foreign key (session_id, tenant_id) references apiome.mock_consumer_capture_session (id, tenant_id) on delete cascade",
    );
  });

  it("indexes the new reference, led by its columns", () => {
    expect(ddl).toContain("on mock_consumer_capture_field_usage (session_id, tenant_id)");
  });
});
