/**
 * @jest-environment node
 *
 * Admin console sign-in and sign-out, `POST` / `DELETE /api/admin/auth` (RCU-8, #7812).
 *
 * Runs under the node environment: `next/server` needs the WHATWG `Request`/`Response` globals.
 *
 * Driven for real with only the cookie jar and the revocation table mocked, these pin the fixes:
 * - rotating `X-Forwarded-For` no longer buys unlimited guesses: the address is the right-most
 *   hop, and a form-wide budget caps failures from any number of addresses;
 * - a `null` or malformed body is a 400, not a 500;
 * - sign-out revokes the session, so a copied token is refused afterwards (signed-out guard);
 * - a wrong password never sets a cookie (signed-out stays signed out).
 */

import { beforeEach, describe, expect, jest, test } from '@jest/globals';

const mockJar = new Map<string, string>();
jest.mock('next/headers', () => ({
  cookies: jest.fn(async () => ({
    get: (name: string) => (mockJar.has(name) ? { value: mockJar.get(name) } : undefined),
    set: (name: string, value: string) => mockJar.set(name, value),
    delete: (name: string) => mockJar.delete(name),
  })),
}));

const mockRevoked = new Set<string>();
const mockRevokeFails = { value: false };
jest.mock('@lib/auth/admin-session-revocations', () => ({
  isAdminSessionRevoked: jest.fn(async (jti: string) => mockRevoked.has(jti)),
  revokeAdminSession: jest.fn(async (jti: string) => {
    if (mockRevokeFails.value) throw new Error('database unavailable');
    mockRevoked.add(jti);
  }),
}));

import { NextRequest } from 'next/server';
import { DELETE, POST } from '@/app/api/admin/auth/route';
import { verifyAdminSessionToken } from '@lib/auth/admin-session';
import {
  ADMIN_GLOBAL_MAX_FAILURES,
  LOGIN_MAX_ATTEMPTS,
  _resetLoginRateLimit,
} from '@lib/auth/login-rate-limit';

const PASSWORD = 'correct horse battery staple';
const PROXY_SEEN = '198.51.100.9';

/** A sign-in request; `forwardedFor` is the whole `X-Forwarded-For` header as it reaches the app. */
function signIn(body: unknown, forwardedFor = PROXY_SEEN): NextRequest {
  return new NextRequest('https://app.apiome.dev/api/admin/auth', {
    method: 'POST',
    headers: { 'content-type': 'application/json', 'x-forwarded-for': forwardedFor },
    body: typeof body === 'string' ? body : JSON.stringify(body),
  });
}

beforeEach(() => {
  process.env.ADMIN_PASSWORD = PASSWORD;
  process.env.ADMIN_SESSION_SECRET = 'route-test-session-secret';
  delete process.env.APIOME_TRUSTED_PROXY_HOPS;
  mockJar.clear();
  mockRevoked.clear();
  mockRevokeFails.value = false;
  _resetLoginRateLimit();
  jest.spyOn(console, 'error').mockImplementation(() => {});
});

describe('POST /api/admin/auth', () => {
  test('the right password sets a session that verifies', async () => {
    const res = await POST(signIn({ password: PASSWORD }));
    expect(res.status).toBe(200);
    expect(await verifyAdminSessionToken(mockJar.get('admin_session'))).toBe(true);
  });

  test('a wrong password is a 401 and sets no cookie', async () => {
    const res = await POST(signIn({ password: 'nope' }));
    expect(res.status).toBe(401);
    expect(mockJar.has('admin_session')).toBe(false);
  });

  test.each([
    ['null', 'null'],
    ['an array', '[]'],
    ['not JSON', '{oops'],
    ['no password', '{}'],
    ['a non-string password', '{"password": 12345}'],
  ])('a body that is %s is a 400, not a 500', async (_label, raw) => {
    const res = await POST(signIn(raw));
    expect(res.status).toBe(400);
  });

  test('a spoofed left-most X-Forwarded-For hop does not reset the per-address limit', async () => {
    for (let i = 0; i < LOGIN_MAX_ATTEMPTS; i += 1) {
      await POST(signIn({ password: 'guess' }, `10.0.0.${i}, ${PROXY_SEEN}`));
    }
    const res = await POST(signIn({ password: PASSWORD }, `10.9.9.9, ${PROXY_SEEN}`));
    expect(res.status).toBe(429);
    expect(res.headers.get('Retry-After')).toBeTruthy();
  });

  test('rotating addresses cannot get past the form-wide failure budget', async () => {
    // Each guess comes from a different address, as a client rotating a header the proxy
    // forwards untouched (or a botnet) would send. No per-address key ever reaches its limit.
    for (let i = 0; i < ADMIN_GLOBAL_MAX_FAILURES; i += 1) {
      const res = await POST(signIn({ password: `guess-${i}` }, `203.0.113.${i}`));
      expect(res.status).toBe(401);
    }
    const blocked = await POST(signIn({ password: 'one more' }, '192.0.2.200'));
    expect(blocked.status).toBe(429);
    // The budget also holds the right password back until it clears.
    const operator = await POST(signIn({ password: PASSWORD }, '192.0.2.201'));
    expect(operator.status).toBe(429);
  });

  test('a successful sign-in does not reset the form-wide budget', async () => {
    for (let i = 0; i < ADMIN_GLOBAL_MAX_FAILURES - 1; i += 1) {
      await POST(signIn({ password: `guess-${i}` }, `203.0.113.${i}`));
    }
    expect((await POST(signIn({ password: PASSWORD }, '192.0.2.10'))).status).toBe(200);
    // One more failure anywhere locks the form: the success above did not refill the budget.
    await POST(signIn({ password: 'guess-last' }, '192.0.2.11'));
    expect((await POST(signIn({ password: 'again' }, '192.0.2.12'))).status).toBe(429);
  });

  test('a missing ADMIN_PASSWORD is a 500 and sets no cookie', async () => {
    delete process.env.ADMIN_PASSWORD;
    const res = await POST(signIn({ password: PASSWORD }));
    expect(res.status).toBe(500);
    expect(mockJar.has('admin_session')).toBe(false);
  });
});

describe('DELETE /api/admin/auth', () => {
  test('sign-out revokes the session: a copy of the cookie is refused afterwards', async () => {
    await POST(signIn({ password: PASSWORD }));
    const copied = mockJar.get('admin_session');
    expect(await verifyAdminSessionToken(copied)).toBe(true);

    const res = await DELETE();

    expect(res.status).toBe(200);
    expect(mockJar.has('admin_session')).toBe(false);
    expect(await verifyAdminSessionToken(copied)).toBe(false);
  });

  test('another session survives one sign-out', async () => {
    await POST(signIn({ password: PASSWORD }));
    const first = mockJar.get('admin_session');
    await POST(signIn({ password: PASSWORD }));
    const second = mockJar.get('admin_session');
    await DELETE();
    expect(await verifyAdminSessionToken(first)).toBe(true);
    expect(await verifyAdminSessionToken(second)).toBe(false);
  });

  test('signing out with no session is still a 200', async () => {
    expect((await DELETE()).status).toBe(200);
  });

  test('a failed revocation is reported, and the cookie is still deleted', async () => {
    await POST(signIn({ password: PASSWORD }));
    mockRevokeFails.value = true;
    const res = await DELETE();
    expect(res.status).toBe(500);
    expect(mockJar.has('admin_session')).toBe(false);
  });
});
