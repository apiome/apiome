/**
 * Structural assertions over the field usage and other protocols migration (#7326, PFX-9.8).
 *
 * V465 extends the PFX-9.1 capture store:
 *
 *   1. It sets its own search path first and comes after the pact stub migration.
 *   2. Every captured call names its protocol (default `http`, so existing rows are REST calls), and
 *      only a gRPC call may store a gRPC status code (0–16).
 *   3. Field usage goes with its tenant and its session, one row per session and operation, with a
 *      bounded list of paths, a known source and an expiry.
 *   4. Every new foreign key is indexed (the unique key leads with `session_id`), and expiry is
 *      indexed for the sweeper.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V465__pact_capture_protocols_field_usage_7326.sql";

/** Comments and `COMMENT ON` prose removed, whitespace collapsed, lowercased. */
function statementsOf(sql: string): string {
  return sql
    .replace(/--[^\n]*/g, "")
    .replace(/COMMENT ON [\s\S]*?';\n/g, "")
    .replace(/\s+/g, " ")
    .toLowerCase();
}

/** The body of one `CREATE TABLE` statement. */
function tableOf(ddl: string, name: string): string {
  const start = ddl.indexOf(`create table if not exists ${name} (`);
  expect(start).toBeGreaterThanOrEqual(0);
  return ddl.slice(start, ddl.indexOf(");", start));
}

let ddl = "";

beforeAll(async () => {
  ddl = statementsOf(await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8"));
});

describe("capture protocols and field usage migration (PFX-9.8)", () => {
  it("is present in scripts/ and ordered after the pact stub migration", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files).toContain(MIGRATION);
    expect(files.indexOf(MIGRATION)).toBeGreaterThan(files.indexOf("V464__pact_stub_7325.sql"));
  });

  it("sets its own search path before changing anything", () => {
    expect(ddl.trim().startsWith("set search_path to apiome, public")).toBe(true);
  });

  it("gives every call a protocol, http by default, from a known list", () => {
    expect(ddl).toContain("add column if not exists protocol varchar(8) not null default 'http'");
    expect(ddl).toContain("check (protocol in ('http', 'graphql', 'grpc', 'message'))");
  });

  it("lets only a gRPC call store a gRPC status code", () => {
    expect(ddl).toContain("drop constraint if exists mock_consumer_capture_call_status_check");
    expect(ddl).toContain("(protocol = 'grpc' and status between 0 and 16)");
    expect(ddl).toContain("(protocol <> 'grpc' and status >= 100 and status < 600)");
  });

  it("removes field usage with its tenant and its session", () => {
    const table = tableOf(ddl, "mock_consumer_capture_field_usage");
    expect(table).toContain("references tenants(id) on delete cascade");
    expect(table).toContain("session_id uuid not null references mock_consumer_capture_session(id) on delete cascade");
  });

  it("keeps one bounded row per session and operation, with a known source and an expiry", () => {
    const table = tableOf(ddl, "mock_consumer_capture_field_usage");
    expect(table).toContain("unique (session_id, operation)");
    expect(table).toContain("jsonb_array_length(paths) <= 500");
    expect(table).toContain("check (source in ('sdk', 'browser', 'api'))");
    expect(table).toContain("expires_at timestamp with time zone not null");
  });

  it("indexes the tenant key and the expiry column", () => {
    expect(ddl).toContain("on mock_consumer_capture_field_usage (tenant_id)");
    expect(ddl).toContain("on mock_consumer_capture_field_usage (expires_at)");
  });
});
