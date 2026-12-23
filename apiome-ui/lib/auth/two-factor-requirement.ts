/**
 * Read what a user owes under their workspaces' two-factor policies (TFA-1.3, #5657).
 *
 * Server-only, and **not** a `'use server'` module: it takes a user id, so callers must have read
 * it from the signed session first (`FirstTenantOnboardingGuard`'s pattern).
 *
 * **Enforcement fails closed (RCU-21, #7825).** The session read (`server-session.ts`) asks
 * {@link isTwoFactorOverdue} on every request and puts the answer on the session as
 * `twoFactorOverdue`; the server-action guard (`action-guard.ts`) and the BFF tenant-context helper
 * (`primitives-api-proxy.ts`) refuse such a session, and apiome-rest refuses its bearer in tenant
 * authorization. A lookup that fails counts as overdue there, so a database error never lets an
 * overdue member through.
 */

import { getTwoFactorRequirementRows } from '../db/two-factor-requirement';
import { summarizeTwoFactorRequirement, type TwoFactorRequirement, type TwoFactorRequirementRow } from '../two-factor-policy';
import { requestMemo } from './request-memo';

/**
 * The user's requiring workspaces, read at most once per request.
 *
 * @param userId - The signed-in user's id.
 * @returns The rows; rejects when the database cannot be read (a failure is not memoized).
 */
function readRequirementRows(userId: string): Promise<TwoFactorRequirementRow[]> {
  return requestMemo('two-factor-requirement', userId, () => getTwoFactorRequirementRows(userId));
}

/**
 * The user's requirement, earliest deadline first.
 *
 * @param userId - The signed-in user's id.
 * @param now - The current time (injectable for tests).
 * @returns The requirement; throws when the database cannot be read (each caller decides how to
 *   fail — enforcement fails closed, the grace reminder fails open).
 */
export async function readTwoFactorRequirement(
  userId: string,
  now: Date = new Date()
): Promise<TwoFactorRequirement> {
  return summarizeTwoFactorRequirement(await readRequirementRows(userId), now);
}

/**
 * Whether the user is past a workspace's two-factor deadline — the enforcement question.
 *
 * Fails **closed**: a lookup error answers `true`, so the caller is refused rather than let through.
 * A user who has two-factor on owes nothing, so `twoFactorEnabled: true` answers `false` without
 * a database read.
 *
 * @param userId - The signed-in user's id.
 * @param twoFactorEnabled - Whether the account already has two-factor on (from the session).
 * @param now - The current time (injectable for tests).
 * @returns `true` when overdue or when the requirement could not be read.
 */
export async function isTwoFactorOverdue(
  userId: string,
  twoFactorEnabled: boolean,
  now: Date = new Date()
): Promise<boolean> {
  if (twoFactorEnabled) return false;
  try {
    return (await readTwoFactorRequirement(userId, now)).overdue;
  } catch (error) {
    console.error(
      '[auth] two-factor requirement lookup failed; refusing the session:',
      error instanceof Error ? error.message : 'unknown'
    );
    return true;
  }
}
