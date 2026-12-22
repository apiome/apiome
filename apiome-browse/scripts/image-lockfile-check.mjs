#!/usr/bin/env node
/**
 * Checks that the packages installed in the apiome-browse image are the versions the root yarn.lock
 * names (RCB-41, #7620). The image is built from the lockfile; this check proves it after the fact,
 * so a Dockerfile change that installs outside the lockfile fails CI instead of shipping.
 *
 * Plain Node (no dependencies, no TypeScript), so it runs inside the image and on a CI runner alike.
 *
 * Usage:
 *   # Inside the image: print the installed packages as JSON (the script is fed on stdin).
 *   docker run --rm -i --entrypoint node <image> --input-type=module - list /app/node_modules \
 *     < apiome-browse/scripts/image-lockfile-check.mjs > installed.json
 *   # On the runner: compare that list with yarn.lock; exits 1 and names each mismatch.
 *   node apiome-browse/scripts/image-lockfile-check.mjs compare installed.json yarn.lock
 */

import { lstatSync, readdirSync, readFileSync } from "node:fs";
import path from "node:path";

/**
 * Parses a Yarn Berry (v2+) lockfile into the versions it pins per package name.
 *
 * Each entry has a `resolution: "<name>@<protocol>:<ref>"` line and a `version:` line. The name comes
 * from the resolution (so an npm alias is keyed by the real package's name, which is what its installed
 * package.json says) and the version from `version:` (so a `patch:` resolution keys by its base version).
 * The `__metadata` block and entries without both lines are ignored.
 *
 * @param {string} text - Contents of yarn.lock.
 * @returns {Map<string, Set<string>>} Package name → every version the lockfile pins for it.
 */
export function parseYarnLock(text) {
  /** @type {Map<string, Set<string>>} */
  const locked = new Map();
  for (const block of text.split(/\r?\n(?=\S)/)) {
    const resolution = /^\s+resolution:\s+"?(.+?)"?\s*$/m.exec(block);
    const version = /^\s+version:\s+"?(.+?)"?\s*$/m.exec(block);
    if (!resolution || !version) continue;
    const name = packageNameOfLocator(resolution[1]);
    if (!name) continue;
    if (!locked.has(name)) locked.set(name, new Set());
    locked.get(name).add(version[1]);
  }
  return locked;
}

/**
 * Extracts the package name from a Yarn locator such as `next@npm:16.2.3`, `@types/node@npm:25.6.0` or
 * `resolve@patch:resolve@npm%3A1.22.8#~builtin<compat/resolve>`.
 *
 * @param {string} locator - A `resolution:` value from yarn.lock.
 * @returns {string | null} The package name, or null when the locator has no `@` after the name.
 */
export function packageNameOfLocator(locator) {
  const at = locator.indexOf("@", locator.startsWith("@") ? 1 : 0);
  return at > 0 ? locator.slice(0, at) : null;
}

/**
 * Lists every package installed under a node_modules directory, nested ones included.
 *
 * Symlinks are skipped (with the node-modules linker they are workspace links, not installed
 * packages), as are dot-entries such as `.bin` and `.yarn-state.yml`. A directory without a readable
 * package.json carrying a name and a version is skipped too.
 *
 * @param {string} nodeModulesDir - Path to a node_modules directory.
 * @returns {{ name: string, version: string, path: string }[]} Installed packages, `path` relative
 *   to `nodeModulesDir`, sorted by path.
 */
export function listInstalled(nodeModulesDir) {
  /** @type {{ name: string, version: string, path: string }[]} */
  const installed = [];

  /**
   * Visits one node_modules directory.
   * @param {string} dir - Absolute path of the node_modules directory.
   */
  const visit = (dir) => {
    for (const entry of safeReaddir(dir)) {
      if (entry.startsWith(".")) continue;
      const entryPath = path.join(dir, entry);
      if (!isRealDirectory(entryPath)) continue;
      if (entry.startsWith("@")) {
        for (const scoped of safeReaddir(entryPath)) {
          visitPackage(path.join(entryPath, scoped));
        }
      } else {
        visitPackage(entryPath);
      }
    }
  };

  /**
   * Records one package directory and descends into its own node_modules.
   * @param {string} pkgDir - Absolute path of the package directory.
   */
  const visitPackage = (pkgDir) => {
    if (!isRealDirectory(pkgDir)) return;
    const manifest = readManifest(path.join(pkgDir, "package.json"));
    if (manifest) {
      installed.push({
        name: manifest.name,
        version: manifest.version,
        path: path.relative(nodeModulesDir, pkgDir).split(path.sep).join("/"),
      });
    }
    const nested = path.join(pkgDir, "node_modules");
    if (isRealDirectory(nested)) visit(nested);
  };

  visit(nodeModulesDir);
  return installed.sort((a, b) => a.path.localeCompare(b.path));
}

