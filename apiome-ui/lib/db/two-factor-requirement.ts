/**
 * The database read behind two-factor enforcement (TFA-1.3, #5657; columns V316).
 *
 * Deliberately **not** a `'use server'` module: it takes a user id the caller has already read
 * from the signed session, so it must never become a client-callable server action. It is reached
 * through `lib/auth/two-factor-requirement.ts` (the session read, the route guard and the grace notice).
 *
 * The deadline expression is apiome-rest's `DUE_AT_SQL` (`app/two_factor_policy.py`): the later of
 * the requirement being turned on and the member joining, plus the grace days.
 */

import type { TwoFactorRequirementRow } from '../two-factor-policy';
import { MAX_UNPAGED_ROWS } from './list-bounds';

// `lib/db/db` is a CommonJS module (`module.exports = pool`), like every other lib/db consumer.
// eslint-disable-next-line @typescript-eslint/no-require-imports
const connectionPool = require('./db');

/**
 * The member's deadline, over `apiome.tenants tn` and a membership `tu` (`tenant_id`, `created_at`).
 * Spelled exactly as apiome-rest's `DUE_AT_SQL`, which `tests/two-factor-policy-lib.test.ts` pins.
 */
export const TWO_FACTOR_DUE_AT_SQL =
  'GREATEST(tn.two_factor_required_since, tu.created_at) + make_interval(days => tn.two_factor_grace_days)';

/**
 * The user's memberships the requirement applies to, one row per workspace: an active
 * `tenant_users` row, or a `tenant_administrators` row (RCU-21, #7825 — an administrator without a
 * member row is asked to comply too). When both exist, the earlier join date counts, which gives
 * the earlier deadline. `$1` is the user id.
 */
const REQUIRING_MEMBERSHIPS_SQL = `
  SELECT memberships.tenant_id, MIN(memberships.created_at) AS created_at
    FROM (SELECT mu.tenant_id, mu.created_at FROM apiome.tenant_users mu
           WHERE mu.user_id = $1 AND mu.status = 'active'
          UNION ALL
          SELECT ma.tenant_id, ma.created_at FROM apiome.tenant_administrators ma
           WHERE ma.user_id = $1) memberships
   GROUP BY memberships.tenant_id`;

/**
 * The workspaces that require two-factor of a user who has not turned it on.
 *
 * Only active memberships and administrator seats in live, enabled workspaces count: a pending
 * invitation or a suspended member is not asked to comply, and a user with two-factor on gets no
 * rows at all.
 *
 * A safety bound, not a page (DBP-1.13, #7196): at most `MAX_UNPAGED_ROWS` (1,000) workspaces
 * are read, earliest deadline first — so the deadline that matters is always among them.
 *
 * @param userId - The signed-in user's `apiome.users.id`.
 * @returns One row per requiring workspace, earliest deadline first.
 * @throws When the database cannot be read; callers decide how to fail (enforcement fails closed).
 */
export async function getTwoFactorRequirementRows(userId: string): Promise<TwoFactorRequirementRow[]> {
  const result = await connectionPool.query(
    `SELECT tn.name AS tenant_name, ${TWO_FACTOR_DUE_AT_SQL} AS due_at
       FROM (${REQUIRING_MEMBERSHIPS_SQL}) tu
       JOIN apiome.tenants tn ON tn.id = tu.tenant_id
       JOIN apiome.users u ON u.id = $1
      WHERE tn.deleted_at IS NULL
        AND tn.enabled
        AND tn.require_two_factor
        AND tn.two_factor_required_since IS NOT NULL
        AND u.deleted_at IS NULL
        AND NOT COALESCE(u."twoFactorEnabled", false)
      ORDER BY due_at ASC
      LIMIT $2`,
    [userId, MAX_UNPAGED_ROWS]
  );
  return (result.rows as Array<{ tenant_name: string; due_at: Date | string }>).map((row) => ({
    tenantName: row.tenant_name,
    dueAt: new Date(row.due_at).toISOString(),
  }));
}
