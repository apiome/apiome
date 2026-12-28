/**
 * Full (whole-database) backups end to end: take them, decrypt them, and prove they restore
 * (RDB-3 / #7772).
 *
 *   - pgDumpInvocation / openPgDump — run `pg_dump`, optionally inside an exported snapshot, and
 *                                   hand back its output as a stream (never buffered: #7773).
 *   - captureFullBackup           — dump the database and, in the same snapshot, record every
 *                                   table's row count and the migration history for the manifest.
 *   - decryptBackupToFile         — verify an artifact's SHA-256, then decrypt it as a stream to a
 *                                   file (temp file + rename, mode 0600) for `pg_restore`.
 *   - runFullDrill                — create a scratch database, `pg_restore` the archive into it,
 *                                   compare migration history and row counts with the manifest,
 *                                   check that the settings hold the keys its rows are sealed
 *                                   with, measure RPO/RTO, and drop it.
 *
 * This module does not import `engine.ts` (the engine re-exports the pg_dump helpers from here),
 * so the dependency runs one way.
 */

import { spawn } from "node:child_process";
import crypto from "node:crypto";
import { createReadStream, createWriteStream } from "node:fs";
import fs from "node:fs/promises";
import path from "node:path";
import { PassThrough, Writable, type Readable, type Transform } from "node:stream";
import { pipeline } from "node:stream/promises";

import type pg from "pg";

import { buildPgConfig, withClient, type ConnectionOptions } from "../db.js";
import { CliError } from "../errors.js";
import { historySchema, historyTable } from "../migrate.js";
import { ARTIFACT_HEADER_BYTES, createArtifactDecipher, decryptionFailedError } from "./crypto.js";
import { checkEncryptionKeys, encryptionKeyChecks } from "./encryption-keys.js";
import type { BackupManifest, SchemaHistorySummary, TableCounts } from "./manifest.js";
import { summarizeDrill, type DrillSummary } from "./pitr.js";
import {
  compareSchemaHistory,
  compareTableCounts,
  summarizeSchemaHistory,
  totalRows,
  type SchemaHistoryRow,
  type VerificationCheck,
} from "./verify.js";

/** The query surface this module needs from a `pg.Client` (narrow, so tests can fake it). */
export type Queryable = Pick<pg.Client, "query">;

/** Quote a Postgres identifier for safe interpolation. */
function quoteIdent(name: string): string {
  return `"${name.replace(/"/g, '""')}"`;
}

// ─────────────────────────── connection flags ───────────────────────────

/**
 * Connection flags + environment shared by `pg_dump` and `pg_restore`. The password goes in
 * `PGPASSWORD`, never argv (a connection URL is passed as given).
 */
function connectionArgs(opts: ConnectionOptions): { args: string[]; env: NodeJS.ProcessEnv } {
  const cfg = buildPgConfig(opts);
  const args: string[] = [];
  const env: NodeJS.ProcessEnv = { ...process.env };
  if (cfg.connectionString) {
    args.push(`--dbname=${cfg.connectionString}`);
  } else {
    if (cfg.host) args.push(`--host=${String(cfg.host)}`);
    if (cfg.port) args.push(`--port=${String(cfg.port)}`);
    if (cfg.user) args.push(`--username=${String(cfg.user)}`);
    if (cfg.database) args.push(`--dbname=${String(cfg.database)}`);
    if (cfg.password) env.PGPASSWORD = String(cfg.password);
  }
  return { args, env };
}

/**
 * The same connection pointed at another database on the same server (the drill's scratch
 * database). Works for a connection URL (its path is replaced) and for discrete flags.
 *
 * @param opts - the operator's connection options.
 * @param database - the database name to connect to instead.
 */
export function connectionForDatabase(opts: ConnectionOptions, database: string): ConnectionOptions {
  const cfg = buildPgConfig(opts);
  if (cfg.connectionString) {
    const url = new URL(cfg.connectionString);
    url.pathname = `/${encodeURIComponent(database)}`;
    return { databaseUrl: url.toString() };
  }
  return {
    databaseUrl: "",
    host: cfg.host === undefined ? undefined : String(cfg.host),
    port: cfg.port === undefined ? undefined : String(cfg.port),
    user: cfg.user === undefined ? undefined : String(cfg.user),
    password: cfg.password === undefined ? undefined : String(cfg.password),
    database,
  };
}

