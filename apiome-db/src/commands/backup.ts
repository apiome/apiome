/**
 * `backup` command handlers — thin glue between the Commander layer (cli.ts) and the engine.
 *
 * Each handler resolves options, calls the engine, and emits mode-aware output (human tables to
 * stdout / notes to stderr, or JSON with `--json`), mirroring the migrate/seed handlers.
 */

import type pg from "pg";

import type { ConnectionOptions } from "../db.js";
import type { BackupManifest } from "../backup/manifest.js";
import { CliError } from "../errors.js";
import { note, printRecord, printRows, type OutputMode } from "../output.js";
import { checkEncryptionKeys, describeKeyStatus } from "../backup/encryption-keys.js";
import { decryptBackupToFile, defaultScratchDatabase } from "../backup/full.js";
import {
  createBackupArtifacts,
  defaultBackupDir,
  defaultOffsiteDir,
  listBackups,
  loadDataset,
  pruneBackups,
  readBackupDir,
  resolveBackupKey,
  resolveScope,
  restoreToSandbox,
  writeDrillRecord,
  runDrill,
} from "../backup/engine.js";
import {
  DEFAULT_RETENTION,
  describeRetention,
  hasGuards,
  type RetentionPolicy,
} from "../backup/retention.js";
import { createDumpBackup } from "../backup/dump.js";

/** Build a filesystem-safe, sortable backup id from scope + timestamp. */
function makeBackupId(
  kind: string,
  label: string | null,
  now: Date,
): string {
  const stamp = now.toISOString().replace(/[-:]/g, "").replace(/\.\d+Z$/, "Z");
  const scopePart = label ? `-${label.replace(/[^a-zA-Z0-9_-]/g, "_")}` : "";
  return `${kind}${scopePart}-${stamp}`;
}

function parseAsOf(value: string | undefined): Date | null {
  if (value === undefined || value.trim() === "") return null;
  const ms = Date.parse(value.trim());
  if (Number.isNaN(ms)) {
    throw new CliError(`--as-of is not a valid timestamp: "${value}".`, {
      hint: 'Use an ISO 8601 instant, e.g. "2026-06-23T09:47:30Z".',
    });
  }
  return new Date(ms);
}

export type CreateBackupOptions = {
  tenant?: string;
  project?: string;
  full?: boolean;
  outDir?: string;
  offsiteDir?: string;
  keyFile?: string;
  requireEncryption?: boolean;
};

export async function runBackupCreate(
  client: pg.Client,
  conn: ConnectionOptions,
  opts: CreateBackupOptions,
  mode: OutputMode,
): Promise<void> {
  if (opts.project && !opts.tenant) {
    throw new CliError("--project requires --tenant (projects are tenant-scoped).");
  }
  const dir = opts.outDir ?? defaultBackupDir();
  const offsiteDir = opts.offsiteDir ?? defaultOffsiteDir();
  const key = await requireKeyIfAsked(opts.keyFile, opts.requireEncryption);

  const scope = opts.full
    ? await resolveScope(client, {})
    : await resolveScope(client, { tenant: opts.tenant, project: opts.project });
  const now = new Date();
  const label = scope.projectLabel ?? scope.tenantLabel;
  const id = makeBackupId(scope.kind, label, now);

  const manifest = await createBackupArtifacts(client, conn, {
    scope,
    id,
    dir,
    offsiteDir,
    key,
    createdAt: now.toISOString(),
  });

  if (!key) {
    note(UNENCRYPTED_WARNING);
  }
  if (mode.json) {
    printRecord(mode, { ...manifest, dir, offsiteDir: offsiteDir ?? null });
    return;
  }
  note(`${manifest.kind === "full" ? "Backup" : "Data-record export"} created: ${manifest.id}`);
  note(`  scope:      ${manifest.kind}${label ? ` (${label})` : ""}`);
  note(`  artifact:   ${manifest.artifact} (${manifest.sizeBytes} bytes${manifest.encrypted ? ", encrypted" : ""})`);
  note(`  recovery:   ${manifest.rpoMarker ?? "n/a"}`);
  note(`  written to: ${dir}${offsiteDir ? ` and off-site ${offsiteDir}` : ""}`);
  if (manifest.kind !== "full") note(DATA_RECORDS_ONLY);
}

