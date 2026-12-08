/**
 * Apply SQL migrations from scripts/ using Flyway-compatible conventions.
 *
 * - Scripts are named `V<version>__<description>.sql` (Flyway versioned migrations). The
 *   version is a zero-padded sequential number (`V001`, `V002`, …); parts may be separated by
 *   `.` or `_`; the description follows the `__` separator. Versions must be unique — two files
 *   claiming one version is an error, because only one of them could ever be applied.
 * - Applied state is tracked in a Flyway-shaped history table (`flyway_schema_history`) living
 *   in the configured history schema (default `public`, which survives the app `apiome` schema
 *   being dropped by `clean`).
 * - A database with no recorded history but a populated `apiome` schema is refused rather than
 *   migrated from V001; `--baseline <version>` records the scripts it already has instead.
 * - Each script's content is checksummed (CRC32 over newline-normalized bytes). On a re-run the
 *   stored checksum is validated against the current file so accidental edits to an already
 *   applied migration are surfaced (resolve with `repair`).
 */

import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

import type pg from "pg";

import { CliError } from "./errors.js";

/** Flyway versioned-migration filename: `V<version>__<description>.sql`. */
const MIGRATION_FILE_PATTERN = /^V(\d+(?:[._]\d+)*)__(.+)\.sql$/;

/** History table name (override with FLYWAY_SCHEMA_HISTORY_TABLE). */
export function historyTable(): string {
  const name = process.env.FLYWAY_SCHEMA_HISTORY_TABLE?.trim();
  return name && name !== "" ? name : "flyway_schema_history";
}

/** Schema the history table lives in (override with FLYWAY_DEFAULT_SCHEMA). */
export function historySchema(): string {
  const name = process.env.FLYWAY_DEFAULT_SCHEMA?.trim();
  return name && name !== "" ? name : "public";
}

/** Quote a Postgres identifier (schema/table) for safe interpolation. */
function quoteIdent(name: string): string {
  return `"${name.replace(/"/g, '""')}"`;
}

/** Fully-qualified, quoted history table reference, e.g. `"public"."flyway_schema_history"`. */
function historyRef(): string {
  return `${quoteIdent(historySchema())}.${quoteIdent(historyTable())}`;
}

/** Package root scripts/ directory (parent of dist/ at runtime). */
export function defaultScriptsDir(): string {
  const here = path.dirname(fileURLToPath(import.meta.url));
  return path.join(here, "..", "scripts");
}

export function isMigrationFilename(name: string): boolean {
  return MIGRATION_FILE_PATTERN.test(name);
}

export type ParsedMigration = {
  /** Version digits, e.g. `20251026012616`. */
  version: string;
  /** Human description (underscores become spaces), e.g. `multitenant init`. */
  description: string;
};

/** Parse a Flyway versioned filename into its version and description. */
export function parseMigrationName(name: string): ParsedMigration {
  const match = name.match(MIGRATION_FILE_PATTERN);
  if (!match) {
    throw new CliError(`Not a Flyway versioned migration filename: ${name}`, { exitCode: 2 });
  }
  return { version: match[1] ?? "", description: (match[2] ?? "").replace(/_/g, " ") };
}

/**
 * Comparison key for a version, with each numeric part normalized so zero-padding cannot hide a
 * collision: `V7`, `V07` and `V0.7` all key as `7`. History rows keep the raw digits (that is what
 * `parseMigrationName` returns and what applied rows are matched on) — this key exists only to
 * decide whether two *files* claim the same slot.
 */
function versionKey(version: string): string {
  return version
    .split(/[._]/)
    .map((part) => String(Number(part)))
    .join(".");
}

/**
 * The next unused version, formatted like the file that collided (`V200` → `V221`), for the hint.
 * Falls back to the raw number when no file has a plain integer version.
 */