// ──────────────────────────────── pg_dump ────────────────────────────────

/** Options controlling the `pg_dump` archive format. */
export type PgDumpFormat = "custom" | "plain";

/**
 * Build the `pg_dump` argument vector and environment from connection options.
 *
 * The custom format (`-Fc`, the `--full` backup) keeps owners and grants in the archive, so a real
 * restore can bring them back; the drill and a restore onto a cluster without those roles skip them
 * at restore time with `--no-owner --no-privileges`. The plain format (`backup dump`) omits them so
 * day-to-day diffs stay clean. Roles themselves are cluster-wide and never in a database dump.
 *
 * @param opts - connection options.
 * @param format - `custom` (default) or `plain`.
 * @param snapshot - an exported snapshot id (`pg_export_snapshot()`) to dump from, so the dump
 *   matches counts taken in the same transaction.
 */
export function pgDumpInvocation(
  opts: ConnectionOptions,
  format: PgDumpFormat = "custom",
  snapshot?: string,
): { args: string[]; env: NodeJS.ProcessEnv } {
  const conn = connectionArgs(opts);
  const args = [`--format=${format}`];
  if (format === "plain") args.push("--no-owner", "--no-privileges");
  if (snapshot) args.push(`--snapshot=${snapshot}`);
  return { args: [...args, ...conn.args], env: conn.env };
}

/** A running `pg_dump`: its output, and how it ended. */
export type PgDumpStream = {
  /** The dump, as `pg_dump` writes it to stdout. */
  stream: Readable;
  /**
   * Resolves once `pg_dump` has exited successfully; rejects with a `CliError` when it is not
   * installed or exits non-zero. Await it after reading `stream` to the end and before keeping
   * what was read: a dump that stopped half-way ends the stream normally and fails only here.
   */
  done: () => Promise<void>;
};

/** Opens a `pg_dump` (the real one, or a fake in tests). */
export type PgDumpOpener = (
  opts: ConnectionOptions,
  format: PgDumpFormat,
  snapshot?: string,
) => PgDumpStream;

/** How much of a child's stderr is kept for the error message. */
const STDERR_LIMIT = 64 * 1024;

/**
 * Start `pg_dump` and return its output as a stream. Nothing is buffered, so the size of the
 * database does not matter (the previous `execFile` call killed `pg_dump` at 1 GiB of output).
 *
 * @param opts - connection options.
 * @param format - `custom` (default) or `plain`.
 * @param snapshot - an exported snapshot id to dump from.
 * @returns the output stream and a `done()` to await after consuming it.
 */
export function openPgDump(
  opts: ConnectionOptions,
  format: PgDumpFormat = "custom",
  snapshot?: string,
): PgDumpStream {
  const { args, env } = pgDumpInvocation(opts, format, snapshot);
  const child = spawn("pg_dump", args, { env, stdio: ["ignore", "pipe", "pipe"] });
  let stderr = "";
  child.stderr.on("data", (chunk: Buffer) => {
    if (stderr.length < STDERR_LIMIT) stderr += chunk.toString("utf8");
  });
  const exited = new Promise<void>((resolve, reject) => {
    child.on("error", (err) => {
      if ((err as { code?: string }).code === "ENOENT") {
        reject(
          new CliError("pg_dump was not found on PATH.", {
            hint: "Install the PostgreSQL client tools (e.g. `apt install postgresql-client`).",
            exitCode: 2,
          }),
        );
        return;
      }
      reject(new CliError(`pg_dump could not be started: ${err.message}`));
    });
    child.on("close", (code, signal) => {
      if (code === 0) {
        resolve();
        return;
      }
      const detail = stderr.trim();
      const how = signal ? ` (killed by ${signal})` : "";
      reject(new CliError(`pg_dump failed${how}${detail ? `: ${detail}` : "."}`));
    });
  });
  // The caller awaits `done()` later; until then a failure must not count as unhandled.
  exited.catch(() => undefined);
  // If the reader gives up before the end of the dump (a failed write), do not leave pg_dump
  // running against the database. A stream that ended normally is left alone: pg_dump closes its
  // output a moment before it exits, and must be allowed to report its own exit code.
  child.stdout.on("close", () => {
    if (!child.stdout.readableEnded && child.exitCode === null && child.signalCode === null) {
      child.stderr.destroy(); // so "close" does not wait on a wrapper's children holding the pipe
      child.kill();
    }
  });
  return { stream: child.stdout, done: () => exited };
}

