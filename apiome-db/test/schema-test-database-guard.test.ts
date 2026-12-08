/**
 * RDB-26 (#7795): the database-backed tests must not pass by being skipped.
 *
 * Every test that needs a database is `describe.skipIf(!SCHEMA_TEST_URL)`, so a run without
 * `APIOME_DB_SCHEMA_TEST_URL` reports them green. Before #7795 the `cli` job ran the suite with no
 * database and the `schema` job, which had one, ran only the foreign-key index test: the
 * behavioural tests of V428–V431 had never run in CI.
 *
 * Two layers:
 *   1. The workflow: the `schema` job runs the whole suite with `APIOME_DB_SCHEMA_TEST_URL` set and
 *      `APIOME_DB_SCHEMA_TESTS_REQUIRED=1`.
 *   2. The guard: when `APIOME_DB_SCHEMA_TESTS_REQUIRED=1`, the URL must be set and name a
 *      database migrated to the current head — otherwise this fails instead of everything else
 *      skipping.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { describe, expect, it } from "vitest";

import { getMigrationStatus } from "../src/migrate.js";
import { PACKAGE_ROOT, SCHEMA_TEST_URL, withDatabase } from "./support/scratch-database.js";

const WORKFLOW = path.join(PACKAGE_ROOT, "..", ".github", "workflows", "apiome-db.yml");
const REQUIRED = process.env.APIOME_DB_SCHEMA_TESTS_REQUIRED?.trim() === "1";

/**
 * The text of one top-level job of a workflow: from `  <name>:` to the next two-space-indented
 * key (the next job), or the end of the file.
 *
 * @param yaml - the workflow file.
 * @param name - the job id.
 */
function jobBlock(yaml: string, name: string): string {
  const lines = yaml.split("\n");
  const start = lines.indexOf(`  ${name}:`);
  expect(start, `job ${name}`).toBeGreaterThan(-1);
  const rest = lines.slice(start + 1);
  const end = rest.findIndex((line) => /^ {2}[A-Za-z0-9_-]+:\s*$/.test(line));
  return [lines[start], ...(end === -1 ? rest : rest.slice(0, end))].join("\n");
}

describe("the schema job runs every database-backed test", () => {
  it("requires the schema test database for the whole job", async () => {
    const schema = jobBlock(await fs.readFile(WORKFLOW, "utf8"), "schema");
    expect(schema).toMatch(/^ {6}APIOME_DB_SCHEMA_TESTS_REQUIRED: ["']?1["']?$/m);
  });

  it("fails fast when the database URL is empty, then runs the whole suite", async () => {
    const schema = jobBlock(await fs.readFile(WORKFLOW, "utf8"), "schema");
    const guard = schema.indexOf('test -n "${APIOME_DB_SCHEMA_TEST_URL:-}"');
    const suite = schema.indexOf("run: yarn workspace apiome-db test");
    expect(guard, "guard step").toBeGreaterThan(-1);
    expect(suite, "whole-suite step").toBeGreaterThan(guard);
    // Not a single file: the whole suite.
    expect(schema).not.toMatch(/yarn workspace apiome-db vitest run test\//);
  });

  it("puts pg_dump and pg_restore on PATH for the backup round trip", async () => {
    const schema = jobBlock(await fs.readFile(WORKFLOW, "utf8"), "schema");
    for (const tool of ["pg_dump", "pg_restore"]) expect(schema).toContain(`"$bin/${tool}"`);
    expect(schema.indexOf('>> "$GITHUB_PATH"')).toBeLessThan(schema.indexOf("run: yarn workspace apiome-db test"));
  });
});

describe.runIf(REQUIRED)("the schema test database is there (APIOME_DB_SCHEMA_TESTS_REQUIRED=1)", () => {
  it("has APIOME_DB_SCHEMA_TEST_URL set", () => {
    expect(SCHEMA_TEST_URL, "APIOME_DB_SCHEMA_TEST_URL").not.toBe("");
  });

  it.skipIf(!SCHEMA_TEST_URL)("names a database migrated to the current head", async () => {
    const status = await withDatabase(SCHEMA_TEST_URL, (c) =>
      getMigrationStatus(c, path.join(PACKAGE_ROOT, "scripts"), { createTable: false }),
    );
    expect(status.pending, "pending migrations").toEqual([]);
  });
});
