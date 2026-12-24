/**
 * Scripts that run outside a transaction (`-- apiome:no-transaction`, #7777): how the header is
 * read, how a script is split into statements, and the convention that every such script is safe
 * to run again after it stopped half-way. The last block checks the real scripts in `scripts/`.
 */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { isNoTransactionScript, noTransactionProblems, splitStatements } from "../src/migration-script.js";

const SCRIPTS_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "scripts");

describe("isNoTransactionScript", () => {
  it("finds the header among the leading comments", () => {
    expect(isNoTransactionScript("-- apiome:no-transaction\nCREATE INDEX CONCURRENTLY i ON t (c);")).toBe(true);
    expect(isNoTransactionScript("-- Build an index (#1).\n--\n-- apiome:no-transaction\n\nSELECT 1;")).toBe(true);
    expect(isNoTransactionScript("\r\n-- APIOME:NO-TRANSACTION\r\nSELECT 1;")).toBe(true);
  });

  it("ignores the header after the first statement or inside other text", () => {
    expect(isNoTransactionScript("SELECT 1;\n-- apiome:no-transaction\n")).toBe(false);
    expect(isNoTransactionScript("-- not apiome:no-transaction\nSELECT 1;")).toBe(false);
    expect(isNoTransactionScript("CREATE TABLE t (c int);")).toBe(false);
  });
});

describe("splitStatements", () => {
  it("splits at top-level semicolons and drops empty pieces", () => {
    expect(splitStatements("SELECT 1;\n\nSELECT 2;;\n-- trailing comment\n")).toEqual(["SELECT 1", "SELECT 2"]);
  });

  it("keeps a statement without a final semicolon", () => {
    expect(splitStatements("SELECT 1; SELECT 2")).toEqual(["SELECT 1", "SELECT 2"]);
  });

  it("does not split inside strings, identifiers, comments or dollar-quoted bodies", () => {
    const sql = [
      "SELECT 'a;b', 'it''s;', E'x\\';y';",
      'SELECT 1 AS "odd;name";',
      "-- a comment; with a semicolon\nSELECT 2;",
      "/* block; /* nested; */ still; */ SELECT 3;",
      "CREATE FUNCTION f() RETURNS int LANGUAGE sql AS $fn$ SELECT 1; $fn$;",
      "DO $$ BEGIN PERFORM 1; END $$;",
    ].join("\n");
    const statements = splitStatements(sql);
    expect(statements).toHaveLength(6);
    expect(statements[0]).toBe("SELECT 'a;b', 'it''s;', E'x\\';y'");
    expect(statements[3]).toBe("/* block; /* nested; */ still; */ SELECT 3");
    expect(statements[4]).toContain("$fn$ SELECT 1; $fn$");
    expect(statements[5]).toBe("DO $$ BEGIN PERFORM 1; END $$");
  });

  it("treats a $ inside an identifier as part of it, not a quote", () => {
    expect(splitStatements("SELECT a$b$c FROM t; SELECT 2;")).toEqual(["SELECT a$b$c FROM t", "SELECT 2"]);
  });
});

describe("noTransactionProblems", () => {
  const header = "-- apiome:no-transaction\nSET search_path TO apiome, public;\n";

  it("accepts an index rebuilt with a DROP first", () => {
    const sql =
      header +
      "DROP INDEX CONCURRENTLY IF EXISTS apiome.idx_versions_x;\n" +
      "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_versions_x ON apiome.versions (x);\n" +
      "ANALYZE apiome.versions;\n";
    expect(noTransactionProblems(sql)).toEqual([]);
  });

  it("rejects a CREATE INDEX CONCURRENTLY with no DROP before it", () => {
    const sql = header + "CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS idx_x ON apiome.t (x);\n";
    expect(noTransactionProblems(sql)).toEqual([expect.stringContaining("builds index idx_x without first")]);
  });

  it("rejects a statement that is not safe to run twice", () => {
    const sql = header + "UPDATE apiome.t SET x = x + 1;\nCREATE INDEX CONCURRENTLY i ON apiome.t (x);\n";
    const problems = noTransactionProblems(sql);
    expect(problems).toHaveLength(2);
    expect(problems[0]).toContain("not safe to run twice: update apiome.t");
    expect(problems[1]).toContain("not safe to run twice: create index concurrently i");
  });

  it("rejects transaction control", () => {
    expect(noTransactionProblems(header + "BEGIN;\nCOMMIT;\n")).toEqual([
      expect.stringContaining("controls the transaction itself: begin"),
      expect.stringContaining("controls the transaction itself: commit"),
    ]);
  });

  it("rejects an empty script", () => {
    expect(noTransactionProblems("-- apiome:no-transaction\n")).toEqual(["the script has no statements"]);
  });

  it("accepts the other idempotent shapes", () => {
    const sql =
      header +
      "SET lock_timeout='1s';\n" +
      "ALTER TYPE apiome.kind ADD VALUE IF NOT EXISTS 'new';\n" +
      "REINDEX (VERBOSE) INDEX CONCURRENTLY apiome.idx_y;\n" +
      "ALTER TABLE apiome.t ADD COLUMN IF NOT EXISTS y int;\n" +
      "COMMENT ON INDEX apiome.idx_y IS 'why';\n" +
      "RESET lock_timeout;\n";
    expect(noTransactionProblems(sql)).toEqual([]);
  });
});

describe("migration scripts that run outside a transaction", () => {
  const files = fs.readdirSync(SCRIPTS_DIR).filter((f) => /^V\d.*__.*\.sql$/.test(f)).sort();

  it("are all safe to run again", () => {
    const offenders: Record<string, string[]> = {};
    for (const file of files) {
      const sql = fs.readFileSync(path.join(SCRIPTS_DIR, file), "utf8");
      if (!isNoTransactionScript(sql)) continue;
      const problems = noTransactionProblems(sql);
      if (problems.length > 0) offenders[file] = problems;
    }
    expect(offenders).toEqual({});
  });
});