function suggestNextVersion(files: string[], like: string): string {
  let max = 0;
  for (const file of files) {
    const numeric = Number(versionKey(parseMigrationName(file).version).split(".")[0] ?? "0");
    if (Number.isFinite(numeric) && numeric > max) max = numeric;
  }
  const next = String(max + 1);
  return next.padStart(like.length, "0");
}

/**
 * List the versioned migration scripts in `scriptsDir`, sorted by filename.
 *
 * Two files claiming the same version is rejected here rather than left to surface downstream:
 * history is keyed by version, so only one of them can ever be recorded — the rest are treated as
 * already applied and silently never run. When that happened the symptom was a checksum mismatch
 * naming the *older* migration (the one that did apply), which sends you hunting for an edit that
 * never happened. Fail with the collision itself instead.
 */
export async function listMigrationFiles(scriptsDir: string): Promise<string[]> {
  let entries: string[];
  try {
    entries = await fs.readdir(scriptsDir);
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    throw new CliError(`Could not read migrations directory ${scriptsDir}: ${message}`, {
      exitCode: 2,
    });
  }
  const files = entries.filter(isMigrationFilename).sort();

  const byVersion = new Map<string, string[]>();
  for (const file of files) {
    const key = versionKey(parseMigrationName(file).version);
    const group = byVersion.get(key) ?? [];
    group.push(file);
    byVersion.set(key, group);
  }
  const duplicates = [...byVersion.entries()].filter(([, group]) => group.length > 1);
  if (duplicates.length > 0) {
    const detail = duplicates
      .map(([version, group]) => `  version ${version}: ${group.join(", ")}`)
      .join("\n");
    const [firstVersion, firstGroup] = duplicates[0] ?? ["", []];
    const suggestion = suggestNextVersion(files, firstVersion);
    throw new CliError(
      `Duplicate migration version${duplicates.length === 1 ? "" : "s"} in ${scriptsDir}:\n${detail}`,
      {
        hint:
          "Migration history is keyed by version, so only one script per version is ever applied — " +
          "the others are skipped without running. Renumber the newest to the next free version " +
          `(V${suggestion}), keeping its description, and update any references to its filename.\n` +
          `  git mv ${scriptsDir}/${firstGroup[1] ?? "<file>"} ` +
          `${scriptsDir}/V${suggestion}__<description>.sql`,
        exitCode: 2,
      },
    );
  }
  return files;
}

// ─────────────────────────────── checksum ───────────────────────────────

const CRC32_TABLE = (() => {
  const table = new Int32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) {
      c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    }
    table[n] = c;
  }
  return table;
})();

/**
 * Flyway-style CRC32 checksum of a migration's contents. Line endings are normalized (CRLF/CR
 * → LF) so the same script checksums identically across platforms and git autocrlf settings.
 * Returned as a signed 32-bit integer to match Flyway's `checksum INTEGER` column.
 */
export function computeChecksum(sql: string): number {
  const normalized = sql.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  const bytes = Buffer.from(normalized, "utf8");
  let crc = 0 ^ -1;
  for (let i = 0; i < bytes.length; i++) {
    const byte = bytes[i] ?? 0;
    crc = (crc >>> 8) ^ (CRC32_TABLE[(crc ^ byte) & 0xff] ?? 0);
  }
  return (crc ^ -1) | 0; // signed 32-bit
}

// ─────────────────────────── history table ──────────────────────────────

function ensureHistoryTableSql(): string {
  const schema = quoteIdent(historySchema());
  const ref = historyRef();
  return `
CREATE SCHEMA IF NOT EXISTS ${schema};

CREATE TABLE IF NOT EXISTS ${ref} (
  installed_rank INTEGER NOT NULL,
  version VARCHAR(50),
  description VARCHAR(200) NOT NULL,
  type VARCHAR(20) NOT NULL,
  script VARCHAR(1000) NOT NULL,
  checksum INTEGER,
  installed_by VARCHAR(100) NOT NULL,
  installed_on TIMESTAMP NOT NULL DEFAULT now(),
  execution_time INTEGER NOT NULL,
  success BOOLEAN NOT NULL,
  CONSTRAINT ${quoteIdent(`${historyTable()}_pk`)} PRIMARY KEY (installed_rank)
);

CREATE INDEX IF NOT EXISTS ${quoteIdent(`${historyTable()}_s_idx`)}
  ON ${ref} (success);
`;
}

