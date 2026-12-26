/**
 * The database documentation matches the tree and the CLI it describes (#7797).
 *
 * `apiome-db/docs/README.md` once listed scripts that did not exist and told the reader to pipe every
 * script through `psql`, which begins with a `DROP SCHEMA` and records no history. It is now only a
 * pointer. The command list in `apiome-db/README.md` and the deploy runbook's §5 are compared with
 * `src/cli.ts`, so a command or option cannot be added without being written down. No database.
 */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const PACKAGE_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const POINTER = path.join(PACKAGE_DIR, "docs", "README.md");

/**
 * Read a file below the package directory.
 *
 * @param relative - Path relative to `apiome-db/`.
 * @returns The file's text.
 */
function read(relative: string): string {
  return fs.readFileSync(path.join(PACKAGE_DIR, relative), "utf8");
}

/**
 * The names `src/cli.ts` registers: commands, command aliases and long options.
 *
 * @returns Each name once; `commands` without their `<argument>` part.
 */
function cliNames(): { commands: string[]; options: string[] } {
  const source = read("src/cli.ts");
  const matches = (pattern: RegExp) => [...new Set([...source.matchAll(pattern)].map((m) => m[1]!))];
  return {
    commands: matches(/\.(?:command|alias)\(\s*"([a-z][a-z-]*)/g),
    options: matches(/\.(?:option|requiredOption)\(\s*"(?:-\w, )?(--[a-z-]+)/g),
  };
}

/**
 * Whether a text names a command or option as a whole word (`repl` is not named by `replace`).
 *
 * @param text - Text to search.
 * @param name - Command or option name.
 * @returns True when the name stands on its own.
 */
function names(text: string, name: string): boolean {
  return new RegExp(`(?<![\\w-])${name}(?![\\w-])`).test(text);
}

describe("apiome-db/docs/README.md", () => {
  const pointer = fs.readFileSync(POINTER, "utf8");

  it("gives no way to apply or restore SQL by hand", () => {
    expect(pointer).not.toMatch(/\bpsql\b|\bpg_restore\b|scripts\/\*\.sql|\d{8}-\d{6}\.sql/);
  });

  it("points at the package README and the runbooks", () => {
    for (const target of ["../README.md", "PRODUCTION_DEPLOY.md", "BACKUP_AND_DR.md"]) {
      expect(pointer).toContain(target);
    }
  });

  it("links only to files that exist", () => {
    const links = [...pointer.matchAll(/\]\(([^)#]+)(?:#[^)]*)?\)/g)].map((m) => m[1]!);
    const broken = links.filter((link) => !fs.existsSync(path.resolve(path.dirname(POINTER), link)));
    expect(broken).toEqual([]);
  });
});

describe("apiome-db/README.md", () => {
  const readme = read("README.md");
  const { commands, options } = cliNames();

  /**
   * The first fenced block of a section.
   *
   * @param heading - The section's heading line.
   * @returns The block's text.
   */
  const commandList = (heading: string): string => readme.slice(readme.indexOf(`\n${heading}`)).split("```")[1]!;

  it("is checked against the commands and options of src/cli.ts", () => {
    expect(commands).toEqual(expect.arrayContaining(["migrate", "provision-sample", "apikeys"]));
    expect(options).toEqual(expect.arrayContaining(["--scopes", "--yes"]));
  });

  it("names every command and alias in its command lists", () => {
    const lists = commandList("### Commands") + commandList("## Backups");
    expect(commands.filter((name) => !names(lists, name))).toEqual([]);
  });

  it("names every option", () => {
    expect(options.filter((name) => !names(readme, name))).toEqual([]);
  });
});

describe("PRODUCTION_DEPLOY.md §5", () => {
  it("names only command groups and commands that exist", () => {
    const runbook = read("../docs/runbooks/PRODUCTION_DEPLOY.md");
    const section = runbook.slice(runbook.indexOf("\n## 5. "), runbook.indexOf("\n## 6. "));
    const listed = /reference \(([^)]+)\)/.exec(section)?.[1]?.split("/").map((s) => s.trim()) ?? [];
    expect(listed.length).toBeGreaterThan(0);
    expect(listed.filter((name) => !cliNames().commands.includes(name))).toEqual([]);
  });
});
