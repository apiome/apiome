/**
 * Helpers for tests that need a database of their own (RDB-26, #7795).
 *
 * The schema tests share one database, migrated to the current head by CI's `schema` job and
 * named by `APIOME_DB_SCHEMA_TEST_URL`; they run inside transactions that are rolled back. Tests
 * that commit (migrate, seed, repair, clean, restore) must not touch it, so they create a scratch
 * database on the same server, use it, and drop it.
 *
 * The CLI is run from source (`node --import tsx src/cli.ts`, the package's `dev` script), so the
 * tests exercise the entry point operators run without depending on a fresh `dist/` build.
 */

import { spawn } from "node:child_process";
import crypto from "node:crypto";
import path from "node:path";
import { fileURLToPath } from "node:url";

import pg from "pg";

/** The package root (`apiome-db/`). */
export const PACKAGE_ROOT = path.resolve(fileURLToPath(new URL("../..", import.meta.url)));

/** `APIOME_DB_SCHEMA_TEST_URL`, trimmed; empty when the schema tests are not configured. */
export const SCHEMA_TEST_URL = process.env.APIOME_DB_SCHEMA_TEST_URL?.trim() ?? "";

/**
 * The same server as `baseUrl`, another database.
 *
 * @param baseUrl - a `postgresql://` connection URL.
 * @param database - the database name to put in its path.
 * @returns the rewritten URL.
 */
export function urlForDatabase(baseUrl: string, database: string): string {
  const url = new URL(baseUrl);
  url.pathname = `/${encodeURIComponent(database)}`;
  return url.toString();
}

/** A database created for one test file. */
export type ScratchDatabase = {
  /** Its name (`apiome_<label>_<random>`). */
  name: string;
  /** A connection URL for it. */
  url: string;
  /** Drop it (terminating any connection left open). Safe to call twice. */
  drop: () => Promise<void>;
};

/**
 * Run one statement on the server's maintenance connection (the schema test database itself:
 * `CREATE DATABASE` / `DROP DATABASE` cannot run inside a transaction, and connect anywhere).
 *
 * @param baseUrl - `APIOME_DB_SCHEMA_TEST_URL`.
 * @param sql - the statement.
 */
async function onServer(baseUrl: string, sql: string): Promise<void> {
  const client = new pg.Client({ connectionString: baseUrl });
  await client.connect();
  try {
    await client.query(sql);
  } finally {
    await client.end();
  }
}

/**
 * Create an empty database on the server `baseUrl` points at. The connecting role needs
 * CREATEDB (the CI container's `postgres` superuser has it).
 *
 * @param baseUrl - `APIOME_DB_SCHEMA_TEST_URL`.
 * @param label - a lowercase word naming the test (part of the database name).
 * @returns the database and a `drop()` to call in `afterAll`.
 */
export async function createScratchDatabase(baseUrl: string, label: string): Promise<ScratchDatabase> {
  if (!/^[a-z][a-z0-9_]{0,30}$/.test(label)) throw new Error(`invalid scratch database label "${label}"`);
  const name = `apiome_${label}_${crypto.randomBytes(4).toString("hex")}`;
  await onServer(baseUrl, `CREATE DATABASE "${name}"`);
  let dropped = false;
  return {
    name,
    url: urlForDatabase(baseUrl, name),
    drop: async () => {
      if (dropped) return;
      dropped = true;
      await onServer(baseUrl, `DROP DATABASE IF EXISTS "${name}" WITH (FORCE)`);
    },
  };
}

/**
 * Open a connection, run `fn`, close the connection.
 *
 * @param url - connection URL.
 * @param fn - work to do with the client.
 * @returns what `fn` returns.
 */
export async function withDatabase<T>(url: string, fn: (client: pg.Client) => Promise<T>): Promise<T> {
  const client = new pg.Client({ connectionString: url });
  await client.connect();
  try {
    return await fn(client);
  } finally {
    await client.end();
  }
}

/** How a CLI run ended. */
export type CliRun = { code: number; stdout: string; stderr: string };

/**
 * Environment variables that would point the CLI somewhere other than the arguments say (a
 * developer's shell often exports them). They are removed before every run.
 */
const CONNECTION_ENV = [
  "APIOME_DB_URL",
  "DATABASE_URL",
  "POSTGRES_HOST",
  "POSTGRES_PORT",
  "POSTGRES_USER",
  "POSTGRES_PASSWORD",
  "POSTGRES_DB",
  "APIOME_BACKUP_DIR",
  "APIOME_BACKUP_OFFSITE_DIR",
  "APIOME_BACKUP_KEY",
  "APIOME_DB_SEED_DIR",
  "FLYWAY_CLEAN_DISABLED",
  "NODE_ENV",
];

/**
 * Run `apiome-db <args>` from source and collect its output. Never throws on a non-zero exit:
 * tests assert on `code`.
 *
 * @param args - the arguments after `apiome-db`.
 * @param env - extra environment (applied after the connection variables are removed).
 * @returns the exit code and the captured stdout / stderr.
 */
export function runCli(args: string[], env: NodeJS.ProcessEnv = {}): Promise<CliRun> {
  const childEnv: NodeJS.ProcessEnv = { ...process.env };
  for (const name of CONNECTION_ENV) delete childEnv[name];
  Object.assign(childEnv, env);
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, ["--import", "tsx", "src/cli.ts", ...args], {
      cwd: PACKAGE_ROOT,
      env: childEnv,
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk: Buffer) => (stdout += chunk.toString("utf8")));
    child.stderr.on("data", (chunk: Buffer) => (stderr += chunk.toString("utf8")));
    child.on("error", reject);
    child.on("close", (code) => resolve({ code: code ?? 1, stdout, stderr }));
  });
}

/**
 * Run `apiome-db --json <args>`, require exit 0 and parse the JSON it prints.
 *
 * @param args - the arguments after `apiome-db --json`.
 * @param env - extra environment.
 * @returns the parsed output.
 * @throws Error carrying stderr when the command fails.
 */
export async function runCliJson<T>(args: string[], env: NodeJS.ProcessEnv = {}): Promise<T> {
  const run = await runCli(["--json", ...args], env);
  if (run.code !== 0) {
    throw new Error(`apiome-db ${args.join(" ")} exited ${run.code}:\n${run.stderr}${run.stdout}`);
  }
  return JSON.parse(run.stdout) as T;
}
