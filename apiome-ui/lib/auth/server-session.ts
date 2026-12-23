/**
 * Server-side session reader (OLO-10.12 #5007; Better-Auth-only since the OLO-10.14 cutover #5009).
 *
 * The whole server — ~106 API route handlers plus the server components/actions that guard protected
 * routes — reads the current session through this one helper. It reads the Better Auth database session
 * (`auth.api.getSession`) and maps it onto the app contract (`session.user.user_id` /
 * `current_tenant_id` / 2FA markers) via `toAppSession` (`user_id` = `user.id`, `current_tenant_id`
 * derived from the validated last-active cookie, `twoFactorElevated` from enrollment). The mapping is
 * applied here rather than relying on the server `customSession` plugin so a direct
 * `auth.api.getSession()` call is shaped identically to the browser's `/get-session`.
 *
 * Before the cutover this dispatched by `AUTH_ENGINE` (NextAuth `getServerSession` vs Better Auth); the
 * NextAuth branch and the flag were removed with the rest of the parallel-run scaffolding in OLO-10.14.
 *
 * This is a plain server module (no `'use server'`): every caller is server-side (route handlers,
 * server components, other server modules), so exporting a normal async function — rather than a
 * server action — keeps API routes off server-action semantics while its existing callers are
 * unchanged.
 */

import type { AppSession } from './better-auth-session-shape';
import { requestMemo } from './request-memo';

/**
 * The session shape returned to callers — the app contract. Every consumer reads
 * `session.user.user_id` / `current_tenant_id` (and occasionally `email`/`name`).
 */
export type AuthSession = AppSession;

/**
 * Returns the current server session in the app-contract shape, or `null` when called outside an
 * authenticated request context (e.g. in unit tests with no mock, or when there is no active session).
 *
 * **Once per request (DBP-1.15, #7198).** The read is memoized for the request by
 * {@link requestMemo}, so the ~180 call sites a render or server action passes through share one
 * Better Auth lookup. The active tenant is not derived twice either: the `customSession` plugin
 * (`auth.ts`) has already derived and validated it on `result.user`, so it is handed to
 * `toAppSession` instead of running the membership query again.
 *
 * @returns The current session, or `null` when unauthenticated.
 */
export async function getAuthSession(): Promise<AuthSession | null> {
  return requestMemo('auth-session', '', readAuthSession);
}

/**
 * The un-memoized read behind {@link getAuthSession}.
 *
 * **Disabled and deleted accounts are signed out (RCU-1, #7805).** Disabling or deleting a user
 * removes their sessions, and session creation refuses such accounts, but a session made by any
 * other path, or still in Better Auth's signed cookie cache, must not keep working. So every read
 * checks `users.enabled` / `users.deleted_at` and answers `null` for an account that may not be used.
 *
 * **Overdue two-factor is marked (RCU-21, #7825).** The session carries `twoFactorOverdue`, so every
 * server-side gate can refuse a member past their workspace's two-factor deadline.
 *
 * @returns The current session, or `null` when unauthenticated or the account is disabled, deleted
 *   or missing.
 */
async function readAuthSession(): Promise<AuthSession | null> {
  const { headers } = await import('next/headers');
  const { auth } = await import('./auth');
  const { toAppSession } = await import('./better-auth-session-shape');
  const { isAccountUsable, readAccountState } = await import('./account-state');

  const result = await auth.api.getSession({ headers: await headers() });
  if (!result?.user) {
    return null;
  }
  const accountState = await readAccountState(result.user.id);
  if (!isAccountUsable(accountState)) {
    return null;
  }
  const user = result.user as typeof result.user & { user_id?: string; current_tenant_id?: string };
  // `user_id` is only present when `customSession` ran `augmentBetterAuthUser`, which also derived
  // the tenant (absent when the user has none). Without that marker, let `toAppSession` derive it.
  const session =
    typeof user.user_id === 'string'
      ? await toAppSession(result.user, result.session.expiresAt, { currentTenantId: user.current_tenant_id ?? null })
      : await toAppSession(result.user, result.session.expiresAt);
  return withTwoFactorOverdue(session, result.user.id, accountState?.twoFactorEnabled === true);
}

/**
 * Mark a session whose user is past a workspace's two-factor deadline (RCU-21, #7825).
 *
 * The answer comes from {@link isTwoFactorOverdue}, which fails closed: a lookup error marks the
 * session overdue, so the server-action guard and the BFF tenant-context helper refuse it. The page
 * guard (`TwoFactorRequirementGuard`) shows the enrolment screen, which needs only Better Auth's own
 * `/api/auth/two-factor/*` routes and sign-out — neither reads this flag.
 *
 * @param session The app session, or `null`.
 * @param userId The user's id.
 * @param twoFactorEnabled Whether the account row has two-factor on (skips the lookup).
 * @returns The session with `twoFactorOverdue` set, or `null` unchanged.
 */
async function withTwoFactorOverdue(
  session: AuthSession | null,
  userId: string,
  twoFactorEnabled: boolean
): Promise<AuthSession | null> {
  if (!session) return session;
  const { isTwoFactorOverdue } = await import('./two-factor-requirement');
  return { ...session, twoFactorOverdue: await isTwoFactorOverdue(userId, twoFactorEnabled) };
}
