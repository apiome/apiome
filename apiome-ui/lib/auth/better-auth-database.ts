/**
 * The database option Better Auth is given (#8251).
 *
 * Handed a bare `pg` pool, Better Auth 1.7 runs an enterprise SSO sign-in (user, account and session)
 * in one Postgres transaction. Apiome's hooks (`sso-resolution.ts`) read and write those same rows
 * through the pool, on another connection, where rows of an open transaction do not exist yet: every
 * first SSO sign-in would be refused, and the throwaway password would never be cleared.
 *
 * So transactions stay off, as they were in 1.6. The hooks are written for that: a refused sign-in
 * removes the user row it added. Better Auth's own atomic steps (using up a code, counting attempts)
 * open their own transaction and are not affected.
 */

import { PostgresDialect } from 'kysely';
import type { Pool } from 'pg';

/**
 * Wrap the shared pool for Better Auth.
 *
 * @param pool The app's Postgres pool.
 * @returns The `database` option: Postgres through `pool`, each statement committed on its own.
 */
export function betterAuthDatabase(pool: Pool) {
  return { dialect: new PostgresDialect({ pool }), type: 'postgres' as const, transaction: false };
}
