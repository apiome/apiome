/**
 * Backup/restore engine: the I/O and database side of the backup feature.
 *
 * The pure, exhaustively-tested logic lives in sibling modules (`crypto`, `manifest`, `retention`,
 * `pitr`). This file orchestrates them against the filesystem, the `pg` client, and `pg_dump`:
 *
 *   - exportDataRecords  — stream a tenant's or project's data records out of one snapshot as JSON.
 *   - writeBackup        — stream → optionally encrypt → write artifact, then manifest (+ off-site),
 *                          each through a temp file (`store.ts`).
 *   - createBackupArtifacts — full (pg_dump, see `full.ts`) or data-record export, encrypted +
 *                          manifested.
 *   - readBackupDir / listBackups — read the manifest sidecars in a directory, skipping (and
 *                          reporting) any that cannot be read.
 *   - loadDataset        — read + decrypt + parse a data-record export for restore/drill.
 *   - restoreToSandbox   — replay events up to a point and materialize them into a sandbox schema.
 *   - pruneBackups       — enforce a retention policy on a backup directory, per kind and scope,
 *                          always keeping the newest full backup that still verifies.
 *   - runDrill           — restore → verify against the manifest → measure RPO/RTO → tear down
 *                          (data-record exports into a sandbox schema; full ones via `full.ts`).
 */

import fs from "node:fs/promises";
import path from "node:path";
import { Readable } from "node:stream";

import type pg from "pg";

import { resolveTenant, type ConnectionOptions } from "../db.js";
import { CliError } from "../errors.js";
import { note } from "../output.js";
import { isUuid } from "../util.js";
import { decryptArtifact, isEncryptedArtifact, normalizeKey } from "./crypto.js";
import {
  captureFullBackup,
  openPgDump,
  runFullDrill,
  sha256File,
  type FullDrillDeps,
  type PgDumpOpener,
} from "./full.js";
import {
  buildManifest,
  parseManifest,
  serializeManifest,
  verifyArtifactIntegrity,
  type BackupKind,
  type BackupManifest,
  type SchemaHistorySummary,
} from "./manifest.js";
import { selectExpired, type RetentionPolicy } from "./retention.js";
import {
  copyArtifactAtomic,
  writeArtifactAtomic,
  writeFileAtomic,
  type WrittenArtifact,
} from "./store.js";
import { foldEventsAsOf, summarizeDrill, type DataEvent, type DrillSummary } from "./pitr.js";
import { compareTableCounts, type VerificationCheck } from "./verify.js";

// The pg_dump helpers live with the rest of the full-backup code; re-exported for existing callers.
export { openPgDump, pgDumpInvocation, type PgDumpFormat } from "./full.js";

/** Default directory for backup artifacts (override with --out / APIOME_BACKUP_DIR). */
export function defaultBackupDir(): string {
  const dir = process.env.APIOME_BACKUP_DIR?.trim();
  return dir && dir !== "" ? dir : path.resolve(process.cwd(), "backups");
}

/** Optional off-site mirror directory (APIOME_BACKUP_OFFSITE_DIR or --offsite). */
export function defaultOffsiteDir(): string | undefined {
  const dir = process.env.APIOME_BACKUP_OFFSITE_DIR?.trim();
  return dir && dir !== "" ? dir : undefined;
}

/**
 * Resolve the 32-byte backup encryption key from a key file or env. Returns null when neither is
 * configured (caller decides whether to require it).
 */
export async function resolveBackupKey(keyFile?: string): Promise<Buffer | null> {
  if (keyFile) {
    let raw: Buffer;
    try {
      raw = await fs.readFile(keyFile);
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      throw new CliError(`Could not read encryption key file ${keyFile}: ${message}`, {
        exitCode: 2,
      });
    }
    return normalizeKey(raw);
  }
  const env = process.env.APIOME_BACKUP_KEY?.trim();
  if (env && env !== "") return normalizeKey(env);
  return null;
}

// ─────────────────────────────── scope ───────────────────────────────

export type ResolvedScope = {
  kind: BackupKind;
  tenantId: string | null;
  tenantLabel: string | null;
  projectId: string | null;
  projectLabel: string | null;
};