export async function runBackupList(
  outDir: string | undefined,
  mode: OutputMode,
): Promise<void> {
  const dir = outDir ?? defaultBackupDir();
  const { backups, unreadable } = await readBackupDir(dir);
  if (mode.json) {
    printRecord(mode, { dir, backups, unreadable });
    return;
  }
  for (const bad of unreadable) {
    note(`WARNING: skipping unreadable backup manifest ${bad.file}: ${bad.error}`);
  }
  note(`Backups in ${dir}: ${backups.length}`);
  printRows(
    mode,
    backups.map((b) => ({
      id: b.id,
      kind: b.kind,
      scope: b.project ?? b.tenant ?? "—",
      createdAt: b.createdAt,
      sizeBytes: b.sizeBytes,
      enc: b.encrypted ? "yes" : "no",
      recovery: b.rpoMarker ?? "—",
    })),
    [
      { key: "id", label: "id" },
      { key: "kind", label: "kind" },
      { key: "scope", label: "scope" },
      { key: "createdAt", label: "created" },
      { key: "sizeBytes", label: "bytes" },
      { key: "enc", label: "enc" },
      { key: "recovery", label: "recovery-point" },
    ],
  );
}

export type RestoreOptions = {
  backupId: string;
  sandbox: string;
  asOf?: string;
  outDir?: string;
  keyFile?: string;
};

export async function runBackupRestore(
  client: pg.Client,
  opts: RestoreOptions,
  mode: OutputMode,
): Promise<void> {
  const dir = opts.outDir ?? defaultBackupDir();
  const backups = await listBackups(dir);
  const manifest = backups.find((b) => b.id === opts.backupId);
  if (!manifest) {
    throw new CliError(`No backup with id "${opts.backupId}" in ${dir}.`, {
      hint: "Run `apiome-db backup list` to see available backups.",
    });
  }
  const key = await resolveBackupKey(opts.keyFile);
  const dataset = await loadDataset(dir, manifest, key);
  const asOf = parseAsOf(opts.asOf);
  const result = await restoreToSandbox(client, opts.sandbox, dataset, asOf);

  if (mode.json) {
    printRecord(mode, result);
    return;
  }
  note(`Replayed data-record export ${manifest.id} into sandbox schema "${result.sandboxSchema}".`);
  note(`  records restored: ${result.recordsRestored}`);
  note(`  deleted at point: ${result.deletedCount}`);
  note(`  events applied:   ${result.eventsApplied}`);
  note(`  recovery point:   ${result.asOf ?? "latest"}`);
  note(`Inspect with:  SELECT * FROM "${result.sandboxSchema}".replayed_records;`);
}

export type PruneOptions = {
  outDir?: string;
  keepDays?: number;
  keepLast?: number;
  /** Off-site directory (default: APIOME_BACKUP_OFFSITE_DIR). */
  offsiteDir?: string;
  /** Off-site age guard. Off-site is pruned only when this or `offsiteKeepLast` is given. */
  offsiteKeepDays?: number;
  /** Off-site count guard. */
  offsiteKeepLast?: number;
};

/**
 * `backup prune` — apply the retention policy to the backup directory and, when an off-site
 * policy is given, to the off-site directory with that policy. Without an off-site policy the
 * off-site copies are left alone (they may be the only copies that reach further back).
 */
export async function runBackupPrune(opts: PruneOptions, mode: OutputMode): Promise<void> {
  const dir = opts.outDir ?? defaultBackupDir();
  const policy: RetentionPolicy = {
    keepDays: opts.keepDays ?? DEFAULT_RETENTION.keepDays,
    keepLast: opts.keepLast ?? DEFAULT_RETENTION.keepLast,
  };
  const now = new Date();
  const result = await pruneBackups(dir, policy, now);

  const offsiteDir = opts.offsiteDir ?? defaultOffsiteDir();
  const offsitePolicy: RetentionPolicy = {
    keepDays: opts.offsiteKeepDays,
    keepLast: opts.offsiteKeepLast,
  };
  if (hasGuards(offsitePolicy) && !offsiteDir) {
    throw new CliError("An off-site retention policy was given but no off-site directory is set.", {
      hint: "Pass --offsite <dir> or set APIOME_BACKUP_OFFSITE_DIR.",
      exitCode: 2,
    });
  }
  const offsite =
    offsiteDir && hasGuards(offsitePolicy)
      ? { dir: offsiteDir, policy: offsitePolicy, ...(await pruneBackups(offsiteDir, offsitePolicy, now)) }
      : null;

  if (mode.json) {
    printRecord(mode, { dir, policy, ...result, offsite });
    return;
  }
  describePrune(`Retention (${describeRetention(policy)}) applied to ${dir}.`, result);
  if (offsite) {
    describePrune(
      `Off-site retention (${describeRetention(offsite.policy)}) applied to ${offsite.dir}.`,
      offsite,
    );
  } else if (offsiteDir) {
    note(`Off-site ${offsiteDir} not pruned: no off-site policy set (--offsite-keep-days / --offsite-keep-last).`);
  }
}

