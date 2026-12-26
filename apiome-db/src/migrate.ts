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
 * - Migrators are serialised (#7777): `migrate` takes a session advisory lock before it reads the
 *   history, so a second one waits and then finds nothing pending; the history table allows one
 *   successful row per version. Each script runs with a `lock_timeout` (5 s by default) and is
 *   tried again a few times when it hits it. Session settings are reset (`RESET ALL`) after every
 *   script, so each one starts from the defaults on a fresh install and an upgrade alike.
 * - A script whose leading comments hold `-- apiome:no-transaction` runs statement by statement in
 *   autocommit (for `CREATE INDEX CONCURRENTLY`); see `migration-script.ts`.
 * - Nothing runs while an `apiome` index is INVALID (a failed `CREATE INDEX CONCURRENTLY`), unless
 *   a pending script rebuilds it (#7799); see `invalid-indexes.ts`.
 */

import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

import type pg from "pg";

import { CliError } from "./errors.js";
import { findInvalidIndexes, invalidIndexError } from "./invalid-indexes.js";
import { concurrentlyDroppedIndexes, isNoTransactionScript, splitStatements } from "./migration-script.js";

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

/**
 * One successful row per version (#7777). Two migrators that both applied a script used to leave
 * two success rows for it; with this index the second one's history insert fails, and with it the
 * transaction that ran the script.
 *
 * Lock impact: a plain `CREATE UNIQUE INDEX` takes a SHARE lock on the history table only, which
 * no application query reads or writes, for the instant a few hundred rows take to index;
 * `migrate` and `repair` create it under the migration lock, so no other migrator is writing the
 * table. Rollback: `DROP INDEX IF EXISTS <schema>.<table>_version_success_uidx`; a migrator of
 * this version or later creates it again on its next run.
 */
function ensureSuccessIndexSql(): string {
  return `
CREATE UNIQUE INDEX IF NOT EXISTS ${quoteIdent(`${historyTable()}_version_success_uidx`)}
  ON ${historyRef()} (version) WHERE success;
`;
}

/**
 * Create the history table and its indexes when missing.
 *
 * @param client - Open connection.
 * @param opts.uniqueIndex - Also create the one-success-row-per-version index (default true).
 *   `repair` skips it until it has removed duplicate rows the index would reject.
 * @throws CliError (exit 1) when the history already holds two successful rows for one version.
 */
export async function ensureHistoryTable(
  client: pg.Client,
  opts: { uniqueIndex?: boolean } = {},
): Promise<void> {
  await client.query(ensureHistoryTableSql());
  if (!(opts.uniqueIndex ?? true)) return;
  try {
    await client.query(ensureSuccessIndexSql());
  } catch (err) {
    if (!isUniqueViolation(err)) throw err;
    throw new CliError(
      `${historySchema()}.${historyTable()} records some migration version as applied more than once.`,
      {
        hint:
          "Two migrators ran at the same time before the migration lock existed. Run " +
          "`apiome-db repair`: it keeps the first successful row of each version and removes the rest.",
        exitCode: 1,
      },
    );
  }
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

/** SQLSTATE of a PostgreSQL error, or undefined for anything else. */
function sqlState(err: unknown): string | undefined {
  return typeof err === "object" && err !== null ? (err as { code?: string }).code : undefined;
}

function isUndefinedRelation(err: unknown): boolean {
  return sqlState(err) === "42P01";
}

/** `unique_violation`. */
function isUniqueViolation(err: unknown): boolean {
  return sqlState(err) === "23505";
}

/** `lock_not_available`: what a statement raises when `lock_timeout` runs out. */
export function isLockTimeout(err: unknown): boolean {
  return sqlState(err) === "55P03";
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
  // Missing `SET search_path TO apiome, public`: `uuid_generate_v4()` resolved through V184's path,
  // which the migrator now resets after every script (#7777). Where it ran, it ran with that path.
  "V185__source_change_audit_2360.sql": [-1971569973],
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

// ───────────────────────────── migration lock ─────────────────────────────

/** Text whose `hashtext` is the session advisory lock key every migrator takes (#7777). */
export const MIGRATION_LOCK_NAME = "apiome-db:migrate";

/** How often a waiting migrator asks for the lock again. */
const LOCK_POLL_MS = 250;

export type MigrationLockOptions = {
  /**
   * Seconds to wait for another migrator to finish (`--lock-wait`). Undefined waits as long as it
   * takes; 0 gives up at once when the lock is held.
   */
  lockWaitSeconds?: number;
  /** Called once when the lock is held by another session and this one starts waiting. */
  onLockWait?: () => void;
};

/** Resolve after `ms` milliseconds. */
function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** Try once for the migration lock; true when this session now holds it. */
async function tryMigrationLock(client: pg.Client): Promise<boolean> {
  const res = await client.query<{ locked: boolean }>(
    "SELECT pg_try_advisory_lock(hashtext($1)) AS locked",
    [MIGRATION_LOCK_NAME],
  );
  return res.rows[0]?.locked === true;
}

/**
 * Take the session advisory lock that serialises migrators: two replicas' init containers, or a
 * manual run during a deploy. The second waits for the first and then finds nothing pending.
 *
 * It waits by asking again, never in a blocking `pg_advisory_lock` (#8259): that statement keeps a
 * snapshot open while it waits, and the holder's `CREATE INDEX CONCURRENTLY` waits for every older
 * snapshot in the database, so the two would deadlock.
 *
 * @param client - Open connection, outside a transaction (the lock lasts until released or the
 *   session ends).
 * @param opts - How long to wait, and what to call when waiting starts.
 * @throws CliError (exit 1) when `lockWaitSeconds` runs out first.
 */
export async function acquireMigrationLock(client: pg.Client, opts: MigrationLockOptions = {}): Promise<void> {
  if (await tryMigrationLock(client)) return;
  opts.onLockWait?.();
  const deadline = opts.lockWaitSeconds === undefined ? Infinity : Date.now() + opts.lockWaitSeconds * 1000;
  while (Date.now() < deadline) {
    await sleep(Math.min(LOCK_POLL_MS, Math.max(0, deadline - Date.now())));
    if (await tryMigrationLock(client)) return;
  }
  throw new CliError(
    `Another apiome-db migrate is running against this database (waited ${opts.lockWaitSeconds} s for it).`,
    {
      hint:
        "Let it finish and run again, or raise --lock-wait (leave it out to wait as long as it takes). " +
        "The session holding it: SELECT pid, application_name, backend_start FROM pg_locks l " +
        `JOIN pg_stat_activity USING (pid) WHERE l.locktype = 'advisory' AND l.objid = hashtext('${MIGRATION_LOCK_NAME}')::oid;`,
      exitCode: 1,
    },
  );
}

/**
 * Release the migration lock. A failure is ignored: the lock goes with the session anyway.
 *
 * @param client - The connection that took it.
 */
export async function releaseMigrationLock(client: pg.Client): Promise<void> {
  await client.query("SELECT pg_advisory_unlock(hashtext($1))", [MIGRATION_LOCK_NAME]).catch(() => undefined);
}

/**
 * Run `fn` holding the migration lock.
 *
 * @param client - Open connection, outside a transaction.
 * @param opts - Lock wait options.
 * @param fn - The work to do under the lock.
 * @returns What `fn` returns.
 */
export async function withMigrationLock<T>(
  client: pg.Client,
  opts: MigrationLockOptions,
  fn: () => Promise<T>,
): Promise<T> {
  await acquireMigrationLock(client, opts);
  try {
    return await fn();
  } finally {
    await releaseMigrationLock(client);
  }
}

// ──────────────────────────────── apply ─────────────────────────────────

/** Default `lock_timeout` for each script, in milliseconds (`--lock-timeout 5`). */
export const DEFAULT_LOCK_TIMEOUT_MS = 5000;

/** Default number of times a script (or statement) that hit `lock_timeout` is tried again. */
export const DEFAULT_LOCK_RETRIES = 3;

/** Default wait before the first retry; the n-th retry waits n times this. */
export const DEFAULT_RETRY_DELAY_MS = 2000;

export type ApplyOptions = MigrationLockOptions & {
  scriptsDir: string;
  dryRun?: boolean;
  /**
   * Version the database is already at when its history is missing (`--baseline`). Scripts up to
   * and including it are recorded without running; later ones run. Accepted only when the history
   * is empty and the `apiome` schema is populated.
   */
  baseline?: string;
  /**
   * `lock_timeout` for every script, in milliseconds (default {@link DEFAULT_LOCK_TIMEOUT_MS}; 0
   * waits for locks without limit). An `ALTER TABLE` that cannot get its lock in time gives up
   * instead of queueing all traffic on the table behind it.
   */
  lockTimeoutMs?: number;
  /** Retries of a script that hit `lock_timeout` (default {@link DEFAULT_LOCK_RETRIES}). */
  lockRetries?: number;
  /** Wait before the first retry, in milliseconds (default {@link DEFAULT_RETRY_DELAY_MS}). */
  retryDelayMs?: number;
  /** Called before each retry, with the script and the attempt about to start (2, 3, …). */
  onRetry?: (filename: string, attempt: number) => void;
};

export type ApplyResult = {
  applied: string[];
  skipped: string[];
  /** Scripts recorded as applied without running (`--baseline`). */
  baselined: string[];
  dryRun: boolean;
};

/** The lock_timeout / retry policy one run applies to every script. */
type LockPolicy = {
  lockTimeoutMs: number;
  lockRetries: number;
  retryDelayMs: number;
  onRetry?: (filename: string, attempt: number) => void;
};

async function nextInstalledRank(client: pg.Client): Promise<number> {
  const res = await client.query<{ max: number | null }>(
    `SELECT max(installed_rank) AS max FROM ${historyRef()}`,
  );
  return (res.rows[0]?.max ?? 0) + 1;
}

/**
 * Run `attempt` and try it again when it fails on `lock_timeout`, waiting a little longer each
 * time; any other error, or the last lock timeout, is thrown.
 *
 * @param policy - Retry count and delay.
 * @param filename - Script name, for `onRetry`.
 * @param attempt - One try; must leave no transaction open when it throws.
 */
async function withLockRetry(policy: LockPolicy, filename: string, attempt: () => Promise<void>): Promise<void> {
  for (let n = 1; ; n++) {
    try {
      await attempt();
      return;
    } catch (err) {
      if (!isLockTimeout(err) || n > policy.lockRetries) throw err;
      policy.onRetry?.(filename, n + 1);
      await sleep(policy.retryDelayMs * n);
    }
  }
}

/**
 * Apply one script in its own transaction, its history row included, retrying the whole script
 * when it hits `lock_timeout`. Session state the script set (`SET search_path`, …) is reset after
 * it, so the next script starts from the defaults on a fresh install and an upgrade alike.
 */
async function applyTransactionalFile(
  client: pg.Client,
  sql: string,
  filename: string,
  policy: LockPolicy,
): Promise<void> {
  const { version, description } = parseMigrationName(filename);
  const checksum = computeChecksum(sql);
  await withLockRetry(policy, filename, async () => {
    await client.query("BEGIN");
    try {
      await client.query(`SET LOCAL lock_timeout = ${policy.lockTimeoutMs}`);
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
      await client.query("ROLLBACK").catch(() => undefined);
      throw err;
    } finally {
      await client.query("RESET ALL");
    }
  });
}

/**
 * Apply a `-- apiome:no-transaction` script: each statement on its own, in autocommit, so `CREATE
 * INDEX CONCURRENTLY` can run. A history row with `success = false` is written first and turned to
 * `success = true` at the end; a run that stops half-way leaves it at false, the script stays
 * pending, and the next run starts it again from the top (reusing that row), which is why such a
 * script must be idempotent. A statement that hits `lock_timeout` runs the whole script again from
 * its first statement, so an index a cancelled `CREATE INDEX CONCURRENTLY` left INVALID is dropped
 * and built again rather than kept.
 */
async function applyNoTransactionFile(
  client: pg.Client,
  sql: string,
  filename: string,
  policy: LockPolicy,
): Promise<void> {
  const { version, description } = parseMigrationName(filename);
  const checksum = computeChecksum(sql);
  const statements = splitStatements(sql);

  const earlier = await client.query<{ installed_rank: number }>(
    `SELECT installed_rank FROM ${historyRef()} WHERE version = $1 AND NOT success
      ORDER BY installed_rank DESC LIMIT 1`,
    [version],
  );
  let rank = earlier.rows[0]?.installed_rank;
  if (rank === undefined) {
    rank = await nextInstalledRank(client);
    await client.query(
      `INSERT INTO ${historyRef()}
         (installed_rank, version, description, type, script, checksum,
          installed_by, execution_time, success)
       VALUES ($1, $2, $3, 'SQL', $4, $5, current_user, 0, false)`,
      [rank, version, description, filename, checksum],
    );
  }

  try {
    await client.query(`SET lock_timeout = ${policy.lockTimeoutMs}`);
    const startedAt = process.hrtime.bigint();
    // A lock timeout runs the whole script again from the top, not only the statement that hit
    // it: a `CREATE INDEX CONCURRENTLY` cancelled part-way leaves an INVALID index behind, which
    // a lone retry of `CREATE INDEX CONCURRENTLY IF NOT EXISTS` would keep. The script's
    // `DROP INDEX CONCURRENTLY IF EXISTS` before it (the convention test requires one) removes it.
    await withLockRetry(policy, filename, async () => {
      for (const statement of statements) await client.query(statement);
    });
    const executionMs = Number((process.hrtime.bigint() - startedAt) / 1_000_000n);
    await client.query(
      `UPDATE ${historyRef()}
          SET success = true, checksum = $2, execution_time = $3, installed_on = now()
        WHERE installed_rank = $1`,
      [rank, checksum, executionMs],
    );
  } finally {
    await client.query("RESET ALL");
  }
}

/** Apply one pending script, in a transaction or, when its header asks, statement by statement. */
async function applyOneFile(
  client: pg.Client,
  scriptsDir: string,
  filename: string,
  policy: LockPolicy,
): Promise<void> {
  const sql = await fs.readFile(path.join(scriptsDir, filename), "utf8");
  if (isNoTransactionScript(sql)) await applyNoTransactionFile(client, sql, filename, policy);
  else await applyTransactionalFile(client, sql, filename, policy);
}

/**
 * Check a lock policy number from the options.
 *
 * @throws CliError (exit 2) when it is negative or not a finite number.
 */
function nonNegative(value: number | undefined, fallback: number, label: string): number {
  const n = value ?? fallback;
  if (!Number.isFinite(n) || n < 0) {
    throw new CliError(`${label} must be a non-negative number (got ${String(value)}).`, { exitCode: 2 });
  }
  return n;
}

/**
 * Apply every pending migration.
 *
 * Outside a dry run the migration lock is taken first and the pending list computed under it, so
 * a second migrator waits and then finds the scripts applied instead of running them again.
 *
 * @param client - Open connection, outside a transaction.
 * @param opts - Scripts directory, dry run, baseline, lock and retry policy.
 * @returns The scripts applied, skipped and baselined.
 */
export async function applyPendingMigrations(
  client: pg.Client,
  opts: ApplyOptions,
): Promise<ApplyResult> {
  const policy: LockPolicy = {
    lockTimeoutMs: Math.round(nonNegative(opts.lockTimeoutMs, DEFAULT_LOCK_TIMEOUT_MS, "--lock-timeout")),
    lockRetries: Math.floor(nonNegative(opts.lockRetries, DEFAULT_LOCK_RETRIES, "--lock-retries")),
    retryDelayMs: nonNegative(opts.retryDelayMs, DEFAULT_RETRY_DELAY_MS, "retry delay"),
    onRetry: opts.onRetry,
  };
  if (opts.lockWaitSeconds !== undefined) nonNegative(opts.lockWaitSeconds, 0, "--lock-wait");
  if (opts.dryRun) return applyUnlocked(client, opts, policy);
  return withMigrationLock(client, opts, () => applyUnlocked(client, opts, policy));
}

/**
 * Stop when an index in the `apiome` schema is INVALID, unless a pending no-transaction script
 * drops and rebuilds it (what an interrupted run of that script leaves behind).
 *
 * @param client - Open connection.
 * @param scriptsDir - Directory holding the scripts.
 * @param pending - The scripts about to run.
 * @throws CliError (exit 1) naming each index and the statement that repairs it.
 */
async function checkInvalidIndexes(client: pg.Client, scriptsDir: string, pending: string[]): Promise<void> {
  const invalid = await findInvalidIndexes(client, APP_SCHEMA);
  if (invalid.length === 0) return;
  const rebuilt = new Set<string>();
  for (const file of pending) {
    const sql = await fs.readFile(path.join(scriptsDir, file), "utf8");
    for (const name of concurrentlyDroppedIndexes(sql)) rebuilt.add(name);
  }
  const unrepaired = invalid.filter((index) => !rebuilt.has(index.name));
  if (unrepaired.length > 0) throw invalidIndexError(unrepaired);
}

/** The body of {@link applyPendingMigrations}, run under the lock (or as a dry run). */
async function applyUnlocked(client: pg.Client, opts: ApplyOptions, policy: LockPolicy): Promise<ApplyResult> {
  const { scriptsDir, dryRun = false } = opts;
  const status = await getMigrationStatus(client, scriptsDir, { createTable: !dryRun });
  const { baselined, remaining } = await checkBaseline(client, status, opts.baseline);

  if (status.pending.length === 0) {
    return { applied: [], skipped: status.applied, baselined: [], dryRun };
  }
  await checkInvalidIndexes(client, scriptsDir, remaining);
  if (dryRun) {
    return { applied: remaining, skipped: status.applied, baselined, dryRun: true };
  }

  if (baselined.length > 0) await recordBaseline(client, scriptsDir, baselined);

  const applied: string[] = [];
  for (const filename of remaining) {
    try {
      await applyOneFile(client, scriptsDir, filename, policy);
      applied.push(filename);
    } catch (err) {
      throw applyError(filename, err, policy);
    }
  }
  return { applied, skipped: status.applied, baselined, dryRun };
}

/**
 * The error to report for a script that failed.
 *
 * @param filename - The script.
 * @param err - What it threw.
 * @param policy - The lock policy, for the lock timeout message.
 * @returns A CliError (exit 1) with a hint fitting the cause.
 */
function applyError(filename: string, err: unknown, policy: LockPolicy): CliError {
  const message = err instanceof Error ? err.message : String(err);
  const { version } = parseMigrationName(filename);
  if (isLockTimeout(err)) {
    return new CliError(
      `Failed applying migration ${filename}: it could not get its locks within ` +
        `${policy.lockTimeoutMs} ms, ${policy.lockRetries + 1} time(s): ${message}`,
      {
        hint:
          "A long query or open transaction holds a lock the script needs. Find it in " +
          "pg_stat_activity, let it finish, and run again; or raise --lock-timeout / --lock-retries.",
        exitCode: 1,
      },
    );
  }
  if (isUniqueViolation(err) && (err as { table?: string }).table === historyTable()) {
    return new CliError(`Failed applying migration ${filename}: another migrator recorded it first.`, {
      hint: "Its changes were rolled back. Run `apiome-db migrate status` to see what is applied.",
      exitCode: 1,
    });
  }
  return new CliError(`Failed applying migration ${filename}: ${message}`, {
    hint:
      "Fix the script or, if it was applied manually, record it:\n" +
      `  INSERT INTO ${historyRef()} (installed_rank, version, description, type, ` +
      `script, checksum, installed_by, execution_time, success)\n` +
      `  VALUES ((SELECT coalesce(max(installed_rank),0)+1 FROM ${historyRef()}), ` +
      `'${version}', '<desc>', 'SQL', '${filename}', 0, current_user, 0, true);`,
    exitCode: 1,
  });
}

// ──────────────────────────────── repair ────────────────────────────────

export type RepairResult = {
  /** Filenames whose recorded checksum was realigned to the current file. */
  realigned: string[];
  /** installed_rank values of failed (success=false) rows that were removed. */
  removedFailed: number[];
  /**
   * installed_rank values of second and later successful rows for one version that were removed
   * (left by two migrators running at once before the migration lock, #7777).
   */
  removedDuplicates: number[];
};

/**
 * Flyway-style repair: realign recorded checksums to the current migration files, remove any
 * failed (`success = false`) history rows so they can be retried, and keep only the first
 * successful row of each version. Runs under the migration lock, so never beside a migrate.
 *
 * @param client - Open connection, outside a transaction.
 * @param scriptsDir - Directory holding the scripts.
 * @returns What was realigned and removed.
 */
export async function repairHistory(
  client: pg.Client,
  scriptsDir: string,
): Promise<RepairResult> {
  return withMigrationLock(client, {}, async () => {
    // The unique index waits until the duplicates it would reject are gone.
    await ensureHistoryTable(client, { uniqueIndex: false });
    const applied = await fetchAppliedMigrations(client, { createTable: false });
    const files = await listMigrationFiles(scriptsDir);
    const fileByVersion = new Map<string, string>();
    for (const file of files) fileByVersion.set(parseMigrationName(file).version, file);

    const realigned: string[] = [];
    const removedFailed: number[] = [];
    const removedDuplicates: number[] = [];
    const seenVersions = new Set<string>();

    await client.query("BEGIN");
    try {
      for (const row of applied) {
        if (!row.success || (row.version !== null && seenVersions.has(row.version))) {
          await client.query(`DELETE FROM ${historyRef()} WHERE installed_rank = $1`, [
            row.installedRank,
          ]);
          (row.success ? removedDuplicates : removedFailed).push(row.installedRank);
          continue;
        }
        if (row.version === null) continue;
        seenVersions.add(row.version);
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
    await ensureHistoryTable(client);
    return { realigned, removedFailed, removedDuplicates };
  });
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
