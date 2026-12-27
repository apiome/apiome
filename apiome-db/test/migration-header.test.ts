/**
 * Every new migration says which ticket it belongs to, what it locks and how to undo it (#7797).
 *
 * The header is the comment block above the first statement; `migration-template.sql` is the one to
 * copy. Scripts up to `LAST_UNCHECKED_VERSION` were released before the rule and are left as they
 * are: a changed comment changes a script's checksum. This test reads files, so it needs no database.
 */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const PACKAGE_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const SCRIPTS_DIR = path.join(PACKAGE_DIR, "scripts");

/** The newest script released before headers were checked. Never raise it. */
const LAST_UNCHECKED_VERSION = 511;

/** What a header must hold. A value still starting with `<` is the template's placeholder. */
const REQUIRED = [
  { part: "ticket", pattern: /#\d+/ },
  { part: "lock impact", pattern: /^--[ \t]*Lock impact:[ \t]*(?:\n--[ \t]*)?(?!Rollback\b)[^\s<-]/m },
  { part: "rollback", pattern: /^--[ \t]*Rollback(?: notes)?\b[^:\n]*:[ \t]*(?:\n--[ \t]*)?(?!Lock impact:)[^\s<]/m },
] as const;

/**
 * The comment block a script opens with: every line before the first one that is neither blank nor a
 * `--` comment.
 *
 * @param sql - Script text.
 * @returns The header lines, joined with newlines.
 */
function header(sql: string): string {
  const lines = sql.split(/\r?\n/);
  const end = lines.findIndex((line) => line.trim() !== "" && !line.startsWith("--"));
  return lines.slice(0, end < 0 ? lines.length : end).join("\n");
}

/**
 * The parts a script's header lacks.
 *
 * @param sql - Script text.
 * @returns Names from {@link REQUIRED}, in its order; empty for a complete header.
 */
function missingParts(sql: string): string[] {
  const block = header(sql);
  return REQUIRED.filter(({ pattern }) => !pattern.test(block)).map(({ part }) => part);
}

const COMPLETE = [
  "-- Add a column (#1234).",
  "--",
  "-- Lock impact: ACCESS EXCLUSIVE on apiome.t for the catalog change only.",
  "--",
  "-- Rollback:",
  "--   ALTER TABLE apiome.t DROP COLUMN IF EXISTS c;",
  "",
  "SET search_path TO apiome, public;",
].join("\n");

describe("missingParts", () => {
  it("accepts a complete header", () => {
    expect(missingParts(COMPLETE)).toEqual([]);
    expect(missingParts(COMPLETE.replace("Rollback:", "Rollback notes:"))).toEqual([]);
  });

  it("reports everything for a script with no header", () => {
    expect(missingParts("SELECT 1;")).toEqual(["ticket", "lock impact", "rollback"]);
  });

  it("does not count what follows the first statement", () => {
    expect(missingParts(`SELECT 1;\n${COMPLETE}`)).toEqual(["ticket", "lock impact", "rollback"]);
  });

  it("does not count an empty section", () => {
    const empty = "-- #1234\n-- Lock impact:\n--\n-- Rollback:\n\nSELECT 1;";
    expect(missingParts(empty)).toEqual(["lock impact", "rollback"]);
  });

  it("does not take the next heading for the content of an empty section", () => {
    const noLock = "-- #1234\n-- Lock impact:\n-- Rollback:\n--   DROP TABLE apiome.t;\n\nSELECT 1;";
    expect(missingParts(noLock)).toEqual(["lock impact"]);
    const noRollback = "-- #1234\n-- Rollback:\n-- Lock impact: none.\n\nSELECT 1;";
    expect(missingParts(noRollback)).toEqual(["rollback"]);
  });

  it("rejects the template until it is filled in", () => {
    const template = fs.readFileSync(path.join(PACKAGE_DIR, "migration-template.sql"), "utf8");
    expect(missingParts(template)).toEqual(["ticket", "lock impact", "rollback"]);
  });

  it("accepts the template once its placeholders are replaced", () => {
    const template = fs.readFileSync(path.join(PACKAGE_DIR, "migration-template.sql"), "utf8");
    expect(missingParts(template.replace("#<issue>", "#1234").replace(/<[^<>\n]+>/g, "none"))).toEqual([]);
  });
});

describe("migration scripts", () => {
  const files = fs.readdirSync(SCRIPTS_DIR).filter((f) => /^V\d.*__.*\.sql$/.test(f)).sort();

  it(`newer than V${LAST_UNCHECKED_VERSION} state their ticket, lock impact and rollback`, () => {
    const offenders = files
      .filter((file) => Number(/^V(\d+)/.exec(file)![1]) > LAST_UNCHECKED_VERSION)
      .flatMap((file) =>
        missingParts(fs.readFileSync(path.join(SCRIPTS_DIR, file), "utf8")).map((part) => `${file}: ${part}`),
      );
    expect(offenders).toEqual([]);
  });
});