/** Print the outcome of pruning one directory. */
function describePrune(
  heading: string,
  result: { pruned: string[]; kept: number; protectedFull: string | null },
): void {
  note(heading);
  if (result.protectedFull) {
    note(`Kept ${result.protectedFull} past the policy: it is the newest full backup that verifies.`);
  }
  if (result.pruned.length === 0) {
    note(`Nothing to prune; ${result.kept} backup(s) kept.`);
    return;
  }
  note(`Pruned ${result.pruned.length} backup(s); ${result.kept} kept:`);
  for (const id of result.pruned) note(`  ${id}`);
}

export type DrillOptions = {
  backupId?: string;
  /** Drill the newest full backup instead of the newest data-record export. */
  full?: boolean;
  outDir?: string;
  keyFile?: string;
  sandbox?: string;
  scratchDatabase?: string;
  asOf?: string;
  rtoTargetMinutes?: number;
  rpoTargetMinutes?: number;
};

/** Pick the backup a drill runs against: `--backup-id`, else the newest full backup or data-record export. */
function selectDrillBackup(backups: BackupManifest[], opts: DrillOptions, dir: string): BackupManifest {
  if (opts.backupId) {
    const found = backups.find((b) => b.id === opts.backupId);
    if (!found) throw new CliError(`No backup with id "${opts.backupId}" in ${dir}.`);
    return found;
  }
  const found = opts.full
    ? backups.find((b) => b.kind === "full")
    : (backups.find((b) => b.kind !== "full") ?? backups[0]);
  if (!found) {
    throw new CliError(`No ${opts.full ? "full " : ""}backups found in ${dir} to drill against.`, {
      hint: `Create one first: \`apiome-db backup create ${opts.full ? "--full" : "--tenant <slug>"}\`.`,
    });
  }
  return found;
}

export async function runBackupDrill(
  client: pg.Client,
  conn: ConnectionOptions,
  opts: DrillOptions,
  mode: OutputMode,
): Promise<void> {
  const dir = opts.outDir ?? defaultBackupDir();
  const manifest = selectDrillBackup(await listBackups(dir), opts, dir);
  const key = await resolveBackupKey(opts.keyFile);
  const sandbox = opts.sandbox ?? `dr_drill_${manifest.id.replace(/[^a-z0-9_]/gi, "_").toLowerCase()}`.slice(0, 48);
  const result = await runDrill(client, {
    dir,
    manifest,
    key,
    sandboxSchema: sandbox,
    scratchDatabase: opts.scratchDatabase ?? defaultScratchDatabase(manifest.id),
    conn,
    asOf: parseAsOf(opts.asOf),
    rtoTargetSeconds: opts.rtoTargetMinutes !== undefined ? opts.rtoTargetMinutes * 60 : undefined,
    rpoTargetSeconds: opts.rpoTargetMinutes !== undefined ? opts.rpoTargetMinutes * 60 : undefined,
  });

  await writeDrillRecord(dir, result, new Date());
  if (result.summary.result === "fail") process.exitCode = 1;
  if (mode.json) {
    printRecord(mode, result);
    return;
  }
  note(`DR drill for ${result.kind} backup ${result.backupId}:`);
  if (result.restore) {
    note(`  records restored: ${result.restore.recordsRestored}`);
  } else {
    note(`  restored into:    scratch database "${String(result.scratchDatabase)}" (dropped)`);
    note(`  rows restored:    ${result.summary.recordsRestored}`);
  }
  for (const check of result.checks) {
    note(`  ${check.ok ? "ok  " : "FAIL"} ${check.name}: expected ${check.expected}, got ${check.actual}`);
  }
  note(`  measured RTO:     ${result.summary.rtoLabel}`);
  note(`  recovery-point:   ${result.summary.rpoLabel ?? "n/a"}`);
  note(`  result:           ${result.summary.result.toUpperCase()}`);
  if (result.summary.result === "fail") {
    note("Drill FAILED: see the lines marked FAIL above.");
    if (result.checks.some((check) => !check.ok && check.name.startsWith("encryption key "))) note(KEYS_HINT);
  }
}

/** Printed when a key is missing or wrong. */
const KEYS_HINT =
  "Put the key back from your secrets manager. Without it, the values it encrypts cannot be read: " +
  "docs/runbooks/BACKUP_AND_DR.md, section 3.6.";

/**
 * `backup keys` — list the encryption keys the database's rows need and whether the current settings
 * hold them. Prints setting names, key versions and counts, never a key. Exits 1 when one is not held.
 */
