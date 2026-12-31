/**
 * The monitor site's session (OPS-1.26, #8383).
 *
 * Built like the admin console's (`admin-session.ts`) and sharing nothing with it: a signed
 * `monitor_session` cookie (HMAC-SHA256, 8 hours, subject `monitor`), signed with
 * `MONITOR_SESSION_SECRET` or a key derived from `MONITOR_PASSWORD` (`monitor-config.ts`). An admin
 * token is refused here (other subject, other key), and a monitor token is refused by the admin
 * console for the same reasons.
 *
 * Sign-out puts the token's `jti` on the sign-out list (`monitor-session-revocations.ts`), which is
 * kept in memory and in PostgreSQL, so checking a session and signing in both work with PostgreSQL
 * stopped. Sign-out also tells apiome-rest (`DELETE /v1/monitor/session`), which keeps a copy of the
 * list in its own memory, so a copied cookie sent there is refused too.
 *
 * Server-only.
 */
import { resolveMonitorSigningKey } from './monitor-config';
import { MONITOR_SESSION_COOKIE_NAME } from './monitor-read-only';
import { isMonitorSessionRevoked, revokeMonitorSession } from './monitor-session-revocations';
import {
  mintSignedSessionToken,
  readSignedSessionClaims,
  type SignedSessionClaims,
  type SignedSessionKind,
} from './signed-session-token';
import { REST_API_BASE_URL } from '../rest-auth';

/** Name of the cookie that carries the monitor session. */
export const MONITOR_SESSION_COOKIE = MONITOR_SESSION_COOKIE_NAME;

/** Header that carries the monitor session to apiome-rest. */
export const MONITOR_SESSION_HEADER = 'X-Monitor-Session';

/** Session lifetime: 8 hours, as the admin console's. */
export const MONITOR_SESSION_MAX_AGE_MS = 8 * 60 * 60 * 1000;

/** The monitor session's kind. apiome-rest checks the same subject and version. */
export const MONITOR_SESSION_KIND: SignedSessionKind = {
  subject: 'monitor',
  version: 1,
  maxAgeMs: MONITOR_SESSION_MAX_AGE_MS,
};

/** How long telling apiome-rest about a sign-out may take. */
const REST_SIGN_OUT_TIMEOUT_MS = 5_000;

/**
 * Mint a monitor session token.
 *
 * @param now Current time, epoch ms (injectable for tests).
 * @returns The signed token.
 * @throws When the monitor site is off (`MONITOR_PASSWORD` unset): no key, no session.
 */
export function createMonitorSessionToken(now: number = Date.now()): string {
  const key = resolveMonitorSigningKey();
  if (!key) {
    throw new Error('Cannot create a monitor session: MONITOR_PASSWORD is not set.');
  }
  return mintSignedSessionToken(MONITOR_SESSION_KIND, key, now);
}

/**
 * Check a monitor token's signature, shape and expiry, without the sign-out list.
 *
 * @param token The raw cookie value, or `undefined`/`null` when absent.
 * @param now Current time, epoch ms (injectable for tests).
 * @returns Its claims, or `null` when it is absent, forged, expired, not a monitor token, or the
 *   site is off.
 */
export function readMonitorSessionClaims(
  token: string | undefined | null,
  now: number = Date.now()
): SignedSessionClaims | null {
  return readSignedSessionClaims(MONITOR_SESSION_KIND, resolveMonitorSigningKey(), token, now);
}

/**
 * Verify a monitor session: signature, shape and expiry, then the sign-out list.
 *
 * @param token The raw cookie value, or `undefined`/`null` when absent.
 * @param now Current time, epoch ms (injectable for tests).
 * @returns `true` only for a valid, unexpired monitor token that was not signed out. Works with
 *   PostgreSQL stopped (see `monitor-session-revocations.ts`).
 */
export async function verifyMonitorSessionToken(
  token: string | undefined | null,
  now: number = Date.now()
): Promise<boolean> {
  const claims = readMonitorSessionClaims(token, now);
  if (!claims) {
    return false;
  }
  try {
    return !(await isMonitorSessionRevoked(claims.jti, claims.iat, now));
  } catch (error) {
    console.error('Monitor sign-out list could not be read; refusing the session:', error);
    return false;
  }
}

/**
 * Tell apiome-rest that a monitor session signed out, so its copy of the list has it at once.
 *
 * @param token The token being signed out.
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns `true` when apiome-rest answered 2xx; `false` otherwise (never throws).
 */
export async function signOutMonitorSessionAtRest(
  token: string,
  fetchImpl: typeof fetch = fetch
): Promise<boolean> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REST_SIGN_OUT_TIMEOUT_MS);
  try {
    const response = await fetchImpl(`${REST_API_BASE_URL}/monitor/session`, {
      method: 'DELETE',
      cache: 'no-store',
      headers: { [MONITOR_SESSION_HEADER]: token },
      signal: controller.signal,
    });
    return response.ok;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

/** Where a sign-out was recorded. */
export interface MonitorSignOutResult {
  /** Whether the token was a live monitor session (`false`: nothing to sign out). */
  revoked: boolean;
  /** Whether PostgreSQL has the entry (`false`: memory only, written when PostgreSQL answers). */
  database: boolean;
  /** Whether apiome-rest acknowledged it. */
  rest: boolean;
}

/**
 * Sign a monitor session out: on this process's list at once, in PostgreSQL, and at apiome-rest.
 *
 * @param token The raw cookie value being signed out.
 * @param now Current time, epoch ms (injectable for tests).
 * @param fetchImpl Fetch implementation for the apiome-rest call (injectable for tests).
 * @returns Where it was recorded. Never throws.
 */
export async function revokeMonitorSessionToken(
  token: string | undefined | null,
  now: number = Date.now(),
  fetchImpl: typeof fetch = fetch
): Promise<MonitorSignOutResult> {
  const claims = readMonitorSessionClaims(token, now);
  if (!claims || !token) {
    return { revoked: false, database: false, rest: false };
  }
  const database = await revokeMonitorSession(claims.jti, claims.exp, now);
  const rest = await signOutMonitorSessionAtRest(token, fetchImpl);
  return { revoked: true, database, rest };
}