export async function ensureHistoryTable(client: pg.Client): Promise<void> {
  await client.query(ensureHistoryTableSql());
}

export type AppliedMigration = {
  version: string | null;
  description: string;
  script: string;
  checksum: number | null;
  success: boolean;
  installedRank: number;
};

export async function fetchAppliedMigrations(
  client: pg.Client,
  opts: { createTable?: boolean } = {},
): Promise<AppliedMigration[]> {
  if (opts.createTable ?? true) {
    await ensureHistoryTable(client);
  }
  try {
    const res = await client.query<{
      version: string | null;
      description: string;
      script: string;
      checksum: number | null;
      success: boolean;
      installed_rank: number;
    }>(
      `SELECT version, description, script, checksum, success, installed_rank
         FROM ${historyRef()} ORDER BY installed_rank`,
    );
    return res.rows.map((r) => ({
      version: r.version,
      description: r.description,
      script: r.script,
      checksum: r.checksum,
      success: r.success,
      installedRank: r.installed_rank,
    }));
  } catch (err) {
    if (isUndefinedRelation(err)) return [];
    throw err;
  }
}

function isUndefinedRelation(err: unknown): boolean {
  return typeof err === "object" && err !== null && (err as { code?: string }).code === "42P01";
}

// ──────────────────────────────── status ────────────────────────────────

/**
 * Earlier checksums of migrations that were corrected after release, keyed by script filename.
 *
 * A database that applied the earlier text recorded its checksum. Validation accepts it as well
 * as the current one, so a correction does not force `apiome-db repair` on every such database.
 * List a script here only when the correction leaves a database that ran either text in the same
 * state, and say why next to the entry.
 */
export const SUPERSEDED_CHECKSUMS: Readonly<Record<string, readonly number[]>> = {
  // Missing `SET search_path TO apiome, public`: the trigram indexes failed on a database upgraded
  // from V418 or later. Where it succeeded, the search path carried over from V417 was that one.
  "V424__public_browse_counts_and_name_search_7199.sql": [-1622066416],
  // Began with `DROP SCHEMA IF EXISTS apiome CASCADE` (#7770). On the empty database V001 runs
  // against, dropping a missing schema and `CREATE SCHEMA IF NOT EXISTS` leave the same state.
  "V001__database_schema_for_multi_tenant_system.sql": [508674931],
};

/**
 * Whether `checksum` is an accepted earlier checksum of the migration `file`.
 *
 * @param file - Migration script filename, e.g. `V424__public_browse_counts_and_name_search_7199.sql`.
 * @param checksum - The checksum recorded in the history table.
 * @returns True when the recorded checksum is listed in {@link SUPERSEDED_CHECKSUMS} for `file`.
 */
export function isSupersededChecksum(file: string, checksum: number): boolean {
  return SUPERSEDED_CHECKSUMS[file]?.includes(checksum) ?? false;
}

export type MigrationStatus = {
  scriptsDir: string;
  applied: string[];
  pending: string[];
  /** Successful rows in the history table, counting any whose script is no longer on disk. */
  recorded: number;
};

/**
 * Compute applied/pending migrations and validate that already-applied scripts have not changed
 * on disk (checksum mismatch → error pointing at `repair`).
 */