// ─────────────────────────── counts and history ──────────────────────────

/**
 * Every table whose rows `pg_dump` writes: ordinary and unlogged tables outside the system
 * schemas, minus tables that belong to an extension (pg_dump leaves their data to the extension).
 * Partitioned parents are skipped; their partitions are counted.
 */
const DUMPED_TABLES_SQL = `
  SELECT n.nspname AS schema, c.relname AS name
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
   WHERE c.relkind = 'r'
     AND c.relpersistence <> 't'
     AND n.nspname NOT IN ('pg_catalog', 'information_schema')
     AND n.nspname !~ '^pg_(toast|temp_)'
     AND NOT EXISTS (
       SELECT 1 FROM pg_depend d
        WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')
   ORDER BY 1, 2`;

/**
 * Count the rows of every table a full dump contains, keyed `schema.table`.
 *
 * @param client - a connection (inside the dump's snapshot when taking a backup).
 */
export async function countTables(client: Queryable): Promise<TableCounts> {
  const tables = await client.query<{ schema: string; name: string }>(DUMPED_TABLES_SQL);
  const counts: TableCounts = {};
  for (const t of tables.rows) {
    const res = await client.query<{ count: string }>(
      `SELECT count(*)::text AS count FROM ${quoteIdent(t.schema)}.${quoteIdent(t.name)}`,
    );
    counts[`${t.schema}.${t.name}`] = Number(res.rows[0]?.count ?? "0");
  }
  return counts;
}

/**
 * Read and summarize the migration history table (`FLYWAY_DEFAULT_SCHEMA` /
 * `FLYWAY_SCHEMA_HISTORY_TABLE`, default `public.flyway_schema_history`). A database without the
 * table summarizes as zero rows.
 */
export async function readSchemaHistory(client: Queryable): Promise<SchemaHistorySummary> {
  const ref = `${quoteIdent(historySchema())}.${quoteIdent(historyTable())}`;
  const exists = await client.query<{ reg: string | null }>("SELECT to_regclass($1)::text AS reg", [
    ref,
  ]);
  if (!exists.rows[0]?.reg) return summarizeSchemaHistory([]);
  const res = await client.query<{
    installed_rank: number;
    version: string | null;
    checksum: number | null;
    success: boolean;
  }>(`SELECT installed_rank, version, checksum, success FROM ${ref} ORDER BY installed_rank`);
  const rows: SchemaHistoryRow[] = res.rows.map((r) => ({
    installedRank: Number(r.installed_rank),
    version: r.version,
    checksum: r.checksum === null ? null : Number(r.checksum),
    success: Boolean(r.success),
  }));
  return summarizeSchemaHistory(rows);
}

/** What a full backup captured: what the sink made of the archive, plus the manifest's facts. */
export type FullCapture<T> = {
  /** Whatever `sink` returned (the written artifact's size and checksum). */
  written: T;
  tableCounts: TableCounts;
  schemaHistory: SchemaHistorySummary;
};

/**
 * Dump the whole database and record, from the very same snapshot, every table's row count and the
 * migration history. A read-only REPEATABLE READ transaction exports its snapshot and `pg_dump`
 * reads through it (`--snapshot`), so the counts describe exactly the rows in the archive.
 *
 * The archive is not returned: it is handed to `sink` as a stream while the snapshot is still
 * open, so it goes straight to disk whatever its size.
 *
 * @param client - a connection to the database being backed up.
 * @param conn - the connection options `pg_dump` uses.
 * @param sink - consumes the dump (writes it to disk); must await `dump.done()` before it keeps
 *   what it read. Its result is returned as `written`.
 * @param open - the pg_dump opener (injected by tests).
 */
