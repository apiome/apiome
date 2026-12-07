/**
 * The scheduled-backup wrapper finds the CLI at the package root's `dist/cli.js` (#7771).
 *
 * The wrapper sits in `scripts/backup/`, and its first release resolved the root one level too
 * shallow (`apiome-db/scripts/dist/cli.js`), so every scheduled backup and prune failed with
 * "Cannot find module". These tests run the real script with a stub `node` on PATH that records
 * the script it is asked to run, so no build or database is needed.
 */

import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { afterEach, describe, expect, it } from "vitest";

const PACKAGE_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const WRAPPER = path.join(PACKAGE_ROOT, "scripts", "backup", "scheduled-backup.sh");
const tempDirs: string[] = [];

afterEach(() => {
  for (const dir of tempDirs.splice(0)) fs.rmSync(dir, { recursive: true, force: true });
});

/**
 * Run the wrapper with a stub `node` that logs its arguments instead of running them.
 *
 * @param args - Wrapper arguments (scope and slugs).
 * @param opts.root - Package root to run from; a copy of the layout with or without `dist/cli.js`.
 * @returns Exit status, stderr and the argument lines the stub saw (one per CLI invocation).
 */
function runWrapper(args: string[], opts: { dist: boolean; env?: Record<string, string> }) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "apiome-backup-wrapper-"));
  tempDirs.push(root);
  fs.mkdirSync(path.join(root, "scripts", "backup"), { recursive: true });
  fs.copyFileSync(WRAPPER, path.join(root, "scripts", "backup", "scheduled-backup.sh"));
  fs.chmodSync(path.join(root, "scripts", "backup", "scheduled-backup.sh"), 0o755);
  if (opts.dist) {
    fs.mkdirSync(path.join(root, "dist"));
    fs.writeFileSync(path.join(root, "dist", "cli.js"), "");
  }
  const bin = path.join(root, "bin");
  const log = path.join(root, "calls.log");
  fs.mkdirSync(bin);
  fs.writeFileSync(path.join(bin, "node"), `#!/bin/sh\necho "$@" >> "${log}"\n`, { mode: 0o755 });

  const res = spawnSync(path.join(root, "scripts", "backup", "scheduled-backup.sh"), args, {
    env: { PATH: `${bin}:/usr/bin:/bin`, APIOME_BACKUP_KEY: "00".repeat(32), ...opts.env },
    encoding: "utf8",
  });
  const calls = fs.existsSync(log) ? fs.readFileSync(log, "utf8").trim().split("\n") : [];
  return { status: res.status, stderr: res.stderr, calls, root };
}

describe("scheduled-backup.sh", () => {
  it("runs the CLI from the package root's dist/, not scripts/dist/", () => {
    const { status, calls, root } = runWrapper(["full"], { dist: true });
    expect(status).toBe(0);
    const cli = path.basename(root) + "/dist/cli.js"; // the temp root may be a symlink (macOS /var)
    expect(calls).toHaveLength(2);
    expect(calls[0]).toMatch(new RegExp(`${cli} backup create --full --require-encryption$`));
    expect(calls[1]).toMatch(new RegExp(`${cli} backup prune --keep-days 30 --keep-last 7$`));
    expect(calls[0]).not.toContain("scripts/dist");
  });

  it("passes tenant and project scopes through", () => {
    expect(runWrapper(["tenant", "acme"], { dist: true }).calls[0]).toContain("--tenant acme --require-encryption");
    expect(runWrapper(["project", "acme", "pets"], { dist: true }).calls[0]).toContain(
      "--tenant acme --project pets --require-encryption",
    );
  });

  it("prunes the off-site mirror only when an off-site policy is set (#7773)", () => {
    const unset = runWrapper(["full"], { dist: true });
    expect(unset.calls[1]).not.toContain("--offsite");

    const set = runWrapper(["full"], {
      dist: true,
      env: { APIOME_BACKUP_OFFSITE_KEEP_DAYS: "90", APIOME_BACKUP_OFFSITE_KEEP_LAST: "12" },
    });
    expect(set.status).toBe(0);
    expect(set.calls[1]).toMatch(
      /backup prune --keep-days 30 --keep-last 7 --offsite-keep-days 90 --offsite-keep-last 12$/,
    );

    const daysOnly = runWrapper(["full"], { dist: true, env: { APIOME_BACKUP_OFFSITE_KEEP_DAYS: "90" } });
    expect(daysOnly.calls[1]).toMatch(/--keep-last 7 --offsite-keep-days 90$/);
  });

  it("fails with a clear message when dist/cli.js is missing", () => {
    const { status, stderr, calls } = runWrapper(["full"], { dist: false });
    expect(status).toBe(2);
    expect(stderr).toContain("dist/cli.js not found");
    expect(calls).toEqual([]);
  });

  it("resolves the real checkout layout to apiome-db/dist/cli.js", () => {
    const script = fs.readFileSync(WRAPPER, "utf8");
    expect(script).toContain('"$(dirname "$0")/../.."');
  });
});