export async function getMigrationStatus(
  client: pg.Client,
  scriptsDir: string,
  opts: { createTable?: boolean } = {},
): Promise<MigrationStatus> {
  const files = await listMigrationFiles(scriptsDir);
  const appliedRows = await fetchAppliedMigrations(client, opts);
  const appliedByVersion = new Map<string, AppliedMigration>();
  let recorded = 0;
  for (const row of appliedRows) {
    if (row.success) recorded += 1;
    if (row.version !== null && row.success) appliedByVersion.set(row.version, row);
  }

  const applied: string[] = [];
  const pending: string[] = [];
  for (const file of files) {
    const { version } = parseMigrationName(file);
    const row = appliedByVersion.get(version);
    if (!row) {
      pending.push(file);
      continue;
    }
    applied.push(file);
    const checksum = computeChecksum(await fs.readFile(path.join(scriptsDir, file), "utf8"));
    if (row.checksum !== null && row.checksum !== checksum && !isSupersededChecksum(file, row.checksum)) {
      throw new CliError(
        `Checksum mismatch for applied migration ${file} ` +
          `(recorded ${row.checksum}, current ${checksum}).`,
        {
          hint:
            "An already-applied migration was edited. Revert the file, or run " +
            "`apiome-db repair` to realign recorded checksums to the current files.",
          exitCode: 1,
        },
      );
    }
  }
  return { scriptsDir, applied, pending, recorded };
}

// ─────────────────────────────── baseline ───────────────────────────────

/** The application schema the migrations build (and `clean` drops). */
const APP_SCHEMA = "apiome";

/**
 * Name one table, view or sequence in the application schema, ignoring the history table itself
 * (it lives there when `FLYWAY_DEFAULT_SCHEMA=apiome`). Extension functions do not count, so a
 * schema that holds only `uuid-ossp` / `pg_trgm` reads as empty.
 *
 * @param client - Open connection.
 * @returns A schema-qualified relation name, or null when the schema is missing or empty.
 */
export async function findAppSchemaRelation(client: pg.Client): Promise<string | null> {
  const res = await client.query<{ relname: string }>(
    `SELECT c.relname
       FROM pg_catalog.pg_class c
       JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = $1
        AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')
        AND NOT (n.nspname = $2 AND c.relname = $3)
      ORDER BY c.relname
      LIMIT 1`,
    [APP_SCHEMA, historySchema(), historyTable()],
  );
  const name = res.rows[0]?.relname;
  return name === undefined ? null : `${APP_SCHEMA}.${name}`;
}

/**
 * Compare two migration versions part by part as numbers (`9` < `10`, `1_1` < `2`).
 *
 * @returns Negative, zero or positive, like `Array.prototype.sort` comparators.
 */
export function compareVersions(a: string, b: string): number {
  const left = versionKey(a).split(".").map(Number);
  const right = versionKey(b).split(".").map(Number);
  for (let i = 0; i < Math.max(left.length, right.length); i++) {
    const diff = (left[i] ?? 0) - (right[i] ?? 0);
    if (diff !== 0) return diff;
  }
  return 0;
}

/**
 * Split the pending scripts at a `--baseline` version: the ones at or below it are recorded as
 * applied without running, the rest run as usual.
 *
 * @param pending - Pending script filenames, sorted.
 * @param baseline - Version as typed (`490`, `V490`, `0490` all name `V490__…`).
 * @returns The scripts to record and the scripts still to run.
 * @throws CliError (exit 2) when no script has that version.
 */
export function splitAtBaseline(
  pending: string[],
  baseline: string,
): { baselined: string[]; remaining: string[] } {
  const version = baseline.trim().replace(/^[Vv]/, "");
  if (!/^\d+(?:[._]\d+)*$/.test(version)) {
    throw new CliError(`--baseline must be a migration version such as 490 or V490, not "${baseline}".`, {
      exitCode: 2,
    });
  }
  if (!pending.some((file) => compareVersions(parseMigrationName(file).version, version) === 0)) {
    throw new CliError(`--baseline ${baseline} does not name a migration script.`, {
      hint: "Pass the version of the last migration the database already has, e.g. --baseline 490.",
      exitCode: 2,
    });
  }
  const baselined: string[] = [];
  const remaining: string[] = [];
  for (const file of pending) {
    if (compareVersions(parseMigrationName(file).version, version) <= 0) baselined.push(file);
    else remaining.push(file);
  }
  return { baselined, remaining };
}

