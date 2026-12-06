/**
 * Refuse a provider-callback session for anyone but the user the engine admitted (#7823).
 *
 * On a provider callback (`/oauth2/callback/<id>`) the account-resolution engine decides which user
 * signs in, inside the provider's `getUserInfo` (`better-auth-oauth-providers.ts`), and records that
 * user on the request scope. Better Auth then finds or links a user of its own and creates the
 * session. The two must agree: Better Auth re-resolving the user by the provider's e-mail was an
 * account takeover through link-first providers. This guard runs as
 * `databaseHooks.session.create.before` and throws when the session about to be created belongs to
 * a different user — or when no user was admitted at all — so a disagreement can never become a
 * session, whatever Better Auth's own lookup did.
 *
 * Enterprise SSO callbacks are not provider callbacks here: their engine runs in the SSO database
 * hooks (`sso-resolution.ts`), which carry the same check. Every other path (password sign-in,
 * one-time codes) is untouched.
 */

import { APIError } from 'better-auth/api';

import { AUTH_ERROR_CODES, loginErrorRedirect } from './account-resolution';
import { OAUTH2_CALLBACK_PREFIX, SOCIAL_CALLBACK_PREFIX } from './better-auth-account-resolution';
import { getOauthResolvedUserId, setOauthRedirectOverride } from './better-auth-oauth-providers';

/** The part of Better Auth's endpoint context the guard reads. */
export interface OAuthSessionHookContext {
  path?: unknown;
}

/**
 * Whether a request path is a provider (generic OAuth or social) callback.
 *
 * @param path The Better Auth request path (`ctx.path`).
 * @returns True for `/oauth2/callback/<id>` and `/callback/<id>`.
 */
export function isProviderCallbackPath(path: unknown): boolean {
  return (
    typeof path === 'string' &&
    (path.startsWith(OAUTH2_CALLBACK_PREFIX) || path.startsWith(SOCIAL_CALLBACK_PREFIX))
  );
}

/**
 * `databaseHooks.session.create.before`: on a provider callback, admit only the engine's user.
 *
 * @param session The session Better Auth is about to create (`userId` is read).
 * @param ctx The endpoint context; a missing context or a non-callback path is admitted untouched.
 * @param resolvedUserId The user the engine admitted for this request (injectable for tests;
 *   defaults to the request scope's value).
 * @returns undefined to admit. A refusal publishes the `sign-in-failed` login redirect and throws a
 *   `FORBIDDEN` APIError.
 */
export async function oauthSessionCreateBefore(
  session: Record<string, unknown>,
  ctx: OAuthSessionHookContext | null | undefined,
  resolvedUserId: string | null = getOauthResolvedUserId()
): Promise<undefined> {
  if (!ctx || !isProviderCallbackPath(ctx.path)) return undefined;
  const userId = typeof session?.userId === 'string' ? session.userId : null;
  if (userId && resolvedUserId && userId === resolvedUserId) return undefined;

  console.error(
    '[oauthSessionGuard] refused a provider-callback session for a user the engine did not admit'
  );
  const code = AUTH_ERROR_CODES.SIGN_IN_FAILED;
  setOauthRedirectOverride(loginErrorRedirect(code));
  throw new APIError('FORBIDDEN', { code, message: code });
}
