/**
 * Admin console sign-in and sign-out (`POST` / `DELETE /api/admin/auth`).
 *
 * The admin plane is one shared `ADMIN_PASSWORD`. Hardening (RCU-8, #7812):
 * - guesses are throttled per client address (the right-most trusted `X-Forwarded-For` hop, see
 *   `lib/auth/client-ip.ts`) **and** by a form-wide failure budget that no number of addresses
 *   can get around ({@link ADMIN_GLOBAL_MAX_FAILURES});
 * - the password is compared in constant time over SHA-256 digests;
 * - a body that is not a JSON object with a string `password` is a 400, not a 500;
 * - sign-out revokes the session's `jti` server-side, so a copied `admin_session` (also accepted by
 *   apiome-rest as `X-Admin-Session`) stops working at once.
 */
import { createHash, timingSafeEqual } from 'crypto';
import { NextRequest, NextResponse } from 'next/server';
import { cookies } from 'next/headers';
import {
  ADMIN_GLOBAL_MAX_FAILURES,
  ADMIN_GLOBAL_RATE_LIMIT_KEY,
  checkLoginRateLimit,
  recordLoginFailure,
  recordLoginSuccess,
} from '@lib/auth/login-rate-limit';
import { resolveClientIp } from '@lib/auth/client-ip';
import {
  createAdminSessionToken,
  revokeAdminSessionToken,
  ADMIN_SESSION_MAX_AGE_MS,
} from '@lib/auth/admin-session';

/** Name of the cookie that carries the signed admin session. */
const ADMIN_SESSION_COOKIE = 'admin_session';

/** Per-address rate-limit key for the admin password form. */
function clientRateLimitKey(request: NextRequest): string {
  return `admin:${resolveClientIp(request.headers)}`;
}

/**
 * Compare a submitted password with the configured one in constant time.
 *
 * Both sides are hashed first, so the comparison runs over equal-length digests and neither the
 * time taken nor an early length check reveals how much of the password matched.
 *
 * @param submitted The password from the request body.
 * @param expected The configured `ADMIN_PASSWORD`.
 * @returns Whether the two strings are equal.
 */
function adminPasswordMatches(submitted: string, expected: string): boolean {
  const a = createHash('sha256').update(submitted, 'utf8').digest();
  const b = createHash('sha256').update(expected, 'utf8').digest();
  return timingSafeEqual(a, b);
}

/**
 * Read the `password` field from the request body.
 *
 * @param request The sign-in request.
 * @returns The password string, or `null` when the body is not JSON, not an object (e.g. `null`),
 *   or has no string `password`.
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
 * Sign in to the admin console with `ADMIN_PASSWORD`.
 *
 * @param request JSON body `{ "password": string }`.
 * @returns 200 `{ success: true }` with the `admin_session` cookie; 400 for a malformed body; 401 for
 *   a wrong password; 429 (with `Retry-After`) while throttled; 500 when no password is configured.
 */
export async function POST(request: NextRequest) {
  try {
    const adminPassword = process.env.ADMIN_PASSWORD;
    if (!adminPassword) {
      return NextResponse.json({ error: 'Admin password not configured' }, { status: 500 });
    }

    const password = await readPassword(request);
    if (password === null) {
      return NextResponse.json({ error: 'Enter the admin password.' }, { status: 400 });
    }

    // Brute-force protection: the form-wide budget first, then the caller's address.
    const rateLimitKey = clientRateLimitKey(request);
    const globalLimit = checkLoginRateLimit(
      ADMIN_GLOBAL_RATE_LIMIT_KEY,
      Date.now(),
      ADMIN_GLOBAL_MAX_FAILURES
    );
    if (globalLimit.blocked) {
      return tooManyAttempts(globalLimit.retryAfterMs);
    }
    const limit = checkLoginRateLimit(rateLimitKey);
    if (limit.blocked) {
      return tooManyAttempts(limit.retryAfterMs);
    }

    if (!adminPasswordMatches(password, adminPassword)) {
      recordLoginFailure(rateLimitKey);
      recordLoginFailure(ADMIN_GLOBAL_RATE_LIMIT_KEY, Date.now(), ADMIN_GLOBAL_MAX_FAILURES);
      return NextResponse.json({ error: 'Invalid password' }, { status: 401 });
    }

    // A success clears this address only: the form-wide budget keeps counting the failures from
    // everyone else, so one correct sign-in cannot buy an attacker a fresh set of guesses.
    recordLoginSuccess(rateLimitKey);

    // Signed, expiring session token (HMAC-SHA256) with a revocable jti; a forged cookie is rejected
    // by isAdminAuthenticated(). See lib/auth/admin-session.ts.
    const token = createAdminSessionToken();
    const cookieStore = await cookies();
    cookieStore.set(ADMIN_SESSION_COOKIE, token, {
      httpOnly: true,
      secure: process.env.NODE_ENV === 'production',
      sameSite: 'strict',
      maxAge: Math.floor(ADMIN_SESSION_MAX_AGE_MS / 1000), // 8 hours
      path: '/',
    });

    return NextResponse.json({ success: true });
  } catch (error) {
    console.error('Admin auth error:', error);
    return NextResponse.json({ error: 'Authentication failed' }, { status: 500 });
  }
}

/**
 * Sign out of the admin console: revoke the session server-side, then delete the cookie.
 *
 * @returns 200 `{ success: true }`; 500 when the revocation could not be written (the cookie is
 *   still deleted, but a copy of the token would stay valid, so the caller is told).
 */
export async function DELETE() {
  const cookieStore = await cookies();
  const token = cookieStore.get(ADMIN_SESSION_COOKIE)?.value;
  cookieStore.delete(ADMIN_SESSION_COOKIE);

  try {
    await revokeAdminSessionToken(token);
  } catch (error) {
    console.error('Admin sign-out could not revoke the session:', error);
    return NextResponse.json(
      { error: 'Signed out here, but the session could not be revoked.' },
      { status: 500 }
    );
  }

  return NextResponse.json({ success: true });
}