/**
 * Record scripts as applied without running them (Flyway `baseline`), in one transaction. Each row
 * has type `BASELINE`, the current file's checksum and an execution time of 0.
 *
 * @param client - Open connection; the history table must exist.
 * @param scriptsDir - Directory holding the scripts.
 * @param files - Script filenames to record, in version order.
 */
async function recordBaseline(client: pg.Client, scriptsDir: string, files: string[]): Promise<void> {
  await client.query("BEGIN");
  try {
    let rank = await nextInstalledRank(client);
    for (const file of files) {
      const { version, description } = parseMigrationName(file);
      const checksum = computeChecksum(await fs.readFile(path.join(scriptsDir, file), "utf8"));
      await client.query(
        `INSERT INTO ${historyRef()}
           (installed_rank, version, description, type, script, checksum,
            installed_by, execution_time, success)
         VALUES ($1, $2, $3, 'BASELINE', $4, $5, current_user, 0, true)`,
        [rank, version, description, file, checksum],
      );
      rank += 1;
    }
    await client.query("COMMIT");
  } catch (err) {
    await client.query("ROLLBACK");
    throw err;
  }
}

/**
 * Decide what to do with a database whose history records nothing.
 *
 * Without history every script is pending, and running them from the top on a populated schema
 * would rebuild it over live data (the first release of V001 began with `DROP SCHEMA apiome
 * CASCADE`). That happens when the history table moved (`FLYWAY_DEFAULT_SCHEMA` or
 * `FLYWAY_SCHEMA_HISTORY_TABLE` changed), or after a restore of only the `apiome` schema.
 *
 * @param client - Open connection.
 * @param status - Current migration status.
 * @param baseline - The `--baseline` version, if given.
 * @returns The scripts to record without running (empty when there is no baseline).
 * @throws CliError (exit 2) when the schema is populated and no baseline was given, or when a
 *   baseline is given for a database that has history or an empty schema.
 */
async function checkBaseline(
  client: pg.Client,
  status: MigrationStatus,
  baseline: string | undefined,
): Promise<{ baselined: string[]; remaining: string[] }> {
  const history = `${historySchema()}.${historyTable()}`;
  if (status.recorded > 0) {
    if (baseline !== undefined) {
      throw new CliError(`--baseline applies only to a database with no migration history; ${history} has ${status.recorded} row(s).`, {
        hint: "Run `apiome-db migrate` without --baseline.",
        exitCode: 2,
      });
    }
    return { baselined: [], remaining: status.pending };
  }

  const relation = await findAppSchemaRelation(client);
  if (relation === null) {
    if (baseline !== undefined) {
      throw new CliError(`--baseline given, but the ${APP_SCHEMA} schema is empty: there is nothing to baseline.`, {
        hint: "Run `apiome-db migrate` without --baseline to build the schema.",
        exitCode: 2,
      });
    }
    return { baselined: [], remaining: status.pending };
  }
  if (baseline === undefined) {
    throw new CliError(
      `Refusing to migrate: ${history} records no migrations, but the ${APP_SCHEMA} schema ` +
        `already holds data (found ${relation}).`,
      {
        hint:
          "Running every script from V001 over an existing schema would damage it. Usually the " +
          "history table is elsewhere: check FLYWAY_DEFAULT_SCHEMA and FLYWAY_SCHEMA_HISTORY_TABLE " +
          "against the first run, or restore public.flyway_schema_history with the apiome schema. " +
          "If the schema really is at a known version (the newest script of the apiome-db release " +
          "that last migrated it), record it without running anything:\n" +
          "  apiome-db migrate --baseline <version> --dry-run   (preview, then run without --dry-run)",
        exitCode: 2,
      },
    );
  }
  return splitAtBaseline(status.pending, baseline);
}

// ──────────────────────────────── apply ─────────────────────────────────

