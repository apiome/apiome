/**
 * `backup dump` (RDB-4 / #7773): one dated full backup per day, written through the streamed,
 * encrypted, manifested path. The cases that failed before the fix: a same-day re-run deleted the
 * existing backup before `pg_dump` ran, and the output was unencrypted SQL with no checksum.
 */

import crypto from "node:crypto";
import { mkdtemp, readFile, readdir, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { Readable } from "node:stream";

import type pg from "pg";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { KEY_BYTES, isEncryptedArtifact } from "../src/backup/crypto.js";
import { createDumpBackup, dumpBackupId, formatDate } from "../src/backup/dump.js";
import { listBackups } from "../src/backup/engine.js";
import { decryptBackupToFile, type PgDumpOpener } from "../src/backup/full.js";
import { sha256 } from "../src/backup/manifest.js";
import { CliError } from "../src/errors.js";

let dir: string;
let offsite: string;

beforeEach(async () => {
  dir = await mkdtemp(path.join(tmpdir(), "apiome-dump-"));
  offsite = await mkdtemp(path.join(tmpdir(), "apiome-dump-off-"));
});
afterEach(async () => {
  await rm(dir, { recursive: true, force: true });
  await rm(offsite, { recursive: true, force: true });
});

/** A connection that answers the queries a full capture runs (one table, no migration history). */
function fakeClient(): pg.Client & { sql: string[] } {
  const sql: string[] = [];
  const query = async (text: string) => {
    sql.push(text.trim().replace(/\s+/g, " "));
    if (/pg_export_snapshot/.test(text)) return { rows: [{ snapshot: "snap-1" }] };
    if (/FROM pg_class c/.test(text)) return { rows: [{ schema: "apiome", name: "projects" }] };
    if (/count\(\*\)/.test(text)) return { rows: [{ count: "3" }] };
    if (/to_regclass/.test(text)) return { rows: [{ reg: null }] };
    return { rows: [] };
  };
  return { query, sql } as unknown as pg.Client & { sql: string[] };
}

/** A `pg_dump` that prints `body` and exits 0. */
function dumps(body: Buffer): PgDumpOpener {
  return () => ({ stream: Readable.from([body]), done: async () => undefined });
}

/** A `pg_dump` that prints part of a dump and then exits non-zero. */
const failingDump: PgDumpOpener = () => ({
  stream: Readable.from([Buffer.from("PGDMP half of a dump")]),
  done: async () => {
    throw new CliError("pg_dump failed: connection lost");
  },
});

const noon = new Date(2026, 5, 23, 12, 0, 0);
const evening = new Date(2026, 5, 23, 20, 0, 0);

describe("formatDate / dumpBackupId", () => {
  it("names the backup after the local calendar day", () => {
    expect(formatDate(new Date(2026, 0, 5, 23, 59))).toBe("2026-01-05");
    expect(dumpBackupId(noon)).toBe("backup-2026-06-23");
  });
});

describe("createDumpBackup", () => {
  it("writes an encrypted archive with a manifest, not plain SQL", async () => {
    const key = crypto.randomBytes(KEY_BYTES);
    const archive = crypto.randomBytes(40_000);
    const result = await createDumpBackup(fakeClient(), {}, { dir, key, now: noon }, dumps(archive));

    expect(result.replaced).toBe(false);
    expect((await readdir(dir)).sort()).toEqual([
      "backup-2026-06-23.dump.enc",
      "backup-2026-06-23.manifest.json",
    ]);
    const onDisk = await readFile(result.path);
    expect(isEncryptedArtifact(onDisk)).toBe(true);
    expect(onDisk.includes(archive.subarray(0, 64))).toBe(false);
    expect(result.manifest).toMatchObject({
      id: "backup-2026-06-23",
      kind: "full",
      encrypted: true,
      sizeBytes: onDisk.length,
      sha256: sha256(onDisk),
      tableCounts: { "apiome.projects": 3 },
    });

    // It is an ordinary full backup: listed, and decrypts back to the pg_dump archive.
    expect((await listBackups(dir)).map((b) => b.id)).toEqual(["backup-2026-06-23"]);
    const plain = path.join(dir, "restored.dump");
    await decryptBackupToFile(dir, result.manifest, key, plain);
    expect((await readFile(plain)).equals(archive)).toBe(true);
  });

  it("asks pg_dump for the compressed custom format in the counted snapshot", async () => {
    const seen: unknown[][] = [];
    const open: PgDumpOpener = (...args) => {
      seen.push(args.slice(1));
      return dumps(Buffer.from("x"))(...args);
    };
    await createDumpBackup(fakeClient(), {}, { dir, key: null, now: noon }, open);
    expect(seen).toEqual([["custom", "snap-1"]]);
  });

  it("keeps the day's existing backup when a re-run fails", async () => {
    const key = crypto.randomBytes(KEY_BYTES);
    const first = await createDumpBackup(fakeClient(), {}, { dir, key, now: noon }, dumps(Buffer.from("good dump")));
    const artifactBefore = await readFile(first.path);
    const manifestBefore = await readFile(path.join(dir, "backup-2026-06-23.manifest.json"), "utf8");

    const client = fakeClient();
    await expect(createDumpBackup(client, {}, { dir, key, now: evening }, failingDump)).rejects.toThrow(
      /pg_dump failed/,
    );

    // On main the existing file was removed before pg_dump ran, so the day had no backup left.
    expect((await readFile(first.path)).equals(artifactBefore)).toBe(true);
    expect(await readFile(path.join(dir, "backup-2026-06-23.manifest.json"), "utf8")).toBe(manifestBefore);
    expect((await readdir(dir)).sort()).toEqual([
      "backup-2026-06-23.dump.enc",
      "backup-2026-06-23.manifest.json",
    ]);
    expect(client.sql.at(-1)).toBe("ROLLBACK");
  });

  it("replaces the day's backup once a re-run succeeds", async () => {
    const key = crypto.randomBytes(KEY_BYTES);
    await createDumpBackup(fakeClient(), {}, { dir, key, now: noon }, dumps(Buffer.from("morning")));
    const second = await createDumpBackup(fakeClient(), {}, { dir, key, now: evening }, dumps(Buffer.from("evening")));

    expect(second.replaced).toBe(true);
    expect(second.manifest.createdAt).toBe(evening.toISOString());
    const plain = path.join(dir, "restored.dump");
    await decryptBackupToFile(dir, second.manifest, key, plain);
    expect(await readFile(plain, "utf8")).toBe("evening");
    expect(await listBackups(dir)).toHaveLength(1);
  });

  it("leaves one artifact when a re-run switches encryption on", async () => {
    await createDumpBackup(fakeClient(), {}, { dir, offsiteDir: offsite, key: null, now: noon }, dumps(Buffer.from("a")));
    await createDumpBackup(
      fakeClient(),
      {},
      { dir, offsiteDir: offsite, key: crypto.randomBytes(KEY_BYTES), now: evening },
      dumps(Buffer.from("b")),
    );
    const expected = ["backup-2026-06-23.dump.enc", "backup-2026-06-23.manifest.json"];
    expect((await readdir(dir)).sort()).toEqual(expected);
    expect((await readdir(offsite)).sort()).toEqual(expected);
  });

  it("leaves files of the earlier plain-SQL scheme alone", async () => {
    const { writeFile } = await import("node:fs/promises");
    await writeFile(path.join(dir, "backup-2026-06-22.sql"), "old full");
    await writeFile(path.join(dir, "backup-2026-06-23.sql.patch"), "old patch");
    await createDumpBackup(fakeClient(), {}, { dir, key: null, now: noon }, dumps(Buffer.from("new")));
    const names = await readdir(dir);
    expect(names).toContain("backup-2026-06-22.sql");
    expect(names).toContain("backup-2026-06-23.sql.patch");
    expect(await readFile(path.join(dir, "backup-2026-06-22.sql"), "utf8")).toBe("old full");
  });
});
