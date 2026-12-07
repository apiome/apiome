/**
 * No migration drops a schema or a database, or empties a table, unless it is listed below.
 *
 * `apiome-db migrate` is the image's default command and runs on every deploy. A script that drops
 * or empties things is one wrong history table away from destroying live data: the first release
 * of V001 began with `DROP SCHEMA IF EXISTS apiome CASCADE`, and a database whose history could not
 * be found ran it again over every tenant's data (#7770). This test reads the scripts, so it needs
 * no database.
 */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const SCRIPTS_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "scripts");

/** Statements that destroy a schema, a database or a table's rows. */
const DESTRUCTIVE = [
  { kind: "DROP SCHEMA", pattern: /\bdrop\s+schema\b/i },
  { kind: "DROP DATABASE", pattern: /\bdrop\s+database\b/i },
  // `BEFORE TRUNCATE ON t` (a trigger event) and `GRANT TRUNCATE ON` are not statements that empty
  // a table; `INSERT OR TRUNCATE OR …` lists trigger events too.
  { kind: "TRUNCATE", pattern: /\btruncate\b(?!\s+(?:on|or)\b)/i },
] as const;

/**
 * Released scripts allowed one destructive statement each, with the reason.
 * Keyed by filename; the value is the kind of statement allowed.
 */
const ALLOWED: Readonly<Record<string, string>> = {
  // Drops the obsolete `otr` registry schema left by two removed pre-Flyway scripts; never `apiome`.
  "V111__consolidate_the_type_registry_into_objec.sql": "DROP SCHEMA",
};

/**
 * Remove comments and `COMMENT ON … IS '…';` statements (strings may continue on the next line), so prose that names a statement
 * ("safe to truncate") does not count as one.
 *
 * @param sql - Script text.
 * @returns The statements only.
 */
function stripCommentary(sql: string): string {
  return sql
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/--[^\n]*/g, "")
    .replace(/\bcomment\s+on\b[\s\S]*?\bis\s+(?:'(?:[^']|'')*'\s*)+;/gi, "");
}

/**
 * The destructive statement kinds a script contains.
 *
 * @param sql - Script text.
 * @returns Kinds such as `DROP SCHEMA`, in {@link DESTRUCTIVE} order.
 */
function destructiveKinds(sql: string): string[] {
  const body = stripCommentary(sql);
  return DESTRUCTIVE.filter(({ pattern }) => pattern.test(body)).map(({ kind }) => kind);
}

describe("destructiveKinds", () => {
  it("finds a schema drop", () => {
    expect(destructiveKinds("DROP SCHEMA IF EXISTS apiome CASCADE;")).toEqual(["DROP SCHEMA"]);
  });

  it("finds a database drop and a truncate", () => {
    expect(destructiveKinds("DROP DATABASE apiome;\nTRUNCATE apiome.users;")).toEqual([
      "DROP DATABASE",
      "TRUNCATE",
    ]);
    expect(destructiveKinds("truncate table apiome.users cascade;")).toEqual(["TRUNCATE"]);
  });

  it("ignores trigger events and grants", () => {
    expect(destructiveKinds("CREATE TRIGGER t BEFORE TRUNCATE ON apiome.signup FOR EACH STATEMENT EXECUTE FUNCTION f();")).toEqual([]);
    expect(destructiveKinds("CREATE TRIGGER t AFTER INSERT OR TRUNCATE OR DELETE ON x EXECUTE FUNCTION f();")).toEqual([]);
    expect(destructiveKinds("GRANT TRUNCATE ON apiome.x TO r;")).toEqual([]);
  });

  it("ignores comments and COMMENT ON text", () => {
    expect(destructiveKinds("-- DROP SCHEMA apiome\n/* TRUNCATE x; */\nSELECT 1;")).toEqual([]);
    expect(destructiveKinds("COMMENT ON TABLE x IS 'A cache. It''s safe to truncate.';")).toEqual([]);
    expect(destructiveKinds("COMMENT ON TABLE x IS\n  'A cache. '\n  'Safe to truncate.';")).toEqual([]);
    expect(destructiveKinds("COMMENT ON TABLE x IS 'c';\nTRUNCATE x;")).toEqual(["TRUNCATE"]);
  });
});

describe("migration scripts", () => {
  const files = fs.readdirSync(SCRIPTS_DIR).filter((f) => /^V\d.*__.*\.sql$/.test(f)).sort();

  it("drop no schema or database and truncate no table outside the allowlist", () => {
    const offenders = files.flatMap((file) =>
      destructiveKinds(fs.readFileSync(path.join(SCRIPTS_DIR, file), "utf8"))
        .filter((kind) => ALLOWED[file] !== kind)
        .map((kind) => `${file}: ${kind}`),
    );
    expect(offenders).toEqual([]);
  });

  it("never drop the apiome schema, even in an allowed script", () => {
    const dropsApiome = files.filter((file) =>
      /\bdrop\s+schema\s+(?:if\s+exists\s+)?"?apiome"?\b/i.test(
        stripCommentary(fs.readFileSync(path.join(SCRIPTS_DIR, file), "utf8")),
      ),
    );
    expect(dropsApiome).toEqual([]);
  });

  it("list only allowlisted scripts that exist and still need it", () => {
    for (const [file, kind] of Object.entries(ALLOWED)) {
      expect(files).toContain(file);
      expect(destructiveKinds(fs.readFileSync(path.join(SCRIPTS_DIR, file), "utf8"))).toContain(kind);
    }
  });
});
