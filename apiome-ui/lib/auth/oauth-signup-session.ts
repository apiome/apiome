/**
 * Binds a pending provider sign-up to the browser that started it (RCU-24, #7828).
 *
 * A first sign-in with a provider ends on `/signup/oauth?token=<pending id>`. On its own that id is a
 * one-hour bearer: whoever sees the link (a shared screen, a proxy log, a forwarded address) could
 * finish the sign-up and get the account. So the provider callback also sets a signed HttpOnly cookie
 * naming the same id, and the page and both of its actions answer only when the two agree.
 *
 * Everything fails closed: a malformed token, a missing or forged cookie, or an unset signing secret
 * reads as "no such sign-up", which is also what an expired one is.
 */

import { constantTimeEqual, makeSignature } from 'better-auth/crypto';

import { getOauthSignupPendingById, type OauthSignupPendingRow } from '../db/oauth-signup';
import { resolveBetterAuthSecret } from './better-auth-session';

/** Cookie naming the pending sign-up this browser started. */
export const OAUTH_SIGNUP_COOKIE = 'oauth_signup_session';

/** Cookie lifetime in seconds: as long as the pending sign-up itself (`oauth_signup_pending`). */
export const OAUTH_SIGNUP_COOKIE_MAX_AGE = 60 * 60;

/** Where the resolution engine sends a new provider identity (`resolveOAuthSignIn`). */
const OAUTH_SIGNUP_PATH = '/signup/oauth?';

/**
 * Set the binding cookie on a provider callback's response, when it leads to the sign-up page.
 *
 * @param response The callback's response, already redirected to `redirect`.
 * @param redirect The path the resolution engine chose, or `null` when it chose none.
 * @returns The response, with the cookie added for a sign-up; otherwise unchanged.
 */
export async function bindOauthSignupToBrowser(response: Response, redirect: string | null): Promise<Response> {
  if (!redirect?.startsWith(OAUTH_SIGNUP_PATH)) return response;
  const pendingId = new URLSearchParams(redirect.slice(OAUTH_SIGNUP_PATH.length)).get('token');
  const secret = resolveBetterAuthSecret();
  if (!pendingId || !secret) return response;

  const value = encodeURIComponent(`${pendingId}.${await makeSignature(pendingId, secret)}`);
  const secure = process.env.NODE_ENV === 'production' ? '; Secure' : '';
  const headers = new Headers(response.headers);
  headers.append(
    'Set-Cookie',
    `${OAUTH_SIGNUP_COOKIE}=${value}; Path=/; Max-Age=${OAUTH_SIGNUP_COOKIE_MAX_AGE}; HttpOnly; SameSite=Lax${secure}`
  );
  return new Response(response.body, { status: response.status, statusText: response.statusText, headers });
}

/**
 * Read the pending sign-up a token names, if this browser started it.
 *
 * @param token The `token` of the sign-up link. Untrusted.
 * @returns The live pending sign-up; `null` for a malformed, unknown or expired token, or one that
 *   another browser started.
 */
export async function getOwnOauthSignup(token: string): Promise<OauthSignupPendingRow | null> {
  const secret = resolveBetterAuthSecret();
  if (typeof token !== 'string' || !token || !secret) return null;
  const { cookies } = await import('next/headers');
  const cookie = (await cookies()).get(OAUTH_SIGNUP_COOKIE)?.value;
  if (!cookie || !constantTimeEqual(cookie, `${token}.${await makeSignature(token, secret)}`)) return null;
  return getOauthSignupPendingById(token);
}

/** Drop the binding cookie once the sign-up is complete. Only callable from a server action. */
export async function clearOauthSignupCookie(): Promise<void> {
  const { cookies } = await import('next/headers');
  (await cookies()).delete(OAUTH_SIGNUP_COOKIE);
}
