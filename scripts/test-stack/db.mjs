#!/usr/bin/env node
/**
 * Scratch-database helper for `scripts/test-stack.sh` (REL-6, #8088).
 *
 * Without Docker the test stack runs on a PostgreSQL the caller names (APIOME_TEST_STACK_PG_URL). It
 * must never touch a database it did not create, so every database it creates carries a marker in
 * its comment (`COMMENT ON DATABASE … IS 'apiome-test-stack:<name>'`), and it only reuses or drops a
 * database that carries that exact marker.
 *
 * Usage (every command prints one line and exits 0 on success):
 *
 *   node db.mjs create <admin-url> <database> <marker>   creates it, or reuses one with the marker
 *   node db.mjs drop   <admin-url> <database> <marker>   drops it when it carries the marker
 *   node db.mjs url    <admin-url> <database>            prints the URL of <database> on that server
 *   node db.mjs ping   <url>                             connects once
 *
 * Exit codes: 0 done, 1 refused or failed (the message says why), 2 bad usage.
 *
 * `pg` is resolved from the apiome-db workspace, which `scripts/test-stack.sh` installs first.
 */

import { realpathSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const requireFromDb = createRequire(path.join(here, "..", "..", "apiome-db", "package.json"));

/** A PostgreSQL identifier the stack may create: lower-case letters, digits and `_`, 63 at most. */
export const DATABASE_NAME = /^[a-z_][a-z0-9_]{0,62}$/;

/**
 * Check a database name before it reaches SQL.
 *
 * @param {string} name The database name.
 * @returns {string} The name, unchanged.
 * @throws {Error} When the name is not a plain lower-case identifier.
 */
export function checkDatabaseName(name) {
  if (!DATABASE_NAME.test(name ?? "")) {
    throw new Error(
      `"${name}" is not a usable database name: use lower-case letters, digits and _ (63 at most).`,
    );
  }
  return name;
}

/**
 * The URL of another database on the same server: the admin URL with its path replaced.
 *
 * @param {string} adminUrl A `postgresql://` URL of the server (any database the user can reach).
 * @param {string} database The database to point at.
 * @returns {string} The same URL, naming `database`.
 * @throws {Error} When `adminUrl` is not a postgres URL.
 */
export function databaseUrl(adminUrl, database) {
  let url;
  try {
    url = new URL(adminUrl);
  } catch {
    throw new Error("APIOME_TEST_STACK_PG_URL is not a URL: expected postgresql://USER@HOST:PORT/DATABASE");
  }
  if (url.protocol !== "postgresql:" && url.protocol !== "postgres:") {
    throw new Error("APIOME_TEST_STACK_PG_URL must start with postgresql://");
  }
  url.pathname = `/${checkDatabaseName(database)}`;
  return url.toString();
}

/**
 * Run `fn` with a connected client, and always close it.
 *
 * @template T
 * @param {string} url Connection URL.
 * @param {(client: import("pg").Client) => Promise<T>} fn Work to do.
 * @returns {Promise<T>} What `fn` returns.
 */
async function withClient(url, fn) {
  const { Client } = requireFromDb("pg");
  const client = new Client({ connectionString: url, connectionTimeoutMillis: 10000 });
  await client.connect();
  try {
    return await fn(client);
  } finally {
    await client.end();
  }
}

/**
 * The comment on a database, or `undefined` when no such database exists.
 *
 * @param {import("pg").Client} client Connected to any database on the server.
 * @param {string} database Database name.
 * @returns {Promise<string | null | undefined>} The comment (`null` when it has none).
 */
async function databaseComment(client, database) {
  const { rows } = await client.query(
    "SELECT shobj_description(oid, 'pg_database') AS comment FROM pg_database WHERE datname = $1",
    [database],
  );
  return rows.length === 0 ? undefined : rows[0].comment;
}

/** Quote an identifier already checked by {@link checkDatabaseName}. */
const ident = (name) => `"${checkDatabaseName(name)}"`;

/** Quote a string literal. */
const literal = (text) => `'${String(text).replace(/'/g, "''")}'`;

/**
 * Create the scratch database, or reuse it when an earlier `up` created it.
 *
 * @param {string} adminUrl Server URL.
 * @param {string} database Database to create.
 * @param {string} marker The comment that marks it as this stack's.
 * @returns {Promise<string>} What happened, for the log.
 * @throws {Error} When the database exists without the marker.
 */
export async function createDatabase(adminUrl, database, marker) {
  checkDatabaseName(database);
  return withClient(adminUrl, async (client) => {
    const comment = await databaseComment(client, database);
    if (comment === marker) return `reusing database ${database} (created by an earlier up)`;
    if (comment !== undefined) {
      throw new Error(
        `database ${database} already exists and the test stack did not create it: ` +
          "it will not touch it. Choose another name with APIOME_TEST_STACK_DB_NAME.",
      );
    }
    await client.query(`CREATE DATABASE ${ident(database)}`);
    await client.query(`COMMENT ON DATABASE ${ident(database)} IS ${literal(marker)}`);
    return `created database ${database}`;
  });
}

/**
 * Drop the scratch database when it carries the marker; leave anything else alone.
 *
 * @param {string} adminUrl Server URL.
 * @param {string} database Database to drop.
 * @param {string} marker The comment that marks it as this stack's.
 * @returns {Promise<string>} What happened, for the log.
 * @throws {Error} When the database exists without the marker.
 */
export async function dropDatabase(adminUrl, database, marker) {
  checkDatabaseName(database);
  return withClient(adminUrl, async (client) => {
    const comment = await databaseComment(client, database);
    if (comment === undefined) return `database ${database} is already gone`;
    if (comment !== marker) {
      throw new Error(`database ${database} was not created by the test stack: it was left alone.`);
    }
    // WITH (FORCE) ends the sessions a stopped process may have left (PostgreSQL 13+).
    await client.query(`DROP DATABASE ${ident(database)} WITH (FORCE)`);
    return `dropped database ${database}`;
  });
}

/**
 * Command-line entry point.
 *
 * @param {string[]} argv Arguments after the script name.
 * @returns {Promise<number>} The exit code.
 */
export async function main(argv) {
  const [command, ...args] = argv;
  try {
    switch (command) {
      case "create":
        if (args.length !== 3) break;
        console.log(await createDatabase(args[0], args[1], args[2]));
        return 0;
      case "drop":
        if (args.length !== 3) break;
        console.log(await dropDatabase(args[0], args[1], args[2]));
        return 0;
      case "url":
        if (args.length !== 2) break;
        console.log(databaseUrl(args[0], args[1]));
        return 0;
      case "ping":
        if (args.length !== 1) break;
        await withClient(args[0], (client) => client.query("SELECT 1"));
        console.log("reachable");
        return 0;
      default:
        break;
    }
  } catch (err) {
    console.error(`test-stack: ${err instanceof Error ? err.message : String(err)}`);
    return 1;
  }
  console.error("usage: db.mjs create|drop <admin-url> <database> <marker> | url <admin-url> <database> | ping <url>");
  return 2;
}

// Node gives `import.meta.url` with links resolved, so the script's path is resolved the same way:
// started through a linked directory it otherwise did nothing and still exited 0.
if (process.argv[1] && realpathSync(path.resolve(process.argv[1])) === realpathSync(fileURLToPath(import.meta.url))) {
  process.exitCode = await main(process.argv.slice(2));
}