export async function captureFullBackup<T>(
  client: Queryable,
  conn: ConnectionOptions,
  sink: (dump: PgDumpStream) => Promise<T>,
  open: PgDumpOpener = openPgDump,
): Promise<FullCapture<T>> {
  await client.query("BEGIN ISOLATION LEVEL REPEATABLE READ, READ ONLY");
  try {
    const snap = await client.query<{ snapshot: string }>("SELECT pg_export_snapshot() AS snapshot");
    const snapshot = snap.rows[0]?.snapshot;
    if (!snapshot) throw new CliError("Could not export a snapshot for the backup.");
    const tableCounts = await countTables(client);
    const schemaHistory = await readSchemaHistory(client);
    const written = await sink(open(conn, "custom", snapshot));
    await client.query("COMMIT");
    return { written, tableCounts, schemaHistory };
  } catch (err) {
    await client.query("ROLLBACK");
    throw err;
  }
}

// ─────────────────────────── verify and decrypt ──────────────────────────

/** Hex SHA-256 of a file, read as a stream (artifacts can be larger than memory). */
export async function sha256File(file: string): Promise<string> {
  const hash = crypto.createHash("sha256");
  await pipeline(createReadStream(file), hash);
  return hash.digest("hex");
}

/**
 * Read an artifact once, hashing it and — when it is encrypted — decrypting it into the void so
 * the key and every byte are authenticated. Nothing is written.
 *
 * @param decipher - the artifact's decipher (from `createArtifactDecipher`), or null when the
 *   artifact is not encrypted.
 * @returns the hex SHA-256, and whether decryption authenticated (null when not encrypted).
 */
async function checkArtifact(
  artifactPath: string,
  decipher: Transform | null,
): Promise<{ digest: string; authenticated: boolean | null }> {
  const hash = crypto.createHash("sha256");
  let offset = 0;
  let authenticated: boolean | null = null;
  /** The write waiting for the decipher to drain, if any (released if the decipher fails). */
  let waiting: (() => void) | null = null;
  const release = (): void => {
    const next = waiting;
    waiting = null;
    next?.();
  };
  // Hash every byte; pass what follows the header on to the decipher.
  const tee = new Writable({
    write(chunk: Buffer, _encoding, callback) {
      hash.update(chunk);
      const skip = Math.max(0, ARTIFACT_HEADER_BYTES - offset);
      offset += chunk.length;
      if (!decipher || authenticated === false || skip >= chunk.length) {
        callback();
        return;
      }
      if (decipher.write(chunk.subarray(skip))) callback();
      else waiting = callback;
    },
  });
  let settled: Promise<void> = Promise.resolve();
  if (decipher) {
    decipher.resume(); // discard the plaintext
    decipher.on("drain", release);
    settled = new Promise<void>((resolve) => {
      decipher.once("error", () => {
        authenticated = false; // keep hashing, stop decrypting
        release();
        resolve();
      });
      decipher.once("end", () => {
        if (authenticated === null) authenticated = true;
        resolve();
      });
    });
  }
  await pipeline(createReadStream(artifactPath), tee);
  if (decipher && authenticated !== false) decipher.end();
  await settled;
  return { digest: hash.digest("hex"), authenticated };
}

/**
 * Verify an artifact against its manifest's SHA-256 and (when encrypted) authenticate the key,
 * then return its plaintext as a stream.
 *
 * The first pass reads the whole artifact without writing anything, so a corrupt artifact or a
 * wrong key fails here with a clear error, before a restore starts or a file is created. The
 * returned stream decrypts again (AES-GCM, authenticated at the end); should the file change
 * between the passes, that surfaces as a stream error (a `CliError`). Works for both artifact
 * formats (`createArtifactDecipher`).
 *
 * @param dir - the backup directory.
 * @param manifest - the backup's manifest.
 * @param key - the data key (required when the artifact is encrypted).
 * @throws CliError on a checksum mismatch, a missing or wrong key, or a bad header.
 */
