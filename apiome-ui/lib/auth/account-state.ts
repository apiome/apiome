/**
 * Whether an account may still be used: enabled and not deleted.
 *
 * Shared by the session-creation guard (`account-state-guard.ts`) and the per-request session read
 * (`server-session.ts`), so a disabled or deleted account is refused both when a session is made and
 * every time one is used (RCU-1, #7805). It imports nothing from Better Auth, so the per-request read
 * can load it without pulling in the auth server.
 */

// The pool is a CommonJS module, loaded the way the rest of lib/ loads it.
// eslint-disable-next-line @typescript-eslint/no-require-imports
const connectionPool = require('../db/db');

/** What the guards need to know about an account. */
export interface AccountState {
  enabled: boolean;
  deleted: boolean;
  /**
   * Whether the account has two-factor on, read fresh from the row (not the session's cookie
   * cache), so the two-factor requirement check can skip its own read for an enrolled user
   * (RCU-21, #7825). Absent reads as off.
   */
  twoFactorEnabled?: boolean;
}

/**
 * Read an account's state.
 *
 * @param userId The user's id.
 * @returns The state, or null when no user has the id.
 */
export async function readAccountState(userId: string): Promise<AccountState | null> {
  const result = await connectionPool.query(
    'SELECT enabled, deleted_at, "twoFactorEnabled" FROM apiome.users WHERE id = $1',
    [userId]
  );
  if (!result?.rowCount) return null;
  const row = result.rows[0];
  return {
    enabled: Boolean(row.enabled),
    deleted: row.deleted_at != null,
    twoFactorEnabled: row.twoFactorEnabled === true,
  };
}

/**
 * Whether a state read by {@link readAccountState} lets the account sign in or keep a session.
 *
 * @param state The account's state, or null when the user does not exist.
 * @returns true only for an existing, enabled, not-deleted account.
 */
export function isAccountUsable(state: AccountState | null): boolean {
  return Boolean(state && state.enabled && !state.deleted);
}