/**
 * Compares installed packages with the lockfile.
 *
 * @param {{ name: string, version: string, path: string }[]} installed - Output of listInstalled().
 * @param {Map<string, Set<string>>} locked - Output of parseYarnLock().
 * @returns {string[]} One human-readable line per package whose name or version yarn.lock does not
 *   pin; empty when the install matches the lockfile.
 */
export function compareWithLockfile(installed, locked) {
  const mismatches = [];
  for (const pkg of installed) {
    const versions = locked.get(pkg.name);
    if (!versions) {
      mismatches.push(`${pkg.path}: ${pkg.name}@${pkg.version} is not in yarn.lock`);
    } else if (!versions.has(pkg.version)) {
      const expected = [...versions].sort().join(", ");
      mismatches.push(
        `${pkg.path}: ${pkg.name}@${pkg.version} differs from yarn.lock (${expected})`,
      );
    }
  }
  return mismatches;
}

/**
 * Command-line entry point.
 *
 * @param {string[]} args - `list <node_modules>` or `compare <installed.json> <yarn.lock>`.
 * @returns {number} Process exit code: 0 on success, 1 on mismatches, 2 on bad usage.
 */
export function main(args) {
  const [command, ...rest] = args;
  if (command === "list" && rest.length === 1) {
    process.stdout.write(`${JSON.stringify(listInstalled(rest[0]), null, 2)}\n`);
    return 0;
  }
  if (command === "compare" && rest.length === 2) {
    const installed = JSON.parse(readFileSync(rest[0], "utf8"));
    if (!Array.isArray(installed) || installed.length === 0) {
      console.error(`No installed packages in ${rest[0]}: the image's node_modules was not read.`);
      return 1;
    }
    const mismatches = compareWithLockfile(installed, parseYarnLock(readFileSync(rest[1], "utf8")));
    if (mismatches.length > 0) {
      console.error(`${mismatches.length} installed package(s) differ from ${rest[1]}:`);
      for (const line of mismatches) console.error(`  ${line}`);
      return 1;
    }
    console.log(`All ${installed.length} installed packages match ${rest[1]}.`);
    return 0;
  }
  console.error(
    "Usage: image-lockfile-check.mjs list <node_modules> | compare <installed.json> <yarn.lock>",
  );
  return 2;
}

/**
 * Reads a directory's entries, treating an unreadable or missing directory as empty.
 * @param {string} dir - Directory path.
 * @returns {string[]} Entry names.
 */
function safeReaddir(dir) {
  try {
    return readdirSync(dir);
  } catch {
    return [];
  }
}

/**
 * Whether a path is a directory and not a symlink.
 * @param {string} p - Path to test.
 * @returns {boolean} True for a real directory.
 */
function isRealDirectory(p) {
  try {
    return lstatSync(p).isDirectory();
  } catch {
    return false;
  }
}

/**
 * Reads a package.json, returning its name and version when both are strings.
 * @param {string} file - Path to package.json.
 * @returns {{ name: string, version: string } | null} The manifest's identity, or null.
 */
function readManifest(file) {
  try {
    const { name, version } = JSON.parse(readFileSync(file, "utf8"));
    return typeof name === "string" && typeof version === "string" ? { name, version } : null;
  } catch {
    return null;
  }
}

// Run as a CLI when executed directly, or when fed on stdin (`node --input-type=module - …`, where
// process.argv[1] is "-" or absent) — never when imported by the tests.
const invokedPath = process.argv[1];
const isCli =
  invokedPath === undefined ||
  invokedPath === "-" ||
  import.meta.url === `file://${path.resolve(invokedPath)}`;
if (isCli && !process.env.VITEST) {
  process.exitCode = main(process.argv.slice(2));
}
