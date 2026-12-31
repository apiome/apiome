/**
 * @jest-environment node
 *
 * Monitor site sign-in and sign-out, `POST` / `DELETE /api/monitor/auth` (OPS-1.26, #8383).
 *
 * Driven for real with the cookie jar, PostgreSQL (`lib/db/db`) and `fetch` (apiome-rest) mocked:
 * - the right password opens the site; a wrong one is a 401 and sets no cookie;
 * - with MONITOR_PASSWORD unset both methods are a 404, and ADMIN_PASSWORD does not sign in;
 * - wrong guesses lock the form per address and for everyone;
 * - with PostgreSQL stopped a new sign-in works and a signed-out cookie is still refused;
 * - an admin session cookie is not a monitor session; a monitor cookie opens no admin route.
 */

import { afterEach, beforeEach, describe, expect, jest, test } from '@jest/globals';

const mockJar = new Map<string, string>();
jest.mock('next/headers', () => ({
  cookies: jest.fn(async () => ({
    get: (name: string) => (mockJar.has(name) ? { value: mockJar.get(name) } : undefined),
    set: (name: string, value: string) => mockJar.set(name, value),
    delete: (name: string) => mockJar.delete(name),
  })),
}));

const mockDb = { down: false };
jest.mock('@lib/db/db', () => ({
  query: jest.fn(async () => {
    if (mockDb.down) throw new Error('connect ECONNREFUSED');
    return { rows: [] };
  }),
}));

jest.mock('@lib/auth/admin-session-revocations', () => ({
  isAdminSessionRevoked: jest.fn(async () => false),
  revokeAdminSession: jest.fn(async () => undefined),
}));

import { NextRequest } from 'next/server';
import { DELETE, POST } from '@/app/api/monitor/auth/route';
import { requireAdminSession } from '@/app/api/admin/signup-policy/admin-session-gate';
import { isAdminAuthenticated } from '@/app/utils/adminAuth';
import { isMonitorAuthenticated } from '@/app/utils/monitorAuth';
import { verifyMonitorSessionToken } from '@lib/auth/monitor-session';
import { createAdminSessionToken } from '@lib/auth/admin-session';
import { resetMonitorRevocationsForTests } from '@lib/auth/monitor-session-revocations';
import {
  LOGIN_MAX_ATTEMPTS,
  MONITOR_GLOBAL_MAX_FAILURES,
  _resetLoginRateLimit,
} from '@lib/auth/login-rate-limit';

const PASSWORD = 'monitor horse battery staple';
const ADMIN_PASSWORD = 'admin horse battery staple';
const ORIGINAL_ENV = { ...process.env };
const originalFetch = global.fetch;

/** A sign-in request from `forwardedFor`. */
function signIn(body: unknown, forwardedFor = '198.51.100.9'): NextRequest {
  return new NextRequest('https://app.apiome.dev/api/monitor/auth', {
    method: 'POST',
    headers: { 'content-type': 'application/json', 'x-forwarded-for': forwardedFor },
    body: typeof body === 'string' ? body : JSON.stringify(body),
  });
}

beforeEach(() => {
  process.env = { ...ORIGINAL_ENV };
  process.env.MONITOR_PASSWORD = PASSWORD;
  process.env.MONITOR_SESSION_SECRET = 'route-test-monitor-secret';
  process.env.ADMIN_PASSWORD = ADMIN_PASSWORD;
  process.env.ADMIN_SESSION_SECRET = 'route-test-admin-secret';
  delete process.env.APIOME_TRUSTED_PROXY_HOPS;
  mockJar.clear();
  mockDb.down = false;
  resetMonitorRevocationsForTests(0);
  _resetLoginRateLimit();
  global.fetch = jest.fn(async () => new Response('{}', { status: 200 })) as unknown as typeof fetch;
  jest.spyOn(console, 'error').mockImplementation(() => {});
  jest.spyOn(console, 'warn').mockImplementation(() => {});
});

afterEach(() => {
  process.env = { ...ORIGINAL_ENV };
  global.fetch = originalFetch;
  jest.restoreAllMocks();
});