/** Resolve a tenant (and optional project) reference into ids/labels for a scoped backup. */
export async function resolveScope(
  client: pg.Client,
  ref: { tenant?: string; project?: string },
): Promise<ResolvedScope> {
  if (!ref.tenant) {
    return { kind: "full", tenantId: null, tenantLabel: null, projectId: null, projectLabel: null };
  }
  const tenant = await resolveTenant(client, ref.tenant);
  if (!ref.project) {
    return {
      kind: "tenant",
      tenantId: tenant.id,
      tenantLabel: tenant.slug,
      projectId: null,
      projectLabel: null,
    };
  }
  const value = ref.project.trim();
  const query = isUuid(value)
    ? "SELECT id, slug FROM apiome.projects WHERE id = $1 AND tenant_id = $2 AND deleted_at IS NULL"
    : "SELECT id, slug FROM apiome.projects WHERE slug = $1 AND tenant_id = $2 AND deleted_at IS NULL";
  const res = await client.query<{ id: string; slug: string }>(query, [value, tenant.id]);
  const project = res.rows[0];
  if (!project) throw new CliError(`Project not found in tenant ${tenant.slug}: ${ref.project}`);
  return {
    kind: "project",
    tenantId: tenant.id,
    tenantLabel: tenant.slug,
    projectId: project.id,
    projectLabel: project.slug,
  };
}

// ─────────────────────────── data-record export ──────────────────────────

/** The JSON body of a data-record export (a `tenant` or `project` backup). */
export type LogicalDataset = {
  scope: ResolvedScope;
  exportedAt: string;
  classSchemas: Record<string, unknown>[];
  events: DataEvent[];
  snapshots: Record<string, unknown>[];
};

type DataRecordRow = {
  record_id: string;
  action: DataEvent["action"];
  record_sequence: number;
  data: Record<string, unknown> | null;
  created_at: string | Date;
};

/** Rows fetched per round trip by an export, and so the most it holds in memory. */
export const EXPORT_BATCH_ROWS = 500;

/** What a data-record export captured, besides the body it streamed. */
export type DataRecordCapture<T> = {
  /** Whatever `sink` returned (the written artifact's size and checksum). */
  written: T;
  /** Rows exported per table. */
  tableCounts: Record<string, number>;
  /** Time of the newest event exported, or null when there is none. */
  rpoMarker: string | null;
};

/**
 * Read a query through a server-side cursor, a batch at a time.
 *
 * @param client - a connection with a transaction in progress.
 * @param sql - the query.
 * @param params - its parameters.
 */
async function* cursorBatches<Row extends pg.QueryResultRow>(
  client: pg.Client,
  sql: string,
  params: unknown[],
): AsyncGenerator<Row[]> {
  await client.query(`DECLARE apiome_export NO SCROLL CURSOR FOR ${sql}`, params);
  for (;;) {
    const batch = await client.query<Row>(`FETCH FORWARD ${EXPORT_BATCH_ROWS} FROM apiome_export`);
    if (batch.rows.length > 0) yield batch.rows;
    if (batch.rows.length < EXPORT_BATCH_ROWS) break;
  }
  await client.query("CLOSE apiome_export");
}

/**
 * Export the data records of a tenant or project: its class schemas, its event log and its record
 * snapshots. Nothing else of the workspace is included; a full backup is.
 *
 * The three tables are read in one read-only REPEATABLE READ transaction, so the export is one
 * consistent snapshot, and through a cursor, so its size is not limited by memory. The body (a
 * `LogicalDataset` as JSON) goes to `sink` as a stream while the snapshot is open.
 *
 * @param client - a connection with no transaction in progress.
 * @param scope - a tenant, or one of its projects.
 * @param sink - consumes the body to its end (writes it to disk). Its result is returned.
 * @throws CliError for a `full` scope.
 */