export type ApplyOptions = {
  scriptsDir: string;
  dryRun?: boolean;
  /**
   * Version the database is already at when its history is missing (`--baseline`). Scripts up to
   * and including it are recorded without running; later ones run. Accepted only when the history
   * is empty and the `apiome` schema is populated.
   */
  baseline?: string;
};

export type ApplyResult = {
  applied: string[];
  skipped: string[];
  /** Scripts recorded as applied without running (`--baseline`). */
  baselined: string[];
  dryRun: boolean;
};

async function nextInstalledRank(client: pg.Client): Promise<number> {
  const res = await client.query<{ max: number | null }>(
    `SELECT max(installed_rank) AS max FROM ${historyRef()}`,
  );
  return (res.rows[0]?.max ?? 0) + 1;
}

async function applyOneFile(
  client: pg.Client,
  scriptsDir: string,
  filename: string,
): Promise<void> {
  const sql = await fs.readFile(path.join(scriptsDir, filename), "utf8");
  const { version, description } = parseMigrationName(filename);
  const checksum = computeChecksum(sql);

  await client.query("BEGIN");
  try {
    const startedAt = process.hrtime.bigint();
    await client.query(sql);
    const executionMs = Number((process.hrtime.bigint() - startedAt) / 1_000_000n);
    const rank = await nextInstalledRank(client);
    await client.query(
      `INSERT INTO ${historyRef()}
         (installed_rank, version, description, type, script, checksum,
          installed_by, execution_time, success)
       VALUES ($1, $2, $3, 'SQL', $4, $5, current_user, $6, true)`,
      [rank, version, description, filename, checksum, executionMs],
    );
    await client.query("COMMIT");
  } catch (err) {
    await client.query("ROLLBACK");
    throw err;
  }
}

export async function applyPendingMigrations(
  client: pg.Client,
  opts: ApplyOptions,
): Promise<ApplyResult> {
  const { scriptsDir, dryRun = false } = opts;
  const status = await getMigrationStatus(client, scriptsDir, { createTable: !dryRun });
  const { baselined, remaining } = await checkBaseline(client, status, opts.baseline);

  if (status.pending.length === 0) {
    return { applied: [], skipped: status.applied, baselined: [], dryRun };
  }
  if (dryRun) {
    return { applied: remaining, skipped: status.applied, baselined, dryRun: true };
  }

  await ensureHistoryTable(client);
  if (baselined.length > 0) await recordBaseline(client, scriptsDir, baselined);

  const applied: string[] = [];
  for (const filename of remaining) {
    try {
      await applyOneFile(client, scriptsDir, filename);
      applied.push(filename);
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      const { version } = parseMigrationName(filename);
      throw new CliError(`Failed applying migration ${filename}: ${message}`, {
        hint:
          "Fix the script or, if it was applied manually, record it:\n" +
          `  INSERT INTO ${historyRef()} (installed_rank, version, description, type, ` +
          `script, checksum, installed_by, execution_time, success)\n` +
          `  VALUES ((SELECT coalesce(max(installed_rank),0)+1 FROM ${historyRef()}), ` +
          `'${version}', '<desc>', 'SQL', '${filename}', 0, current_user, 0, true);`,
        exitCode: 1,
      });
    }
  }
  return { applied, skipped: status.applied, baselined, dryRun };
}

// ──────────────────────────────── repair ────────────────────────────────

export type RepairResult = {
  /** Filenames whose recorded checksum was realigned to the current file. */
  realigned: string[];
  /** installed_rank values of failed (success=false) rows that were removed. */
  removedFailed: number[];
};

/**
 * Flyway-style repair: realign recorded checksums to the current migration files and remove any
 * failed (`success = false`) history rows so they can be retried.
 */
