/**
 * @jest-environment node
 *
 * RCU-18 (#7822): the `oauth_link_intent` cookie must never decide who an OAuth identity is linked to.
 *
 * Before the fix the callback parsed the cookie as plain JSON and linked the new identity to the
 * cookie's `userId` without reading the session, so anyone could set
 * `{"userId":"<victim>","provider":"github","timestamp":<now>}` in their own browser, sign in with
 * their own GitHub account, and bind it to the victim. These tests pin the fix: the cookie is signed,
 * a forged one is ignored, and the link target is the callback's own session user — refused when
 * signed out or signed in as someone else.
 */

import { createHmac, timingSafeEqual } from 'node:crypto';

import { beforeEach, describe, expect, jest, test } from '@jest/globals';

// Real HMAC-SHA256 (base64), the same construction as Better Auth's `makeSignature`; the shared
// stub in tests/__mocks__ only depends on the secret's length, which would hide a wrong-secret bug.
jest.mock('better-auth/crypto', () => ({
  makeSignature: async (value: string, secret: string) =>
    createHmac('sha256', secret).update(value).digest('base64'),
  constantTimeEqual: (a: string, b: string) => {
    const left = Buffer.from(a);
    const right = Buffer.from(b);
    return left.length === right.length && timingSafeEqual(left, right);
  },
}));

const jar = new Map<string, string>();
const deleted: string[] = [];
jest.mock('next/headers', () => ({
  cookies: async () => ({
    get: (name: string) => (jar.has(name) ? { name, value: jar.get(name) as string } : undefined),
    delete: (name: string) => {
      deleted.push(name);
      jar.delete(name);
    },
  }),
}));

import {
  checkLinkingIntent,
  OAUTH_LINK_INTENT_COOKIE,
  resolveSessionLinkTarget,
  signLinkIntent,
  verifyLinkIntent,
  type OAuthLinkIntent,
} from '../lib/auth/oauth-link-intent';

const SECRET = 'test-better-auth-secret-0123456789abcdef';
const ATTACKER = '11111111-1111-4111-8111-111111111111';
const VICTIM = '22222222-2222-4222-8222-222222222222';

const intentFor = (userId: string, provider = 'github'): OAuthLinkIntent => ({
  userId,
  provider,
  timestamp: Date.now(),
});

beforeEach(() => {
  jar.clear();
  deleted.length = 0;
});

describe('signLinkIntent / verifyLinkIntent', () => {
  test('round-trips a signed intent', async () => {
    const intent = intentFor(VICTIM);
    await expect(verifyLinkIntent(await signLinkIntent(intent, SECRET), SECRET)).resolves.toEqual(intent);
  });

  test('refuses the unsigned JSON cookie from the report', async () => {
    await expect(verifyLinkIntent(JSON.stringify(intentFor(VICTIM)), SECRET)).resolves.toBeNull();
  });

  test('refuses a signed cookie whose user id was swapped', async () => {
    const signed = await signLinkIntent(intentFor(ATTACKER), SECRET);
    await expect(verifyLinkIntent(signed.replace(ATTACKER, VICTIM), SECRET)).resolves.toBeNull();
  });

  test('refuses a cookie signed with another secret', async () => {
    const signed = await signLinkIntent(intentFor(VICTIM), 'some-other-secret-of-any-length');
    await expect(verifyLinkIntent(signed, SECRET)).resolves.toBeNull();
  });

  test('refuses a validly signed payload of the wrong shape', async () => {
    const payload = JSON.stringify({ provider: 'github', timestamp: Date.now() });
    const { makeSignature } = await import('better-auth/crypto');
    await expect(verifyLinkIntent(`${payload}.${await makeSignature(payload, SECRET)}`, SECRET)).resolves.toBeNull();
  });
});

describe('checkLinkingIntent', () => {
  test('ignores (and deletes) a forged unsigned cookie naming another user', async () => {
    jar.set(OAUTH_LINK_INTENT_COOKIE, JSON.stringify(intentFor(VICTIM)));
    await expect(checkLinkingIntent(SECRET)).resolves.toBeNull();
    expect(deleted).toEqual([OAUTH_LINK_INTENT_COOKIE]);
  });

  test('returns and consumes a valid signed intent', async () => {
    const intent = intentFor(VICTIM);
    jar.set(OAUTH_LINK_INTENT_COOKIE, await signLinkIntent(intent, SECRET));
    await expect(checkLinkingIntent(SECRET)).resolves.toEqual(intent);
    expect(jar.has(OAUTH_LINK_INTENT_COOKIE)).toBe(false);
  });

  test('ignores an expired signed intent', async () => {
    const stale = { ...intentFor(VICTIM), timestamp: Date.now() - 11 * 60 * 1000 };
    jar.set(OAUTH_LINK_INTENT_COOKIE, await signLinkIntent(stale, SECRET));
    await expect(checkLinkingIntent(SECRET)).resolves.toBeNull();
  });

  test('honours nothing when no signing secret is configured', async () => {
    const previous = process.env.BETTER_AUTH_SECRET;
    delete process.env.BETTER_AUTH_SECRET;
    try {
      jar.set(OAUTH_LINK_INTENT_COOKIE, await signLinkIntent(intentFor(VICTIM), SECRET));
      await expect(checkLinkingIntent()).resolves.toBeNull();
    } finally {
      if (previous !== undefined) process.env.BETTER_AUTH_SECRET = previous;
    }
  });

  test('returns null when there is no cookie', async () => {
    await expect(checkLinkingIntent(SECRET)).resolves.toBeNull();
    expect(deleted).toEqual([]);
  });
});

describe('resolveSessionLinkTarget', () => {
  const deps = (intent: OAuthLinkIntent | null, sessionUserId: string | null) => ({
    readIntent: async () => intent,
    readSessionUserId: async () => sessionUserId,
  });

  test('links to the session user when the intent was started by that user', async () => {
    await expect(resolveSessionLinkTarget('github', deps(intentFor(VICTIM), VICTIM))).resolves.toBe(VICTIM);
  });

  test('refuses an intent naming another user than the signed-in one', async () => {
    await expect(resolveSessionLinkTarget('github', deps(intentFor(VICTIM), ATTACKER))).resolves.toBeNull();
  });

  test('refuses the link when the callback is signed out', async () => {
    await expect(resolveSessionLinkTarget('github', deps(intentFor(VICTIM), null))).resolves.toBeNull();
  });

  test('refuses an intent for a different provider', async () => {
    await expect(resolveSessionLinkTarget('gitlab', deps(intentFor(VICTIM), VICTIM))).resolves.toBeNull();
  });

  test('is an ordinary sign-in when there is no intent, without reading the session', async () => {
    const readSessionUserId = jest.fn(async () => VICTIM);
    await expect(
      resolveSessionLinkTarget('github', { readIntent: async () => null, readSessionUserId })
    ).resolves.toBeNull();
    expect(readSessionUserId).not.toHaveBeenCalled();
  });

  test('end to end: a forged cookie for the victim, signed in as nobody, links nobody', async () => {
    jar.set(OAUTH_LINK_INTENT_COOKIE, JSON.stringify(intentFor(VICTIM)));
    await expect(
      resolveSessionLinkTarget('github', {
        readIntent: () => checkLinkingIntent(SECRET),
        readSessionUserId: async () => null,
      })
    ).resolves.toBeNull();
  });
});