export async function exportDataRecords<T>(
  client: pg.Client,
  scope: ResolvedScope,
  sink: (body: Readable) => Promise<T>,
): Promise<DataRecordCapture<T>> {
  if (scope.kind === "full") {
    throw new CliError("A data-record export needs a tenant or project scope.");
  }
  const params = scope.projectId ? [scope.tenantId, scope.projectId] : [scope.tenantId];
  const projectFilter = scope.projectId
    ? "AND cs.version_id IN (SELECT id FROM apiome.versions WHERE project_id = $2)"
    : "";
  const joinSchema = (alias: string): string =>
    scope.projectId ? `JOIN apiome.class_schema cs ON cs.id = ${alias}.class_schema_id` : "";
  const tableCounts: Record<string, number> = { class_schema: 0, data_record: 0, data_snapshot: 0 };
  let rpoMarker: string | null = null;

  /** One table's rows as the text of a JSON array, one row per line. */
  async function* jsonArray<Row extends pg.QueryResultRow>(
    table: string,
    sql: string,
    toJson: (row: Row) => unknown = (row) => row,
  ): AsyncGenerator<Buffer> {
    let separator = "[\n";
    for await (const rows of cursorBatches<Row>(client, sql, params)) {
      yield Buffer.from(separator + rows.map((row) => JSON.stringify(toJson(row))).join(",\n"));
      tableCounts[table] = (tableCounts[table] ?? 0) + rows.length;
      separator = ",\n";
    }
    yield Buffer.from(tableCounts[table] === 0 ? "[]" : "\n]");
  }

  /** A `data_record` row as the event the replay reads; notes the newest one. */
  const toEvent = (row: DataRecordRow): DataEvent => {
    const createdAt = new Date(row.created_at).toISOString();
    if (rpoMarker === null || createdAt > rpoMarker) rpoMarker = createdAt;
    return {
      recordId: row.record_id,
      recordSequence: row.record_sequence,
      action: row.action,
      data: row.data,
      createdAt,
    };
  };

  async function* body(): AsyncGenerator<Buffer> {
    const exportedAt = new Date().toISOString();
    yield Buffer.from(
      `{"scope":${JSON.stringify(scope)},"exportedAt":${JSON.stringify(exportedAt)},"classSchemas":`,
    );
    yield* jsonArray(
      "class_schema",
      `SELECT cs.* FROM apiome.class_schema cs
         WHERE cs.version_id IN (SELECT id FROM apiome.versions WHERE project_id IN (
           SELECT id FROM apiome.projects WHERE tenant_id = $1
         )) ${projectFilter}`,
    );
    yield Buffer.from(',"events":');
    yield* jsonArray<DataRecordRow>(
      "data_record",
      `SELECT dr.record_id, dr.action, dr.record_sequence, dr.data, dr.created_at
         FROM apiome.data_record dr ${joinSchema("dr")}
         WHERE dr.tenant_id = $1 ${projectFilter}
         ORDER BY dr.record_id, dr.record_sequence`,
      toEvent,
    );
    yield Buffer.from(',"snapshots":');
    yield* jsonArray(
      "data_snapshot",
      `SELECT ds.* FROM apiome.data_snapshot ds ${joinSchema("ds")}
         WHERE ds.tenant_id = $1 ${projectFilter}`,
    );
    yield Buffer.from("}\n");
  }

  await client.query("BEGIN ISOLATION LEVEL REPEATABLE READ, READ ONLY");
  try {
    const written = await sink(Readable.from(body(), { objectMode: false }));
    await client.query("COMMIT");
    return { written, tableCounts, rpoMarker };
  } catch (err) {
    await client.query("ROLLBACK").catch(() => undefined);
    throw err;
  }
}

// ──────────────────────────── write / list ────────────────────────────

/** Everything about a backup except its body: where it goes and what its manifest records. */
export type BackupDescription = {
  dir: string;
  offsiteDir?: string;
  id: string;
  kind: BackupKind;
  tenant?: string | null;
  project?: string | null;
  createdAt: string;
  rpoMarker?: string | null;
  /** Encryption key, or null to write unencrypted. */
  key: Buffer | null;
  /** Row counts to record in the manifest. */
  tableCounts?: Record<string, number>;
  /** Migration history to record in the manifest (full backups). */
  schemaHistory?: SchemaHistorySummary | null;
  /** Artifact filename extension stem (".json" logical, ".dump" for pg_dump). */
  extension: string;
};

export type WriteBackupOptions = BackupDescription & {
  /** Plaintext backup body (a serialized dataset, or a pg_dump archive), in memory or as a stream. */
  body: Buffer | Readable;
};

/** The artifact file name of a backup: `<id><extension>`, plus `.enc` when encrypted. */
export function artifactFileName(id: string, extension: string, encrypted: boolean): string {
  return `${id}${extension}${encrypted ? ".enc" : ""}`;
}