export async function repairHistory(
  client: pg.Client,
  scriptsDir: string,
): Promise<RepairResult> {
  const applied = await fetchAppliedMigrations(client);
  const files = await listMigrationFiles(scriptsDir);
  const fileByVersion = new Map<string, string>();
  for (const file of files) fileByVersion.set(parseMigrationName(file).version, file);

  const realigned: string[] = [];
  const removedFailed: number[] = [];

  await client.query("BEGIN");
  try {
    for (const row of applied) {
      if (!row.success) {
        await client.query(`DELETE FROM ${historyRef()} WHERE installed_rank = $1`, [
          row.installedRank,
        ]);
        removedFailed.push(row.installedRank);
        continue;
      }
      if (row.version === null) continue;
      const file = fileByVersion.get(row.version);
      if (!file) continue;
      const checksum = computeChecksum(await fs.readFile(path.join(scriptsDir, file), "utf8"));
      if (row.checksum !== checksum) {
        await client.query(
          `UPDATE ${historyRef()} SET checksum = $1 WHERE installed_rank = $2`,
          [checksum, row.installedRank],
        );
        realigned.push(file);
      }
    }
    await client.query("COMMIT");
  } catch (err) {
    await client.query("ROLLBACK");
    throw err;
  }
  return { realigned, removedFailed };
}

// ──────────────────────────────── clean ─────────────────────────────────

export type CleanResult = {
  droppedSchema: string;
  droppedHistory: string;
};

/**
 * Tables dropped per transaction by {@link cleanDatabase}. Each table brings its indexes,
 * constraints, triggers and row types with it (about 25 locks per table on the current schema),
 * so a batch stays far below the server's shared lock table (64 × max_connections by default).
 */
export const CLEAN_TABLE_BATCH = 20;

/**
 * Flyway-style clean: drop the application schema (`apiome`) and the migration history table so the
 * database can be rebuilt from scratch by `migrate`. Destructive; callers must gate this.
 *
 * One `DROP SCHEMA … CASCADE` takes a lock on every object in the schema in a single transaction:
 * over 11,000 on the current schema, more than a default server's lock table holds, so it failed
 * with "out of shared memory" (#7795). The work is split instead:
 *
 *   1. drop the history table, so an interrupted clean leaves a database `migrate` refuses (its
 *      schema is populated but it records no migrations) instead of one it thinks is current;
 *   2. drop the schema's tables {@link CLEAN_TABLE_BATCH} at a time, one transaction per batch;
 *   3. drop the schema, now holding only functions, types, views and sequences.
 *
 * Run again after an interruption, it finishes the job.
 *
 * @param client - Open connection, outside a transaction.
 * @returns The dropped schema and history table names.
 */
export async function cleanDatabase(client: pg.Client): Promise<CleanResult> {
  await client.query(`DROP TABLE IF EXISTS ${historyRef()}`);

  const tables = await client.query<{ name: string }>(
    `SELECT c.relname AS name
       FROM pg_catalog.pg_class c
       JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = $1 AND c.relkind IN ('r', 'p') AND NOT c.relispartition
      ORDER BY c.relname`,
    [APP_SCHEMA],
  );
  const names = tables.rows.map((r) => `${quoteIdent(APP_SCHEMA)}.${quoteIdent(r.name)}`);
  for (let i = 0; i < names.length; i += CLEAN_TABLE_BATCH) {
    const batch = names.slice(i, i + CLEAN_TABLE_BATCH).join(", ");
    // One statement, so one transaction per batch (the connection is in autocommit).
    await client.query(`DROP TABLE IF EXISTS ${batch} CASCADE`);
  }

  await client.query(`DROP SCHEMA IF EXISTS ${quoteIdent(APP_SCHEMA)} CASCADE`);
  return { droppedSchema: APP_SCHEMA, droppedHistory: `${historySchema()}.${historyTable()}` };
}

/** Whether Flyway-style clean is disabled (default true, matching Flyway 10). */
export function cleanDisabled(): boolean {
  const v = process.env.FLYWAY_CLEAN_DISABLED?.trim().toLowerCase();
  if (v === undefined || v === "") return true;
  return !(v === "false" || v === "0" || v === "no");
}
