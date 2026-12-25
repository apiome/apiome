/**
 * Which workspaces a reader's data may come from (RCU-35, #7839).
 *
 * Home, the launcher's counts and the project pin / view / time helpers read across every workspace
 * the reader is in. They share this one subquery, so they cannot drift apart on who is "in":
 *
 * - an **active** member (`tenant_users.status = 'active'`) — a suspended member has lost access, and
 *   a pending invitee does not have it yet;
 * - or a tenant administrator (`tenant_administrators`), who may have no member row;
 * - and only of a **live** workspace: neither soft-deleted nor disabled in the admin console.
 *
 * The guards in `../auth/action-guard.ts` ask about one workspace at a time and also let a pending
 * invitee in, because apiome-rest does; the live-workspace rule is the same.
 *
 * Not a `'use server'` module: it exports a plain function that builds trusted SQL.
 */

/** The placeholders that may name the reader; a closed list, so no caller input reaches the SQL. */
export type ReaderParameter = '$1' | '$1::uuid' | '$2::uuid';

/**
 * The reader's workspaces, as a parenthesised subquery of ids for `tenant_id IN …`.
 *
 * @param reader The placeholder bound to the reader's user id.
 * @returns The subquery; it selects one column, `id`, one row per workspace.
 */
export function memberTenantsSql(reader: ReaderParameter = '$1'): string {
  return `(SELECT mt.id FROM apiome.tenants mt
      WHERE mt.deleted_at IS NULL AND mt.enabled
        AND mt.id IN (
          SELECT tenant_id FROM apiome.tenant_users WHERE user_id = ${reader} AND status = 'active'
          UNION ALL
          SELECT tenant_id FROM apiome.tenant_administrators WHERE user_id = ${reader}))`;
}