export async function openVerifiedPlaintext(
  dir: string,
  manifest: BackupManifest,
  key: Buffer | null,
): Promise<Readable> {
  const artifactPath = path.join(dir, manifest.artifact);
  if (manifest.encrypted && key === null) {
    throw new CliError("This backup is encrypted; an encryption key is required to read it.", {
      hint: "Pass --encrypt-key-file <path> or set APIOME_BACKUP_KEY.",
      exitCode: 2,
    });
  }
  let header: Buffer | null = null;
  let check: { digest: string; authenticated: boolean | null };
  try {
    if (manifest.encrypted) {
      header = Buffer.alloc(ARTIFACT_HEADER_BYTES);
      const handle = await fs.open(artifactPath, "r");
      try {
        await handle.read(header, 0, ARTIFACT_HEADER_BYTES, 0);
      } finally {
        await handle.close();
      }
    }
    check = await checkArtifact(
      artifactPath,
      header ? createArtifactDecipher(header, key as Buffer) : null,
    );
  } catch (err) {
    if (err instanceof CliError) {
      // A bad header is reported after the checksum, which explains it better when they disagree.
      const digest = await sha256File(artifactPath).catch(() => "");
      if (digest !== manifest.sha256) throw integrityError(manifest);
      throw err;
    }
    const message = err instanceof Error ? err.message : String(err);
    throw new CliError(`Could not read backup artifact ${artifactPath}: ${message}`);
  }
  if (check.digest !== manifest.sha256) throw integrityError(manifest);
  if (check.authenticated === false) throw decryptionFailedError();
  if (!header) return createReadStream(artifactPath);

  const decipher = createArtifactDecipher(header, key as Buffer);
  const source = createReadStream(artifactPath, { start: ARTIFACT_HEADER_BYTES });
  const out = new PassThrough();
  source.on("error", (err) => out.destroy(err));
  decipher.on("error", (err) => out.destroy(err instanceof CliError ? err : decryptionFailedError()));
  source.pipe(decipher).pipe(out);
  return out;
}

/** The error for an artifact whose bytes no longer match its manifest's SHA-256. */
function integrityError(manifest: BackupManifest): CliError {
  return new CliError(`Backup artifact ${manifest.artifact} failed its SHA-256 integrity check.`, {
    hint: "The artifact is corrupt or was modified after the manifest was written.",
  });
}

export type DecryptResult = {
  backupId: string;
  /** Absolute path of the plaintext file written. */
  path: string;
  /** Bytes written. */
  bytes: number;
  /** Whether the artifact was encrypted (an unencrypted one is copied after the checksum). */
  decrypted: boolean;
};

/**
 * Write a backup's plaintext (for a full backup: the `pg_dump` archive for `pg_restore`) to `dest`.
 *
 * The SHA-256 is verified first; the plaintext is streamed into a temp file next to `dest`, created
 * with mode 0600, and renamed onto `dest` only after decryption authenticated. On any failure the
 * temp file is removed, so `dest` never holds partial or unauthenticated data. An existing `dest`
 * is refused rather than overwritten.
 *
 * @param dir - the backup directory.
 * @param manifest - the backup's manifest.
 * @param key - the data key (required when encrypted).
 * @param dest - the file to write.
 */
export async function decryptBackupToFile(
  dir: string,
  manifest: BackupManifest,
  key: Buffer | null,
  dest: string,
): Promise<DecryptResult> {
  const target = path.resolve(dest);
  const existing = await fs.stat(target).catch(() => null);
  if (existing) {
    throw new CliError(`Refusing to overwrite ${target}.`, {
      hint: "Choose a new --to path, or remove the file first.",
    });
  }
  const plaintext = await openVerifiedPlaintext(dir, manifest, key);
  const temp = path.join(
    path.dirname(target),
    `.${path.basename(target)}.${crypto.randomBytes(6).toString("hex")}.tmp`,
  );
  const handle = await fs.open(temp, "wx", 0o600);
  try {
    await pipeline(plaintext, createWriteStream("", { fd: handle.fd, autoClose: false }));
    await handle.chmod(0o600);
    await handle.sync();
  } catch (err) {
    plaintext.destroy();
    await handle.close().catch(() => undefined);
    await fs.rm(temp, { force: true });
    throw err;
  }
  await handle.close();
  await fs.rename(temp, target);
  const stat = await fs.stat(target);
  return { backupId: manifest.id, path: target, bytes: stat.size, decrypted: manifest.encrypted };
}