export async function runBackupKeys(client: pg.Client, mode: OutputMode): Promise<void> {
  const keys = await checkEncryptionKeys(client);
  const ok = keys.every((key) => key.status === "ok");
  if (!ok) process.exitCode = 1;
  if (mode.json) {
    printRecord(mode, { ok, keys });
    return;
  }
  note(`Encryption keys the database's rows need: ${keys.length}`);
  printRows(
    mode,
    keys.map((key) => ({
      setting: key.setting,
      version: key.version,
      values: key.values,
      status: describeKeyStatus(key),
      columns: key.columns.join(", "),
    })),
    [
      { key: "setting", label: "setting" },
      { key: "version", label: "key-version" },
      { key: "values", label: "values" },
      { key: "status", label: "status" },
      { key: "columns", label: "used-by" },
    ],
  );
  if (!ok) note(KEYS_HINT);
}

export type DecryptOptions = {
  backupId: string;
  to: string;
  outDir?: string;
  keyFile?: string;
};

/**
 * `backup decrypt <id> --to <file>` — verify a backup's SHA-256 and write its plaintext (for a full
 * backup, the archive to hand to `pg_restore`) to a new file with mode 0600.
 */
export async function runBackupDecrypt(opts: DecryptOptions, mode: OutputMode): Promise<void> {
  const dir = opts.outDir ?? defaultBackupDir();
  const manifest = (await listBackups(dir)).find((b) => b.id === opts.backupId);
  if (!manifest) {
    throw new CliError(`No backup with id "${opts.backupId}" in ${dir}.`, {
      hint: "Run `apiome-db backup list` to see available backups.",
    });
  }
  const key = manifest.encrypted ? await resolveBackupKey(opts.keyFile) : null;
  const result = await decryptBackupToFile(dir, manifest, key, opts.to);
  if (mode.json) {
    printRecord(mode, result);
    return;
  }
  note(`Backup ${manifest.id} verified (SHA-256)${result.decrypted ? " and decrypted" : ""}.`);
  note(`  written to: ${result.path} (${result.bytes} bytes, mode 0600)`);
  if (manifest.kind === "full") {
    note(`  restore:    pg_restore --dbname=<empty database> ${result.path}`);
  }
}

export type DumpOptions = {
  outDir?: string;
  offsiteDir?: string;
  keyFile?: string;
  requireEncryption?: boolean;
};

/**
 * `backup dump` — take today's dated full backup (`backup-YYYY-MM-DD`). A same-day re-run replaces
 * the day's backup only after the new dump was written completely.
 */
export async function runBackupDump(
  client: pg.Client,
  conn: ConnectionOptions,
  opts: DumpOptions,
  mode: OutputMode,
): Promise<void> {
  const dir = opts.outDir ?? defaultBackupDir();
  const offsiteDir = opts.offsiteDir ?? defaultOffsiteDir();
  const key = await requireKeyIfAsked(opts.keyFile, opts.requireEncryption);
  const result = await createDumpBackup(client, conn, { dir, offsiteDir, key, now: new Date() });
  const { manifest } = result;

  if (!key) note(UNENCRYPTED_WARNING);
  if (mode.json) {
    printRecord(mode, { dir, offsiteDir: offsiteDir ?? null, ...result });
    return;
  }
  note(`Backup ${result.replaced ? "replaced" : "written"}: ${result.path}`);
  note(`  size:       ${manifest.sizeBytes} bytes${manifest.encrypted ? ", encrypted" : ""}`);
  note(`  sha256:     ${manifest.sha256}`);
  if (offsiteDir) note(`  off-site:   ${offsiteDir}`);
  note(`  check it:   apiome-db backup drill --backup-id ${manifest.id}`);
}

/** Printed after a data-record export, so nobody takes it for a backup of the workspace. */
const DATA_RECORDS_ONLY =
  "NOTE: a data-record export holds class_schema, data_record and data_snapshot only. Projects, versions, " +
  "members, API keys and contracts are not in it: take a full backup (--full) for those.";

const UNENCRYPTED_WARNING =
  "WARNING: backup written UNENCRYPTED (no key provided). Do not store off-site as-is.";

/**
 * Resolve the backup key, failing when encryption is required and none is configured.
 *
 * @param keyFile - `--encrypt-key-file`, if given (else `APIOME_BACKUP_KEY`).
 * @param required - `--require-encryption`.
 * @returns the key, or null when none is configured and encryption is optional.
 */
async function requireKeyIfAsked(keyFile?: string, required?: boolean): Promise<Buffer | null> {
  const key = await resolveBackupKey(keyFile);
  if (key === null && required) {
    throw new CliError("Encryption is required but no key was provided.", {
      hint: "Pass --encrypt-key-file <path> or set APIOME_BACKUP_KEY (omit --require-encryption to allow plaintext).",
      exitCode: 2,
    });
  }
  return key;
}