/** The manifest file name of a backup. */
export function manifestFileName(id: string): string {
  return `${id}${MANIFEST_SUFFIX}`;
}

const MANIFEST_SUFFIX = ".manifest.json";

/** Whole seconds from an ISO start time to now; undefined when the start time cannot be read. */
function durationSince(startedAt: string): number | undefined {
  const started = Date.parse(startedAt);
  return Number.isNaN(started) ? undefined : Math.max(0, Math.round((Date.now() - started) / 1000));
}

/** The file name of a backup's drill record: the last time a restore of it was practised (#8176). */
export function drillRecordFileName(id: string): string {
  return `${id}.drill.json`;
}

/**
 * Write the record of a practised restore next to the backup's manifest, so the monitor can show
 * when a restore was last practised and how it ended. Written for every drill, pass or fail.
 *
 * @param dir - the backup directory.
 * @param drill - the drill's result.
 * @param practisedAt - when the drill finished.
 */
export async function writeDrillRecord(dir: string, drill: DrillResult, practisedAt: Date): Promise<void> {
  const record = {
    backupId: drill.backupId,
    kind: drill.kind,
    practisedAt: practisedAt.toISOString(),
    result: drill.summary.result,
  };
  await writeFileAtomic(path.join(dir, drillRecordFileName(drill.backupId)), `${JSON.stringify(record, null, 2)}\n`);
}

/**
 * Finish a backup whose artifact is already in `dir`: write its manifest, then mirror both
 * off-site. Every file goes through a temp file and a rename, and the manifest is written only
 * after its artifact, so a manifest never describes an artifact that is not fully there.
 *
 * When a backup with the same id already existed under another artifact name (a same-day
 * `backup dump` re-run that switched encryption on or off), the old artifact is removed last.
 *
 * @param desc - the backup's description.
 * @param written - the size and SHA-256 of the artifact as written.
 */
export async function finishBackup(
  desc: BackupDescription,
  written: WrittenArtifact,
): Promise<BackupManifest> {
  const encrypted = desc.key !== null;
  const artifactName = artifactFileName(desc.id, desc.extension, encrypted);
  const staleName = artifactFileName(desc.id, desc.extension, !encrypted);
  const manifest = buildManifest({
    id: desc.id,
    kind: desc.kind,
    tenant: desc.tenant ?? null,
    project: desc.project ?? null,
    createdAt: desc.createdAt,
    rpoMarker: desc.rpoMarker ?? null,
    artifact: artifactName,
    sizeBytes: written.sizeBytes,
    sha256: written.sha256,
    encrypted,
    tableCounts: desc.tableCounts,
    schemaHistory: desc.schemaHistory ?? null,
    // `createdAt` is when the backup started, so the time since is how long it took (#8176).
    durationSeconds: durationSince(desc.createdAt),
  });
  const manifestName = manifestFileName(desc.id);

  await writeFileAtomic(path.join(desc.dir, manifestName), serializeManifest(manifest));
  await fs.rm(path.join(desc.dir, staleName), { force: true });

  if (desc.offsiteDir) {
    await fs.mkdir(desc.offsiteDir, { recursive: true });
    await copyArtifactAtomic(desc.dir, desc.offsiteDir, artifactName, written);
    await writeFileAtomic(path.join(desc.offsiteDir, manifestName), serializeManifest(manifest));
    await fs.rm(path.join(desc.offsiteDir, staleName), { force: true });
  }
  return manifest;
}

/**
 * Write an artifact + manifest to `dir`, mirroring to `offsiteDir` when given. The body is
 * streamed (and encrypted as a stream), so it is never held in memory twice; a failure leaves no
 * artifact, no manifest, and any earlier backup with the same id untouched.
 */
export async function writeBackup(opts: WriteBackupOptions): Promise<BackupManifest> {
  await fs.mkdir(opts.dir, { recursive: true });
  const body = Buffer.isBuffer(opts.body) ? Readable.from([opts.body]) : opts.body;
  const name = artifactFileName(opts.id, opts.extension, opts.key !== null);
  const written = await writeArtifactAtomic(opts.dir, name, body, opts.key);
  return finishBackup(opts, written);
}

/** A manifest file that could not be read, and why. */
export type UnreadableManifest = { file: string; error: string };

/** The readable backups of a directory (newest first) and the manifests that were skipped. */
export type BackupDirListing = { backups: BackupManifest[]; unreadable: UnreadableManifest[] };

