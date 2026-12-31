/**
 * Monitor site sign-in and sign-out (`POST` / `DELETE /api/monitor/auth`, OPS-1.26, #8383).
 *
 * The monitor site is one shared `MONITOR_PASSWORD`, built like the admin console's sign-in
 * (`src/app/api/admin/auth/route.ts`) and sharing nothing with it:
 * - with `MONITOR_PASSWORD` unset the site is off and both methods answer 404;
 * - guesses are throttled per client address **and** by a form-wide failure budget of its own
 *   ({@link MONITOR_GLOBAL_MAX_FAILURES});
 * - the password is compared in constant time;
 * - signing in needs no database: the cookie is signed, nothing is stored;
 * - sign-out puts the session on the sign-out list at once (memory, PostgreSQL, apiome-rest), so a
 *   copied `monitor_session` stops working, with or without PostgreSQL.
 *
 * These are the monitor site's only writes: every other monitor route reads.
 */
import { NextRequest, NextResponse } from 'next/server';
import { cookies } from 'next/headers';
import {
  MONITOR_GLOBAL_MAX_FAILURES,
  MONITOR_GLOBAL_RATE_LIMIT_KEY,
  checkLoginRateLimit,
  recordLoginFailure,
  recordLoginSuccess,
} from '@lib/auth/login-rate-limit';
import { resolveClientIp } from '@lib/auth/client-ip';
import { passwordMatches } from '@lib/auth/password-match';
import { monitorPassword } from '@lib/auth/monitor-config';
import {
  createMonitorSessionToken,
  revokeMonitorSessionToken,
  MONITOR_SESSION_COOKIE,
  MONITOR_SESSION_MAX_AGE_MS,
} from '@lib/auth/monitor-session';

/** The 404 sent while the monitor site is off. */
function siteOff(): NextResponse {
  return NextResponse.json({ error: 'Not found' }, { status: 404 });
}

/** Per-address rate-limit key for the monitor password form. */
function clientRateLimitKey(request: NextRequest): string {
  return `monitor:${resolveClientIp(request.headers)}`;
}

/**
 * Read the `password` field from the request body.
 *
 * @param request The sign-in request.
 * @returns The password string, or `null` when the body is not a JSON object with a string
 *   `password`.
 */
async function readPassword(request: NextRequest): Promise<string | null> {
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return null;
  }
  if (!body || typeof body !== 'object' || Array.isArray(body)) {
    return null;
  }
  const password = (body as { password?: unknown }).password;
  return typeof password === 'string' ? password : null;
}

/** The 429 sent while either the address or the form-wide budget is locked. */
function tooManyAttempts(retryAfterMs: number): NextResponse {
  return NextResponse.json(
    { error: 'Too many failed attempts. Try again later.' },
    { status: 429, headers: { 'Retry-After': String(Math.ceil(retryAfterMs / 1000)) } }
  );
}

/**
 * Sign in to the monitor site with `MONITOR_PASSWORD`.
 *
 * @param request JSON body `{ "password": string }`.
 * @returns 200 `{ success: true }` with the `monitor_session` cookie; 400 for a malformed body; 401
 *   for a wrong password; 404 while the site is off; 429 (with `Retry-After`) while throttled.
 */
export async function POST(request: NextRequest) {
  const expected = monitorPassword();
  if (!expected) {
    return siteOff();
  }
  try {
    const password = await readPassword(request);
    if (password === null) {
      return NextResponse.json({ error: 'Enter the monitor password.' }, { status: 400 });
    }

    // Brute-force protection: the form-wide budget first, then the caller's address.
    const rateLimitKey = clientRateLimitKey(request);
    const globalLimit = checkLoginRateLimit(
      MONITOR_GLOBAL_RATE_LIMIT_KEY,
      Date.now(),
      MONITOR_GLOBAL_MAX_FAILURES
    );
    if (globalLimit.blocked) {
      return tooManyAttempts(globalLimit.retryAfterMs);
    }
    const limit = checkLoginRateLimit(rateLimitKey);
    if (limit.blocked) {
      return tooManyAttempts(limit.retryAfterMs);
    }

    if (!passwordMatches(password, expected)) {
      recordLoginFailure(rateLimitKey);
      recordLoginFailure(MONITOR_GLOBAL_RATE_LIMIT_KEY, Date.now(), MONITOR_GLOBAL_MAX_FAILURES);
      return NextResponse.json({ error: 'Invalid password' }, { status: 401 });
    }

    // A success clears this address only: the form-wide budget keeps counting everyone else's.
    recordLoginSuccess(rateLimitKey);

    const token = createMonitorSessionToken();
    const cookieStore = await cookies();
    cookieStore.set(MONITOR_SESSION_COOKIE, token, {
      httpOnly: true,
      secure: process.env.NODE_ENV === 'production',
      sameSite: 'strict',
      maxAge: Math.floor(MONITOR_SESSION_MAX_AGE_MS / 1000), // 8 hours
      path: '/',
    });
    return NextResponse.json({ success: true });
  } catch (error) {
    console.error('Monitor sign-in error:', error);
    return NextResponse.json({ error: 'Authentication failed' }, { status: 500 });
  }
}

/**
 * Sign out of the monitor site: the session goes on the sign-out list, then the cookie is deleted.
 *
 * The list is kept in this process's memory first, so the session is refused from this moment on
 * even when PostgreSQL or apiome-rest cannot be reached; those copies are reported, not required.
 *
 * @returns 200 `{ success: true, database, rest }`; 404 while the site is off.
 */
export async function DELETE() {
  if (!monitorPassword()) {
    return siteOff();
  }
  const cookieStore = await cookies();
  const token = cookieStore.get(MONITOR_SESSION_COOKIE)?.value;
  cookieStore.delete(MONITOR_SESSION_COOKIE);

  const result = await revokeMonitorSessionToken(token);
  if (result.revoked && !(result.database && result.rest)) {
    console.warn('Monitor sign-out recorded in memory; not yet everywhere:', {
      database: result.database,
      rest: result.rest,
    });
  }
  return NextResponse.json({ success: true, database: result.database, rest: result.rest });
}
