/**
 * @jest-environment node
 *
 * RCU-24 (#7828): the `?token=` of a provider sign-up is honoured only in the browser that started
 * it. The provider callback sets a signed cookie naming the pending id; without it, with another
 * sign-up's or with a forged one, the token reads as an expired sign-up.
 */

import { createHmac } from 'node:crypto';

import { afterAll, beforeEach, describe, expect, jest, test } from '@jest/globals';

// Real HMAC-SHA256, the same construction as Better Auth's `makeSignature`.
jest.mock('better-auth/crypto', () => ({
  makeSignature: async (value: string, secret: string) =>
    createHmac('sha256', secret).update(value).digest('base64'),
  constantTimeEqual: (a: string, b: string) => a === b,
}));

const jar = new Map<string, string>();
jest.mock('next/headers', () => ({
  cookies: async () => ({
    get: (name: string) => (jar.has(name) ? { name, value: jar.get(name) as string } : undefined),
    delete: (name: string) => jar.delete(name),
  }),
}));

const mockGetPending = jest.fn<(id: string) => Promise<unknown>>();
jest.mock('../lib/db/oauth-signup', () => ({
  getOauthSignupPendingById: (id: string) => mockGetPending(id),
}));

import {
  bindOauthSignupToBrowser,
  clearOauthSignupCookie,
  getOwnOauthSignup,
  OAUTH_SIGNUP_COOKIE,
} from '../lib/auth/oauth-signup-session';

const MINE = '11111111-1111-4111-8111-111111111111';
const OTHER = '22222222-2222-4222-8222-222222222222';
const savedSecret = process.env.BETTER_AUTH_SECRET;
const savedNodeEnv = process.env.NODE_ENV;
const env = process.env as Record<string, string | undefined>;

const callback = () => new Response(null, { status: 302, headers: { Location: '/x', 'Set-Cookie': 'state=; Path=/' } });

/** Finish a provider callback for a pending sign-up and store its cookie, as the browser does. */
async function startSignup(id: string): Promise<string> {
  const response = await bindOauthSignupToBrowser(callback(), `/signup/oauth?token=${id}`);
  const header = response.headers.getSetCookie().find((c) => c.startsWith(`${OAUTH_SIGNUP_COOKIE}=`)) as string;
  jar.set(OAUTH_SIGNUP_COOKIE, decodeURIComponent(header.split(';')[0].slice(OAUTH_SIGNUP_COOKIE.length + 1)));
  return header;
}

beforeEach(() => {
  jar.clear();
  mockGetPending.mockReset();
  mockGetPending.mockImplementation(async (id) => ({ id }));
  env.BETTER_AUTH_SECRET = 'test-better-auth-secret-0123456789abcdef';
  env.NODE_ENV = savedNodeEnv;
});
afterAll(() => {
  env.BETTER_AUTH_SECRET = savedSecret;
  env.NODE_ENV = savedNodeEnv;
});

describe('bindOauthSignupToBrowser', () => {
  test('adds an HttpOnly, one-hour cookie and keeps the response’s own', async () => {
    const header = await startSignup(MINE);
    expect(header).toContain('Path=/; Max-Age=3600; HttpOnly; SameSite=Lax');
    expect(header).not.toContain('Secure');

    const response = await bindOauthSignupToBrowser(callback(), `/signup/oauth?token=${MINE}`);
    expect(response.status).toBe(302);
    expect(response.headers.getSetCookie()).toContain('state=; Path=/');
  });

  test('is Secure in production', async () => {
    env.NODE_ENV = 'production';
    expect(await startSignup(MINE)).toMatch(/; Secure$/);
  });

  test.each([null, '/login?error=unverified-email', '/ade'])('leaves a callback to %p alone', async (redirect) => {
    const response = callback();
    expect(await bindOauthSignupToBrowser(response, redirect)).toBe(response);
  });
});

describe('getOwnOauthSignup', () => {
  test('returns the sign-up this browser started', async () => {
    await startSignup(MINE);
    await expect(getOwnOauthSignup(MINE)).resolves.toEqual({ id: MINE });
  });

  test('refuses a link opened in a browser without the cookie', async () => {
    await expect(getOwnOauthSignup(MINE)).resolves.toBeNull();
    expect(mockGetPending).not.toHaveBeenCalled();
  });

  test('refuses another sign-up’s token, and a forged cookie', async () => {
    await startSignup(OTHER);
    await expect(getOwnOauthSignup(MINE)).resolves.toBeNull();
    jar.set(OAUTH_SIGNUP_COOKIE, (jar.get(OAUTH_SIGNUP_COOKIE) as string).replace(OTHER, MINE));
    await expect(getOwnOauthSignup(MINE)).resolves.toBeNull();
    expect(mockGetPending).not.toHaveBeenCalled();
  });

  test('refuses everything without a signing secret', async () => {
    await startSignup(MINE);
    delete env.BETTER_AUTH_SECRET;
    await expect(getOwnOauthSignup(MINE)).resolves.toBeNull();
  });

  test('is gone once the sign-up is complete', async () => {
    await startSignup(MINE);
    await clearOauthSignupCookie();
    await expect(getOwnOauthSignup(MINE)).resolves.toBeNull();
  });
});