/**
 * Read every `*.manifest.json` in `dir`, newest first. A manifest that cannot be read or parsed
 * (truncated by a crash, hand-edited) is skipped and reported in `unreadable` instead of failing
 * the whole listing — one bad sidecar must not stop `list`, `restore`, `drill` and `prune` for
 * every other backup. Missing dir → empty listing.
 */
export async function readBackupDir(dir: string): Promise<BackupDirListing> {
  let entries: string[];
  try {
    entries = await fs.readdir(dir);
  } catch (err) {
    if ((err as { code?: string }).code === "ENOENT") return { backups: [], unreadable: [] };
    throw err;
  }
  const backups: BackupManifest[] = [];
  const unreadable: UnreadableManifest[] = [];
  for (const name of entries.filter((n) => n.endsWith(MANIFEST_SUFFIX) && !n.startsWith(".")).sort()) {
    try {
      backups.push(parseManifest(await fs.readFile(path.join(dir, name), "utf8")));
    } catch (err) {
      unreadable.push({ file: name, error: err instanceof Error ? err.message : String(err) });
    }
  }
  backups.sort((a, b) => b.createdAt.localeCompare(a.createdAt));
  return { backups, unreadable };
}

/**
 * The readable backups in `dir`, newest first. Unreadable manifests are skipped with a warning
 * (`warn`, stderr by default); use `readBackupDir` to get them as data.
 */
export async function listBackups(
  dir: string,
  warn: (message: string) => void = note,
): Promise<BackupManifest[]> {
  const { backups, unreadable } = await readBackupDir(dir);
  for (const bad of unreadable) {
    warn(`WARNING: skipping unreadable backup manifest ${path.join(dir, bad.file)}: ${bad.error}`);
  }
  return backups;
}

/** Load and decrypt a data-record export, verifying integrity against its manifest. */
export async function loadDataset(
  dir: string,
  manifest: BackupManifest,
  key: Buffer | null,
): Promise<LogicalDataset> {
  if (manifest.kind === "full") {
    throw new CliError(`Backup ${manifest.id} is a full pg_dump archive, not a data-record export.`, {
      hint:
        "Decrypt it with `apiome-db backup decrypt <id> --to <file>` and restore with pg_restore, " +
        "or prove it restores with `apiome-db backup drill --backup-id <id>`.",
    });
  }
  const artifactBytes = await fs.readFile(path.join(dir, manifest.artifact));
  if (!verifyArtifactIntegrity(manifest, artifactBytes)) {
    throw new CliError(`Backup artifact ${manifest.artifact} failed its SHA-256 integrity check.`, {
      hint: "The artifact is corrupt or was modified after the manifest was written.",
    });
  }
  let plaintext: Buffer = artifactBytes;
  if (manifest.encrypted || isEncryptedArtifact(artifactBytes)) {
    if (key === null) {
      throw new CliError("This backup is encrypted; an encryption key is required to read it.", {
        hint: "Pass --encrypt-key-file <path> or set APIOME_BACKUP_KEY.",
        exitCode: 2,
      });
    }
    plaintext = decryptArtifact(artifactBytes, key);
  }
  let text: string;
  try {
    text = plaintext.toString("utf8");
  } catch {
    throw new CliError(
      `Data-record export ${manifest.id} is too large to replay (${plaintext.length} bytes; a replay reads it whole).`,
      { hint: "Export one project at a time (--project), or restore a full backup." },
    );
  }
  try {
    return JSON.parse(text) as LogicalDataset;
  } catch {
    throw new CliError("Backup dataset is not valid JSON after decryption.");
  }
}

// ──────────────────────────── restore / sandbox ───────────────────────

/** Quote a Postgres identifier for safe interpolation. */
function quoteIdent(name: string): string {
  return `"${name.replace(/"/g, '""')}"`;
}

/** Validate an operator-supplied sandbox schema name (defends against injection / clobbering apiome). */
export function assertSafeSandboxName(name: string): void {
  if (!/^[a-z_][a-z0-9_]{0,48}$/.test(name)) {
    throw new CliError(
      `Invalid sandbox schema name "${name}" (use lowercase letters, digits, underscores).`,
    );
  }
  if (name === "apiome" || name === "public") {
    throw new CliError(`Refusing to use "${name}" as a sandbox schema (it is a live schema).`);
  }
}

