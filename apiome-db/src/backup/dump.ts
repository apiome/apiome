/**
 * `backup dump` — one dated, whole-database backup per calendar day.
 *
 * Each run takes a full backup through the same path as `backup create --full` (compressed
 * custom-format `pg_dump` archive, streamed to disk, encrypted when a key is configured, with a
 * manifest carrying the checksum, row counts and migration history) and names it after the day:
 *
 *   - `backup-YYYY-MM-DD.dump[.enc]`       the archive (`.enc` when encrypted).
 *   - `backup-YYYY-MM-DD.manifest.json`    its manifest.
 *
 * Running it again on the same day replaces that day's backup — but only once the new dump has
 * been written completely: the archive is streamed to `<name>.partial` and renamed over the old file on
 * success, so a failed re-run leaves the earlier backup of the day exactly as it was.
 *
 * Earlier versions wrote plain SQL (`backup-YYYY-MM-DD.sql`) plus day-over-day unified diffs
 * (`.sql.patch`). That scheme was dropped in RDB-4 (#7773): it held every dump in memory several
 * times, was unencrypted and unchecksummed, and one damaged patch made every later day
 * unrestorable. Files it left behind are not touched; the README explains how to restore them.
 */

import fs from "node:fs/promises";
import path from "node:path";

import type pg from "pg";

import type { ConnectionOptions } from "../db.js";
import { createBackupArtifacts, manifestFileName } from "./engine.js";
import type { PgDumpOpener } from "./full.js";
import type { BackupManifest } from "./manifest.js";

/** Format a Date as a local-calendar `YYYY-MM-DD` (the day the backup is taken). */
export function formatDate(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

/** The backup id (and file name stem) of the dated dump taken on `d`'s local calendar day. */
export function dumpBackupId(d: Date): string {
  return `backup-${formatDate(d)}`;
}

export type CreateDumpOptions = {
  /** Backup directory. */
  dir: string;
  /** Off-site mirror directory, when configured. */
  offsiteDir?: string;
  /** Encryption key, or null to write the archive unencrypted. */
  key: Buffer | null;
  /** The moment of the run; its local calendar day names the backup. */
  now: Date;
};

export type BackupDumpResult = {
  /** Date of this backup (`YYYY-MM-DD`). */
  date: string;
  /** The manifest of the backup written. */
  manifest: BackupManifest;
  /** Absolute path of the archive written. */
  path: string;
  /** Whether a backup for the same day existed and was replaced. */
  replaced: boolean;
};

/**
 * Take today's dated full backup in `opts.dir`.
 *
 * @param client - a connection to the database being backed up.
 * @param conn - the connection options `pg_dump` uses.
 * @param opts - see `CreateDumpOptions`.
 * @param open - the pg_dump opener (injected by tests).
 * @returns what was written, and whether it replaced an earlier backup of the same day.
 * @throws when the dump fails; an existing backup for the day is then left untouched.
 */
export async function createDumpBackup(
  client: pg.Client,
  conn: ConnectionOptions,
  opts: CreateDumpOptions,
  open?: PgDumpOpener,
): Promise<BackupDumpResult> {
  const id = dumpBackupId(opts.now);
  const replaced = await fs
    .stat(path.join(opts.dir, manifestFileName(id)))
    .then(() => true)
    .catch(() => false);
  const manifest = await createBackupArtifacts(
    client,
    conn,
    {
      scope: { kind: "full", tenantId: null, tenantLabel: null, projectId: null, projectLabel: null },
      id,
      dir: opts.dir,
      offsiteDir: opts.offsiteDir,
      key: opts.key,
      createdAt: opts.now.toISOString(),
    },
    open,
  );
  return {
    date: formatDate(opts.now),
    manifest,
    path: path.resolve(opts.dir, manifest.artifact),
    replaced,
  };
}
