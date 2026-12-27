/**
 * Direct PostgreSQL access for the admin CLI. No REST involved — the operator supplies DB
 * credentials and we talk to the `apiome` schema straight over a connection. All table references
 * are schema-qualified (`apiome.*`) to match `apiome-rest`.
 */

import pg from "pg";

import { CliError } from "./errors.js";
import { isUuid, normalizeEmail } from "./util.js";

export type ConnectionOptions = {
  databaseUrl?: string;
  host?: string;
  port?: string;
  user?: string;
  password?: string;
  database?: string;
};

export function buildPgConfig(opts: ConnectionOptions): pg.ClientConfig {
  const url = opts.databaseUrl ?? process.env.APIOME_DB_URL ?? process.env.DATABASE_URL;
  if (url && url.trim() !== "") {
    return { connectionString: url.trim() };
  }
  const passwordRaw = opts.password ?? process.env.POSTGRES_PASSWORD;
  return {
    host: opts.host ?? process.env.POSTGRES_HOST ?? "localhost",
    port: Number(opts.port ?? process.env.POSTGRES_PORT ?? "5432"),
    user: opts.user ?? process.env.POSTGRES_USER ?? "postgres",
    password: passwordRaw === undefined || passwordRaw === "" ? undefined : passwordRaw,
    database: opts.database ?? process.env.POSTGRES_DB ?? "apiome",
  };
}

/** Human-readable target (no secrets) for status output / errors. */
export function describeConnection(opts: ConnectionOptions): string {
  const url = opts.databaseUrl ?? process.env.APIOME_DB_URL ?? process.env.DATABASE_URL;
  if (url && url.trim() !== "") {
    try {
      const u = new URL(url.trim());
      return `${u.hostname}:${u.port || "5432"}/${u.pathname.replace(/^\//, "") || "apiome"}`;
    } catch {
      return "(database url)";
    }
  }
  const cfg = buildPgConfig(opts);
  return `${String(cfg.host)}:${String(cfg.port)}/${String(cfg.database)} (user ${String(cfg.user)})`;
}

/** Open a connection, run `fn`, always close. Connection failures surface as friendly CliErrors. */
export async function withClient<T>(
  opts: ConnectionOptions,
  fn: (client: pg.Client) => Promise<T>,
): Promise<T> {
  const client = new pg.Client(buildPgConfig(opts));
  try {
    await client.connect();
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    throw new CliError(`Could not connect to the database (${describeConnection(opts)}): ${message}`, {
      hint: "Set APIOME_DB_URL / POSTGRES_* env vars or pass --database-url (or --host/--user/...).",
      exitCode: 2,
    });
  }
  try {
    return await fn(client);
  } finally {
    await client.end();
  }
}

/**
 * Run `fn` inside one transaction on `client`: `BEGIN`, then `COMMIT` when `fn` resolves or
 * `ROLLBACK` when it throws (the original error is rethrown; a failed rollback is ignored).
 *
 * @param client - an open connection with no transaction in progress.
 * @param fn - the work to do; every statement it runs on `client` is part of the transaction.
 * @returns what `fn` returns.
 */
export async function withTransaction<T>(
  client: pg.Client,
  fn: (client: pg.Client) => Promise<T>,
): Promise<T> {
  await client.query("BEGIN");
  try {
    const result = await fn(client);
    await client.query("COMMIT");
    return result;
  } catch (err) {
    await client.query("ROLLBACK").catch(() => undefined);
    throw err;
  }
}

/**
 * Run `fn` inside a savepoint of the open transaction, so that a statement that fails and is handled
 * (a fallback for an older schema) does not abort the whole transaction.
 *
 * @param tx - a connection with a transaction in progress.
 * @param fn - the work to do.
 * @returns what `fn` returns; its error is rethrown after rolling back to the savepoint.
 */
export async function withSavepoint<T>(tx: pg.Client, fn: () => Promise<T>): Promise<T> {
  await tx.query("SAVEPOINT apiome_cli");
  try {
    const result = await fn();
    await tx.query("RELEASE SAVEPOINT apiome_cli");
    return result;
  } catch (err) {
    await tx.query("ROLLBACK TO SAVEPOINT apiome_cli");
    throw err;
  }
}

export type TenantRow = { id: string; slug: string; name: string };
export type UserRow = { id: string; email: string; name: string };

/** Resolve a tenant by UUID or slug (active rows only). */
export async function resolveTenant(client: pg.Client, ref: string): Promise<TenantRow> {
  const value = ref.trim();
  const query = isUuid(value)
    ? "SELECT id, slug, name FROM apiome.tenants WHERE id = $1 AND deleted_at IS NULL"
    : "SELECT id, slug, name FROM apiome.tenants WHERE slug = $1 AND deleted_at IS NULL";
  const res = await client.query<TenantRow>(query, [value]);
  const row = res.rows[0];
  if (!row) throw new CliError(`Tenant not found: ${ref}`);
  return row;
}

/**
 * Resolve a soft-deleted tenant by UUID or slug, for its permanent deletion.
 *
 * @param client - an open connection.
 * @param ref - the tenant's id or slug. A deleted tenant keeps its slug.
 * @returns the tenant.
 * @throws CliError when there is no such tenant, or it is not deleted.
 */
export async function resolveDeletedTenant(client: pg.Client, ref: string): Promise<TenantRow> {
  const value = ref.trim();
  const res = await client.query<TenantRow & { deleted: boolean }>(
    `SELECT id, slug, name, deleted_at IS NOT NULL AS deleted
       FROM apiome.tenants WHERE ${isUuid(value) ? "id" : "slug"} = $1`,
    [value],
  );
  const row = res.rows[0];
  if (!row) throw new CliError(`Tenant not found: ${ref}`);
  if (!row.deleted) {
    throw new CliError(`Tenant ${row.slug} is not deleted, so it cannot be deleted permanently.`, {
      hint: `Run \`apiome-db tenants delete ${row.slug}\` first. It can then be restored until it is purged.`,
    });
  }
  return { id: row.id, slug: row.slug, name: row.name };
}

/** Resolve a user by UUID or email (active rows only). Email lookups are case-insensitive. */
export async function resolveUser(client: pg.Client, ref: string): Promise<UserRow> {
  const value = ref.trim();
  const query = isUuid(value)
    ? "SELECT id, email, name FROM apiome.users WHERE id = $1 AND deleted_at IS NULL"
    : "SELECT id, email, name FROM apiome.users WHERE lower(email) = $1 AND deleted_at IS NULL";
  const param = isUuid(value) ? value : normalizeEmail(value);
  const res = await client.query<UserRow>(query, [param]);
  const row = res.rows[0];
  if (!row) throw new CliError(`User not found: ${ref}`);
  return row;
}

/** Postgres unique-violation SQLSTATE. */
export function isUniqueViolation(err: unknown): boolean {
  return typeof err === "object" && err !== null && (err as { code?: string }).code === "23505";
}

/** Postgres undefined-column SQLSTATE (used for created_by_user_id back-compat). */
export function isUndefinedColumn(err: unknown): boolean {
  return typeof err === "object" && err !== null && (err as { code?: string }).code === "42703";
}