/** Records inserted per statement by `restoreToSandbox`. */
export const RESTORE_BATCH_ROWS = 1000;

export type RestoreResult = {
  sandboxSchema: string;
  recordsRestored: number;
  deletedCount: number;
  eventsApplied: number;
  asOf: string | null;
};

/**
 * Replay a data-record export into an isolated sandbox schema, up to `asOf` (null = latest). Creates
 * `<schema>.replayed_records` with the live records the events add up to, so they can be inspected
 * before being promoted over live data. The export's class schemas and snapshots are not restored.
 * Never writes to `apiome`.
 */
export async function restoreToSandbox(
  client: pg.Client,
  sandboxSchema: string,
  dataset: LogicalDataset,
  asOf: Date | null,
): Promise<RestoreResult> {
  assertSafeSandboxName(sandboxSchema);
  const folded = foldEventsAsOf(dataset.events, asOf);
  const schema = quoteIdent(sandboxSchema);

  await client.query("BEGIN");
  try {
    await client.query(`DROP SCHEMA IF EXISTS ${schema} CASCADE`);
    await client.query(`CREATE SCHEMA ${schema}`);
    await client.query(
      `CREATE TABLE ${schema}.replayed_records (
         record_id UUID PRIMARY KEY,
         data JSONB NOT NULL,
         last_sequence INTEGER NOT NULL,
         last_event_at TIMESTAMPTZ NOT NULL
       )`,
    );
    // One statement per batch (arrays unnested server-side), not one round trip per record.
    for (let start = 0; start < folded.records.length; start += RESTORE_BATCH_ROWS) {
      const batch = folded.records.slice(start, start + RESTORE_BATCH_ROWS);
      await client.query(
        `INSERT INTO ${schema}.replayed_records (record_id, data, last_sequence, last_event_at)
         SELECT r.record_id, r.data::jsonb, r.last_sequence, r.last_event_at
           FROM unnest($1::uuid[], $2::text[], $3::int[], $4::timestamptz[])
                AS r(record_id, data, last_sequence, last_event_at)`,
        [
          batch.map((rec) => rec.recordId),
          batch.map((rec) => JSON.stringify(rec.data)),
          batch.map((rec) => rec.lastSequence),
          batch.map((rec) => rec.lastEventAt),
        ],
      );
    }
    await client.query("COMMIT");
  } catch (err) {
    await client.query("ROLLBACK");
    throw err;
  }
  return {
    sandboxSchema,
    recordsRestored: folded.records.length,
    deletedCount: folded.deletedCount,
    eventsApplied: folded.eventsApplied,
    asOf: asOf === null ? null : asOf.toISOString(),
  };
}

/** Drop a sandbox schema created by `restoreToSandbox` (used by drills / cleanup). */
export async function dropSandbox(client: pg.Client, sandboxSchema: string): Promise<void> {
  assertSafeSandboxName(sandboxSchema);
  await client.query(`DROP SCHEMA IF EXISTS ${quoteIdent(sandboxSchema)} CASCADE`);
}

// ──────────────────────────────── prune ───────────────────────────────

export type PruneResult = {
  /** Ids of the backups deleted, newest first. */
  pruned: string[];
  /** Backups left in the directory. */
  kept: number;
  /** A full backup that had aged out but was kept because it is the newest one that verifies. */
  protectedFull: string | null;
};

/** True when a backup's artifact is on disk with the size and SHA-256 its manifest records. */
export async function artifactVerifies(dir: string, manifest: BackupManifest): Promise<boolean> {
  const file = path.join(dir, manifest.artifact);
  try {
    const stat = await fs.stat(file);
    if (manifest.sizeBytes > 0 && stat.size !== manifest.sizeBytes) return false;
    return (await sha256File(file)) === manifest.sha256;
  } catch {
    return false;
  }
}

/**
 * Delete artifacts + manifests in `dir` that have expired under `policy`.
 *
 * The policy applies to each kind and scope separately (`selectExpired`). On top of it, the newest
 * full backup whose artifact still verifies is never deleted: if the full job has been failing or
 * its recent output is damaged, the last good full must outlive every policy. That check reads
 * artifacts, so it only runs when a full backup is about to be deleted.
 *
 * Unreadable manifests are skipped with a warning and their files are left alone.
 *
 * @param dir - the backup directory (primary or off-site).
 * @param policy - retention guards; with none set nothing is deleted.
 * @param now - the instant ages are measured from.
 * @param warn - receives warnings about unreadable manifests (stderr by default).
 */