// ──────────────────────────────── pg_restore ──────────────────────────────

/**
 * `pg_restore` arguments for the drill: read the archive from stdin into `conn`'s database,
 * without owners or grants (the scratch database belongs to the drill's role), stopping at the
 * first error.
 */
export function pgRestoreInvocation(conn: ConnectionOptions): { args: string[]; env: NodeJS.ProcessEnv } {
  const c = connectionArgs(conn);
  return { args: ["--no-owner", "--no-privileges", "--exit-on-error", ...c.args], env: c.env };
}

/**
 * Restore a custom-format archive streamed on stdin with `pg_restore`.
 *
 * @param archive - the plaintext archive (from `openVerifiedPlaintext`).
 * @param conn - connection to the (empty) target database.
 * @throws CliError when decryption fails mid-stream, pg_restore is missing, or it exits non-zero.
 */
export async function runPgRestore(archive: Readable, conn: ConnectionOptions): Promise<void> {
  const { args, env } = pgRestoreInvocation(conn);
  const child = spawn("pg_restore", args, { env, stdio: ["pipe", "ignore", "pipe"] });
  let stderr = "";
  child.stderr.on("data", (chunk: Buffer) => {
    if (stderr.length < 64 * 1024) stderr += chunk.toString("utf8");
  });
  const exited = new Promise<number>((resolve, reject) => {
    child.on("error", reject);
    child.on("close", (code) => resolve(code ?? 1));
  });
  let feedError: unknown = null;
  try {
    await pipeline(archive, child.stdin);
  } catch (err) {
    feedError = err;
    child.stdin.destroy();
  }
  let code: number;
  try {
    code = await exited;
  } catch (err) {
    if ((err as { code?: string }).code === "ENOENT") {
      throw new CliError("pg_restore was not found on PATH.", {
        hint: "Install the PostgreSQL client tools (e.g. `apt install postgresql-client`).",
        exitCode: 2,
      });
    }
    throw err;
  }
  // A decryption failure truncates the input, so pg_restore fails too: report the cause.
  if (feedError instanceof CliError) throw feedError;
  if (code !== 0) {
    throw new CliError(`pg_restore failed (exit ${code})${stderr.trim() ? `: ${stderr.trim()}` : "."}`);
  }
  if (feedError) throw feedError;
}

// ─────────────────────────────── full drill ───────────────────────────────

/** Validate a scratch database name: a plain identifier that is not a system database. */
export function assertSafeScratchDatabase(name: string): void {
  if (!/^[a-z_][a-z0-9_]{0,62}$/.test(name)) {
    throw new CliError(
      `Invalid scratch database name "${name}" (use lowercase letters, digits, underscores).`,
    );
  }
  if (["postgres", "template0", "template1", "apiome"].includes(name)) {
    throw new CliError(`Refusing to use "${name}" as a scratch database.`);
  }
}

/** Default scratch database name for a drill of `backupId`. */
export function defaultScratchDatabase(backupId: string): string {
  return `dr_drill_${backupId.replace(/[^a-z0-9_]/gi, "_").toLowerCase()}`.slice(0, 63);
}

/** The I/O a full drill performs, injectable so the flow is tested without PostgreSQL tools. */
export type FullDrillDeps = {
  /** Restore the archive into the database `conn` points at. */
  restore: (archive: Readable, conn: ConnectionOptions) => Promise<void>;
  /** Open a connection to `conn`, run `fn`, close it. */
  withConnection: <T>(conn: ConnectionOptions, fn: (client: Queryable) => Promise<T>) => Promise<T>;
};