describe('POST /api/monitor/auth', () => {
  test('the right password sets a monitor session that opens the site', async () => {
    const res = await POST(signIn({ password: PASSWORD }));
    expect(res.status).toBe(200);
    expect(await verifyMonitorSessionToken(mockJar.get('monitor_session'))).toBe(true);
    expect(await isMonitorAuthenticated()).toBe(true);
    expect(mockJar.has('admin_session')).toBe(false);
  });

  test('a wrong password is a 401 and sets no cookie', async () => {
    const res = await POST(signIn({ password: 'nope' }));
    expect(res.status).toBe(401);
    expect(mockJar.has('monitor_session')).toBe(false);
  });

  test('the admin password does not sign in', async () => {
    const res = await POST(signIn({ password: ADMIN_PASSWORD }));
    expect(res.status).toBe(401);
  });

  test('a malformed body is a 400', async () => {
    expect((await POST(signIn('null'))).status).toBe(400);
    expect((await POST(signIn('{"password": 3}'))).status).toBe(400);
    expect((await POST(signIn('not json'))).status).toBe(400);
  });

  test('with MONITOR_PASSWORD unset it is a 404, even with the admin password', async () => {
    delete process.env.MONITOR_PASSWORD;
    const res = await POST(signIn({ password: ADMIN_PASSWORD }));
    expect(res.status).toBe(404);
    expect(mockJar.has('monitor_session')).toBe(false);
  });

  test('too many wrong guesses from one address lock it out', async () => {
    for (let i = 0; i < LOGIN_MAX_ATTEMPTS; i += 1) {
      expect((await POST(signIn({ password: 'nope' }))).status).toBe(401);
    }
    const locked = await POST(signIn({ password: PASSWORD }));
    expect(locked.status).toBe(429);
    expect(locked.headers.get('Retry-After')).toBeTruthy();
    // Another address still signs in.
    expect((await POST(signIn({ password: PASSWORD }, '203.0.113.7'))).status).toBe(200);
  });

  test('rotating addresses cannot get past the form-wide budget', async () => {
    for (let i = 0; i < MONITOR_GLOBAL_MAX_FAILURES; i += 1) {
      await POST(signIn({ password: 'nope' }, `203.0.113.${i}`));
    }
    const locked = await POST(signIn({ password: PASSWORD }, '192.0.2.200'));
    expect(locked.status).toBe(429);
  });

  test('with PostgreSQL stopped, a new sign-in works', async () => {
    mockDb.down = true;
    const res = await POST(signIn({ password: PASSWORD }));
    expect(res.status).toBe(200);
    expect(await isMonitorAuthenticated()).toBe(true);
  });
});

describe('DELETE /api/monitor/auth', () => {
  test('sign-out ends the session at once: a copy of the cookie is refused', async () => {
    await POST(signIn({ password: PASSWORD }));
    const copy = mockJar.get('monitor_session')!;
    const res = await DELETE();
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ success: true, database: true, rest: true });
    expect(mockJar.has('monitor_session')).toBe(false);
    expect(await verifyMonitorSessionToken(copy)).toBe(false);
  });

  test('with PostgreSQL stopped, a signed-out cookie is still refused', async () => {
    mockDb.down = true;
    await POST(signIn({ password: PASSWORD }));
    const copy = mockJar.get('monitor_session')!;
    const res = await DELETE();
    expect(res.status).toBe(200);
    expect((await res.json()).database).toBe(false);
    mockJar.set('monitor_session', copy);
    expect(await isMonitorAuthenticated()).toBe(false);
  });

  test('signing out with no session is a 200', async () => {
    expect((await DELETE()).status).toBe(200);
  });

  test('with MONITOR_PASSWORD unset it is a 404', async () => {
    delete process.env.MONITOR_PASSWORD;
    expect((await DELETE()).status).toBe(404);
  });
});

describe('neither session opens the other', () => {
  test('an admin session does not open /monitor', async () => {
    mockJar.set('admin_session', createAdminSessionToken());
    expect(await isMonitorAuthenticated()).toBe(false);
    // Not even when the admin token is put in the monitor cookie.
    mockJar.set('monitor_session', createAdminSessionToken());
    expect(await isMonitorAuthenticated()).toBe(false);
  });

  test('a monitor session is refused by an admin page and an admin route', async () => {
    await POST(signIn({ password: PASSWORD }));
    const monitorToken = mockJar.get('monitor_session')!;
    expect(await isAdminAuthenticated()).toBe(false);
    const gate = await requireAdminSession();
    expect('response' in gate && gate.response.status).toBe(401);
    // Not even when the monitor token is put in the admin cookie.
    mockJar.set('admin_session', monitorToken);
    expect(await isAdminAuthenticated()).toBe(false);
    const forged = await requireAdminSession();
    expect('response' in forged && forged.response.status).toBe(403);
  });
});