export async function pruneBackups(
  dir: string,
  policy: RetentionPolicy,
  now: Date,
  warn: (message: string) => void = note,
): Promise<PruneResult> {
  const backups = await listBackups(dir, warn);
  let expired = selectExpired(backups, policy, now);
  let protectedFull: string | null = null;
  if (expired.some((b) => b.kind === "full")) {
    // `backups` is newest first: the first full that verifies is the one to keep.
    for (const full of backups.filter((b) => b.kind === "full")) {
      if (await artifactVerifies(dir, full)) {
        if (expired.some((b) => b.id === full.id)) {
          protectedFull = full.id;
          expired = selectExpired(backups, policy, now, new Set([full.id]));
        }
        break;
      }
    }
  }
  for (const manifest of expired) {
    // Manifest first: an artifact without a manifest is invisible, the reverse is a broken backup.
    await fs.rm(path.join(dir, manifestFileName(manifest.id)), { force: true });
    await fs.rm(path.join(dir, manifest.artifact), { force: true });
  }
  return { pruned: expired.map((b) => b.id), kept: backups.length - expired.length, protectedFull };
}

// ──────────────────────────────── drill ───────────────────────────────

export type DrillResult = {
  backupId: string;
  kind: BackupKind;
  /** The sandbox replay (data-record exports); null for a full drill. */
  restore: RestoreResult | null;
  /** The scratch database the archive was restored into (full backups); null otherwise. */
  scratchDatabase: string | null;
  /** Each comparison of the restored data against the manifest; the drill verifies when all pass. */
  checks: VerificationCheck[];
  summary: DrillSummary;
};

export type DrillOptions = {
  dir: string;
  manifest: BackupManifest;
  key: Buffer | null;
  /** Data-record exports: the sandbox schema to restore into (dropped afterwards). */
  sandboxSchema: string;
  /** Full backups: the scratch database to create, restore into, and drop. */
  scratchDatabase: string;
  /** Full backups: the operator's connection (the scratch database is on the same server). */
  conn: ConnectionOptions;
  asOf: Date | null;
  /** Time source; read once before loading the backup and once after verification. */
  clock?: () => Date;
  rtoTargetSeconds?: number;
  rpoTargetSeconds?: number;
  /** I/O seams for full drills (tests). */
  fullDeps?: FullDrillDeps;
};

/**
 * Run a disaster-recovery drill against an existing backup and grade it pass / warn / fail.
 *
 * - **Data-record export** (tenant/project): load the dataset, restore it into a throwaway sandbox schema,
 *   check the dataset's class schemas, events and snapshots against `manifest.tableCounts`, and
 *   check the sandbox holds every record the fold produced.
 * - **Full**: create a scratch database, `pg_restore` the archive, compare migration history and
 *   every table's row count with the manifest (`runFullDrill`).
 *
 * RTO is measured from before the backup is read to after verification. The sandbox / scratch
 * database is dropped afterwards; the backup artifact and live data are never modified.
 *
 * @param client - a connection to the live database.
 * @param opts - see `DrillOptions`.
 */
