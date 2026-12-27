/**
 * The start-up check of the database role (REL-8, #8096).
 *
 * Browse is public and only reads, so it should sign in as `apiome_browse_ro` (migration V510). Its
 * sessions are read-only whatever the role (`lib/db/db.ts`), but a role that can write is still one
 * injected `SET` away from writing, so `src/instrumentation.ts` calls {@link warnIfRoleCanWrite}
 * when a production server starts.
 */

import 'server-only';
import connectionPool from './db';

/** The role migration V510 creates for Browse. */
export const BROWSE_ROLE = 'apiome_browse_ro';

/** The signed-in role, and whether it may write to any table of the schema or create one there. */
export const ROLE_CAN_WRITE_SQL = `
  SELECT current_user AS role,
         r.rolsuper
         OR has_schema_privilege('apiome', 'CREATE')
         OR EXISTS (SELECT 1 FROM pg_catalog.pg_class c
                     WHERE c.relnamespace = 'apiome'::regnamespace
                       AND c.relkind IN ('r', 'p', 'v', 'f')
                       AND (has_table_privilege(c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE')
                            OR has_any_column_privilege(c.oid, 'INSERT, UPDATE'))) AS can_write
    FROM pg_catalog.pg_roles r
   WHERE r.rolname = current_user`;

/**
 * Log one warning when the database role Browse was given can write. Never throws: a database that
 * cannot answer yet is logged and must not keep the server from starting.
 */
export async function warnIfRoleCanWrite(): Promise<void> {
  try {
    const result = await connectionPool.query<{ role: string; can_write: boolean }>(ROLE_CAN_WRITE_SQL);
    const row = result.rows[0];
    if (!row?.can_write) return;
    console.warn(
      `[apiome-browse/db] The database role "${row.role}" can write. Browse only reads: ` +
        `point it at the role "${BROWSE_ROLE}" (see "The database role" in apiome-browse/README.md).`
    );
  } catch (err) {
    const message = (err as { message?: string } | null)?.message ?? String(err);
    console.error('[apiome-browse/db] could not check the database role:', message);
  }
}
