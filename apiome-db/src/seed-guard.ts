/**
 * Guards for `apiome-db seed` (RDB-5 / #7774).
 *
 * `seed` installs published credentials (the dev profile) or bulk-rewrites rows with triggers off
 * (the scale profile), so it must only ever run against a database that holds nothing but seed
 * data. `NODE_ENV` is the one signal an operator shell rarely sets, so the guards look at the
 * target itself:
 *
 *   - {@link describeTarget}       — `host:port/database`, shown in the confirmation prompt.
 *   - {@link assertDevSeedTarget}  — the dev profile refuses a database with any user that is
 *                                    neither a fixture user nor created by the migrations.
 *   - {@link assertScaleSeedTarget} — the scale profile refuses a database with any tenant that is
 *                                    neither `scale-…` nor created by the migrations.
 *
 * Both checks can be waived with {@link SCRATCH_DATABASE_FLAG} ("I know this is a scratch
 * database"): the bundled Compose database and CI databases are scratch by definition.
 */

import type pg from "pg";

import { CliError } from "./errors.js";

/** CLI flag that waives the "database holds other data" checks. */
export const SCRATCH_DATABASE_FLAG = "--i-know-this-is-a-scratch-database";

/** Ids of the users `seed/dev/` creates (`001_user.sql`, `007_multitenant.sql`). */
export const SEED_USER_IDS: readonly string[] = [
  "00000000-0000-4000-8000-000000000001",
  "00000000-0000-4000-8000-000000000010",
];

/**
 * The users the first migration (V001) creates in every database: an administrator and five test
 * users (`test1@user.com` … `test5@user.com`). They are not data an operator has to protect.
 */
export const MIGRATION_USER_EMAILS: readonly string[] = [
  "admin@apiome.app",
  ...[1, 2, 3, 4, 5].map((n) => `test${n}@user.com`),
];

/** The tenant the first migration (V001) creates in every database. */
export const MIGRATION_TENANT_SLUG = "apiome";

/** Slug prefix of every tenant the scale profile creates. */
export const SCALE_TENANT_SLUG_PREFIX = "scale-";

/**
 * SQL selecting the ids of the projects the scale profile owns: those of its `scale-…` tenants.
 * The scale profile's bulk UPDATE and public-catalog refresh are limited to these ids, so they can
 * never touch another tenant's rows.
 */
export const SCALE_PROJECT_IDS_SQL = `(
  SELECT p.id FROM apiome.projects p
    JOIN apiome.tenants t ON t.id = p.tenant_id
   WHERE t.slug LIKE '${SCALE_TENANT_SLUG_PREFIX}%')`;

/**
 * Where the client is connected, for a prompt: `host:port/database` (`localhost` for a socket).
 *
 * @param client - a connected (or about-to-connect) client.
 */
export function describeTarget(client: Pick<pg.Client, "host" | "port" | "database">): string {
  return `${client.host || "localhost"}:${client.port}/${client.database}`;
}

/**
 * Refuse the dev profile on a database with real users.
 *
 * @param client - a connection to the target database.
 * @param target - `describeTarget` of that database, for the message.
 * @throws CliError listing how many other users there are, when there are any.
 */
export async function assertDevSeedTarget(client: Pick<pg.Client, "query">, target: string): Promise<void> {
  const res = await client.query<{ others: string }>(
    `SELECT count(*)::text AS others FROM apiome.users
      WHERE id <> ALL($1::uuid[]) AND lower(email) <> ALL($2::text[])`,
    [SEED_USER_IDS, MIGRATION_USER_EMAILS],
  );
  const others = Number(res.rows[0]?.others ?? "0");
  if (others > 0) {
    throw new CliError(
      `Refusing to load dev seed data into ${target}: it has ${others} user(s) that are not seed fixtures.`,
      {
        exitCode: 2,
        hint:
          "The dev seed installs ada@example.com with a published password and an API key with every scope. " +
          `If this is a scratch database, pass ${SCRATCH_DATABASE_FLAG}.`,
      },
    );
  }
}

/**
 * Refuse the scale profile on a database with real tenants.
 *
 * @param client - a connection to the target database.
 * @param target - `describeTarget` of that database, for the message.
 * @throws CliError when a tenant other than `scale-…` or the migration's own exists.
 */
export async function assertScaleSeedTarget(client: Pick<pg.Client, "query">, target: string): Promise<void> {
  const res = await client.query<{ others: string }>(
    `SELECT count(*)::text AS others FROM apiome.tenants
      WHERE slug NOT LIKE $1 AND slug <> $2`,
    [`${SCALE_TENANT_SLUG_PREFIX}%`, MIGRATION_TENANT_SLUG],
  );
  const others = Number(res.rows[0]?.others ?? "0");
  if (others > 0) {
    throw new CliError(
      `Refusing to build the scale database in ${target}: it has ${others} tenant(s) that are not scale-… tenants.`,
      {
        exitCode: 2,
        hint:
          "The scale profile inserts millions of rows and rewrites revisions with triggers off. " +
          `If this is a scratch database, pass ${SCRATCH_DATABASE_FLAG}.`,
      },
    );
  }
}