/** The real dependencies: `pg_restore` and a `pg` connection. */
export const realFullDrillDeps: FullDrillDeps = {
  restore: runPgRestore,
  withConnection: (conn, fn) => withClient(conn, fn),
};

export type FullDrillOptions = {
  dir: string;
  manifest: BackupManifest;
  key: Buffer | null;
  /** The operator's connection (the scratch database is created on the same server). */
  conn: ConnectionOptions;
  scratchDatabase: string;
  /** Time source; read once before the restore and once after verification. */
  clock?: () => Date;
  rtoTargetSeconds?: number;
  rpoTargetSeconds?: number;
  /** The settings whose encryption keys are checked (default: this process's environment). */
  env?: NodeJS.ProcessEnv;
};

export type FullDrillOutcome = {
  checks: VerificationCheck[];
  summary: DrillSummary;
  rowsRestored: number;
};

/**
 * Drill a full backup: verify its SHA-256, create the scratch database, stream the decrypted
 * archive into `pg_restore`, then compare the restored migration history and every table's row
 * count with the manifest, and check that the settings hold every key the restored rows are sealed
 * with (#8109). RTO runs from the start to the end of verification. The scratch database is dropped
 * afterwards (only if this drill created it); live data is never touched.
 *
 * A restore that fails is reported as a failed check, not thrown, so the drill still grades `fail`.
 *
 * @param client - a connection to the live database (used only to create/drop the scratch one).
 * @param opts - see `FullDrillOptions`.
 * @param deps - I/O seams (defaults to the real tools).
 */
export async function runFullDrill(
  client: Queryable,
  opts: FullDrillOptions,
  deps: FullDrillDeps = realFullDrillDeps,
): Promise<FullDrillOutcome> {
  const clock = opts.clock ?? (() => new Date());
  const startedAt = clock();
  assertSafeScratchDatabase(opts.scratchDatabase);
  const current = await client.query<{ name: string }>("SELECT current_database() AS name");
  if (current.rows[0]?.name === opts.scratchDatabase) {
    throw new CliError(`Refusing to use the connected database "${opts.scratchDatabase}" as the scratch database.`);
  }

  const archive = await openVerifiedPlaintext(opts.dir, opts.manifest, opts.key);
  const db = quoteIdent(opts.scratchDatabase);
  try {
    await client.query(`CREATE DATABASE ${db}`);
  } catch (err) {
    archive.destroy();
    const message = err instanceof Error ? err.message : String(err);
    throw new CliError(`Could not create scratch database "${opts.scratchDatabase}": ${message}`, {
      hint: "The drill needs CREATEDB. If an earlier drill left the database behind, drop it first.",
    });
  }

  try {
    const scratch = connectionForDatabase(opts.conn, opts.scratchDatabase);
    const checks: VerificationCheck[] = [];
    let rowsRestored = 0;
    try {
      await deps.restore(archive, scratch);
      const restored = await deps.withConnection(scratch, async (c) => ({
        counts: await countTables(c),
        history: await readSchemaHistory(c),
        keys: await checkEncryptionKeys(c, opts.env),
      }));
      rowsRestored = totalRows(restored.counts);
      checks.push(compareSchemaHistory(opts.manifest.schemaHistory, restored.history));
      checks.push(...compareTableCounts(opts.manifest.tableCounts, restored.counts));
      checks.push(...encryptionKeyChecks(restored.keys));
    } catch (err) {
      archive.destroy();
      checks.push({
        name: "restore",
        expected: "pg_restore succeeds",
        actual: err instanceof Error ? err.message : String(err),
        ok: false,
      });
    }
    const summary = summarizeDrill({
      startedAt,
      finishedAt: clock(),
      rpoMarker: opts.manifest.rpoMarker,
      recordsRestored: rowsRestored,
      verified: checks.every((c) => c.ok),
      rtoTargetSeconds: opts.rtoTargetSeconds,
      rpoTargetSeconds: opts.rpoTargetSeconds,
    });
    return { checks, summary, rowsRestored };
  } finally {
    await client.query(`DROP DATABASE IF EXISTS ${db} WITH (FORCE)`);
  }
}