export async function runDrill(client: pg.Client, opts: DrillOptions): Promise<DrillResult> {
  const clock = opts.clock ?? (() => new Date());
  if (opts.manifest.kind === "full") {
    const outcome = await runFullDrill(
      client,
      {
        dir: opts.dir,
        manifest: opts.manifest,
        key: opts.key,
        conn: opts.conn,
        scratchDatabase: opts.scratchDatabase,
        clock,
        rtoTargetSeconds: opts.rtoTargetSeconds,
        rpoTargetSeconds: opts.rpoTargetSeconds,
      },
      opts.fullDeps,
    );
    return {
      backupId: opts.manifest.id,
      kind: "full",
      restore: null,
      scratchDatabase: opts.scratchDatabase,
      checks: outcome.checks,
      summary: outcome.summary,
    };
  }

  const startedAt = clock();
  const dataset = await loadDataset(opts.dir, opts.manifest, opts.key);
  try {
    const restore = await restoreToSandbox(client, opts.sandboxSchema, dataset, opts.asOf);
    const countRes = await client.query<{ count: string }>(
      `SELECT count(*)::text AS count FROM ${quoteIdent(opts.sandboxSchema)}.replayed_records`,
    );
    const materialized = Number(countRes.rows[0]?.count ?? "0");
    const checks: VerificationCheck[] = [
      // The dataset that was read back must hold what the backup recorded when it was written.
      ...compareTableCounts(opts.manifest.tableCounts, {
        class_schema: dataset.classSchemas.length,
        data_record: dataset.events.length,
        data_snapshot: dataset.snapshots.length,
      }),
      {
        name: "sandbox records",
        expected: restore.recordsRestored,
        actual: materialized,
        ok: materialized === restore.recordsRestored,
      },
    ];
    const summary = summarizeDrill({
      startedAt,
      finishedAt: clock(),
      rpoMarker: opts.manifest.rpoMarker,
      recordsRestored: restore.recordsRestored,
      verified: checks.every((c) => c.ok),
      rtoTargetSeconds: opts.rtoTargetSeconds,
      rpoTargetSeconds: opts.rpoTargetSeconds,
    });
    return {
      backupId: opts.manifest.id,
      kind: opts.manifest.kind,
      restore,
      scratchDatabase: null,
      checks,
      summary,
    };
  } finally {
    await dropSandbox(client, opts.sandboxSchema);
  }
}

/** Serialize a data-record dataset to a UTF-8 buffer for writing. */
export function serializeDataset(dataset: LogicalDataset): Buffer {
  return Buffer.from(`${JSON.stringify(dataset, null, 2)}\n`, "utf8");
}

// ──────────────────────────── create (top level) ──────────────────────

export type CreateBackupArtifactsOptions = {
  scope: ResolvedScope;
  id: string;
  dir: string;
  offsiteDir?: string;
  key: Buffer | null;
  createdAt: string;
};

/**
 * Top-level create: branch on scope. `full` runs pg_dump and streams the archive to disk with the
 * row counts and migration history of the same snapshot (`captureFullBackup`); `tenant`/
 * `project` stream a data-record export (`exportDataRecords`). Both are encrypted (when a key is
 * given), written with a manifest, and mirrored off-site.
 *
 * @param open - the pg_dump opener (injected by tests).
 */
export async function createBackupArtifacts(
  client: pg.Client,
  conn: ConnectionOptions,
  opts: CreateBackupArtifactsOptions,
  open: PgDumpOpener = openPgDump,
): Promise<BackupManifest> {
  if (opts.scope.kind === "full") {
    const desc: BackupDescription = {
      dir: opts.dir,
      offsiteDir: opts.offsiteDir,
      id: opts.id,
      kind: "full",
      tenant: null,
      project: null,
      createdAt: opts.createdAt,
      rpoMarker: opts.createdAt,
      key: opts.key,
      extension: ".dump",
    };
    await fs.mkdir(opts.dir, { recursive: true });
    const name = artifactFileName(opts.id, desc.extension, opts.key !== null);
    // The archive goes from pg_dump through the cipher to `<name>.partial`; it becomes `<name>`
    // only after pg_dump exited 0, and the manifest is written only after the snapshot closed.
    const capture = await captureFullBackup(
      client,
      conn,
      (dump) => writeArtifactAtomic(opts.dir, name, dump.stream, opts.key, dump.done),
      open,
    );
    return finishBackup(
      { ...desc, tableCounts: capture.tableCounts, schemaHistory: capture.schemaHistory },
      capture.written,
    );
  }

  const desc: BackupDescription = {
    dir: opts.dir,
    offsiteDir: opts.offsiteDir,
    id: opts.id,
    kind: opts.scope.kind,
    tenant: opts.scope.tenantLabel,
    project: opts.scope.projectLabel,
    createdAt: opts.createdAt,
    key: opts.key,
    extension: ".json",
  };
  await fs.mkdir(opts.dir, { recursive: true });
  const name = artifactFileName(opts.id, desc.extension, opts.key !== null);
  const { written, tableCounts, rpoMarker } = await exportDataRecords(client, opts.scope, (body) =>
    writeArtifactAtomic(opts.dir, name, body, opts.key),
  );
  return finishBackup({ ...desc, tableCounts, rpoMarker }, written);
}
