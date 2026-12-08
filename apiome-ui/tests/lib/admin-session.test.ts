/**
 * Tests for signed super-admin session tokens (OLO-8.1, #4967; RCU-8, #7812).
 *
 * Covers the acceptance criteria: a hand-forged cookie is rejected, valid
 * sessions verify by signature, and expiry is still enforced. Also exercises the
 * signing-key resolution (dedicated secret vs. password-derived vs. none), and
 * (RCU-8) the `jti` revocation: a signed-out token is refused, a version 1 token
 * (no `jti`) is refused, and a failed revocation lookup fails closed.
 *
 * The revocation store is mocked with an in-memory set standing in for
 * `apiome.admin_session_revocations`.
 */
import { createHmac } from 'crypto';

const mockRevoked = new Map<string, number>();
const mockLookupFails = { value: false };
jest.mock('@lib/auth/admin-session-revocations', () => ({
  isAdminSessionRevoked: jest.fn(async (jti: string) => {
    if (mockLookupFails.value) throw new Error('database unavailable');
    return mockRevoked.has(jti);
  }),
  revokeAdminSession: jest.fn(async (jti: string, exp: number) => {
    mockRevoked.set(jti, exp);
  }),
}));

import {
  createAdminSessionToken,
  readAdminSessionClaims,
  revokeAdminSessionToken,
  verifyAdminSessionToken,
  ADMIN_SESSION_MAX_AGE_MS,
} from '@lib/auth/admin-session';

/** A well-formed token id for forged payloads. */
const JTI = '6f1c1f2e-0d7a-4b8e-9a51-3f4c2b1d0e9a';

const SECRET = 'test-admin-session-secret';

const ORIGINAL_ENV = { ...process.env };

beforeEach(() => {
  process.env.ADMIN_SESSION_SECRET = SECRET;
  delete process.env.ADMIN_PASSWORD;
  mockRevoked.clear();
  mockLookupFails.value = false;
});

afterEach(() => {
  process.env = { ...ORIGINAL_ENV };
});

/** Forge a `<payload>.<signature>` token, optionally signing with a wrong key. */
function forgeToken(
  payload: Record<string, unknown>,
  signingKey: string | null = null
): string {
  const encoded = Buffer.from(JSON.stringify(payload), 'utf8').toString(
    'base64url'
  );
  if (signingKey === null) {
    // Attacker with no key: a plausible but arbitrary signature.
    return `${encoded}.not-a-real-signature`;
  }
  const sig = createHmac('sha256', signingKey)
    .update(encoded)
    .digest('base64url');
  return `${encoded}.${sig}`;
}

describe('createAdminSessionToken / verifyAdminSessionToken round-trip', () => {
  it('verifies a freshly minted token', async () => {
    const token = createAdminSessionToken();
    expect(await verifyAdminSessionToken(token)).toBe(true);
  });

  it('produces a two-part "<payload>.<signature>" token', async () => {
    const token = createAdminSessionToken();
    expect(token.split('.')).toHaveLength(2);
  });

  it('throws rather than issuing an unsigned token when no secret is set', async () => {
    delete process.env.ADMIN_SESSION_SECRET;
    delete process.env.ADMIN_PASSWORD;
    expect(() => createAdminSessionToken()).toThrow(/admin session/i);
  });
});

describe('forged and tampered tokens are rejected', () => {
  it('rejects a hand-forged token signed with no/unknown key', async () => {
    const now = Date.now();
    const forged = forgeToken({
      v: 2,
      sub: 'admin',
      jti: JTI,
      iat: now,
      exp: now + ADMIN_SESSION_MAX_AGE_MS,
    });
    expect(await verifyAdminSessionToken(forged)).toBe(false);
  });

  it('rejects a token signed with the wrong key', async () => {
    const now = Date.now();
    const forged = forgeToken(
      { v: 2, sub: 'admin', jti: JTI, iat: now, exp: now + ADMIN_SESSION_MAX_AGE_MS },
      'attacker-guessed-secret'
    );
    expect(await verifyAdminSessionToken(forged)).toBe(false);
  });

  it('rejects a token whose payload was mutated after signing', async () => {
    const now = 1_000_000_000_000;
    const token = createAdminSessionToken(now);
    const [, signature] = token.split('.');
    // Extend the expiry far into the future while keeping the original signature.
    const tamperedPayload = Buffer.from(
      JSON.stringify({
        v: 2,
        sub: 'admin',
        jti: JTI,
        iat: now,
        exp: now + ADMIN_SESSION_MAX_AGE_MS * 1000,
      }),
      'utf8'
    ).toString('base64url');
    expect(await verifyAdminSessionToken(`${tamperedPayload}.${signature}`)).toBe(
      false
    );
  });

  it('rejects the legacy unsigned base64("admin:<ts>") cookie', async () => {
    const legacy = Buffer.from(`admin:${Date.now()}`).toString('base64');
    expect(await verifyAdminSessionToken(legacy)).toBe(false);
  });

  it('rejects a wrong subject even when correctly signed', async () => {
    const now = Date.now();
    const forged = forgeToken(
      { v: 2, sub: 'root', jti: JTI, iat: now, exp: now + ADMIN_SESSION_MAX_AGE_MS },
      SECRET
    );
    expect(await verifyAdminSessionToken(forged)).toBe(false);
  });

  it('rejects an unknown payload version even when correctly signed', async () => {
    const now = Date.now();
    const forged = forgeToken(
      { v: 999, sub: 'admin', jti: JTI, iat: now, exp: now + ADMIN_SESSION_MAX_AGE_MS },
      SECRET
    );
    expect(await verifyAdminSessionToken(forged)).toBe(false);
  });
});

describe('malformed input is rejected without throwing', () => {
  it.each([
    ['empty string', ''],
    ['undefined', undefined],
    ['null', null],
    ['no separator', 'justonepart'],
    ['empty payload', '.signature'],
    ['empty signature', 'payload.'],
    ['non-base64 payload', '!!!.###'],
  ])('rejects %s', async (_label, value) => {
    expect(await verifyAdminSessionToken(value as string | undefined | null)).toBe(
      false
    );
  });
});

describe('expiry is enforced', () => {
  it('accepts a token that has not yet expired', async () => {
    const now = 1_000_000_000_000;
    const token = createAdminSessionToken(now);
    const beforeExpiry = now + ADMIN_SESSION_MAX_AGE_MS - 1;
    expect(await verifyAdminSessionToken(token, beforeExpiry)).toBe(true);
  });

  it('rejects a token once its expiry has passed', async () => {
    const now = 1_000_000_000_000;
    const token = createAdminSessionToken(now);
    const afterExpiry = now + ADMIN_SESSION_MAX_AGE_MS + 1;
    expect(await verifyAdminSessionToken(token, afterExpiry)).toBe(false);
  });

  it('rejects a correctly signed token whose exp is already in the past', async () => {
    const now = Date.now();
    const forged = forgeToken(
      { v: 2, sub: 'admin', jti: JTI, iat: now - 2, exp: now - 1 },
      SECRET
    );
    expect(await verifyAdminSessionToken(forged, now)).toBe(false);
  });
});

describe('signing-key resolution', () => {
  it('falls back to an ADMIN_PASSWORD-derived key when no dedicated secret', async () => {
    delete process.env.ADMIN_SESSION_SECRET;
    process.env.ADMIN_PASSWORD = 'hunter2';
    const token = createAdminSessionToken();
    expect(await verifyAdminSessionToken(token)).toBe(true);
  });

  it('invalidates password-derived sessions when the password changes', async () => {
    delete process.env.ADMIN_SESSION_SECRET;
    process.env.ADMIN_PASSWORD = 'hunter2';
    const token = createAdminSessionToken();

    process.env.ADMIN_PASSWORD = 'rotated-password';
    expect(await verifyAdminSessionToken(token)).toBe(false);
  });

  it('rejects any token when no signing secret is configured', async () => {
    const token = createAdminSessionToken();
    delete process.env.ADMIN_SESSION_SECRET;
    delete process.env.ADMIN_PASSWORD;
    expect(await verifyAdminSessionToken(token)).toBe(false);
  });

  it('does not treat the dedicated secret and the password as interchangeable', async () => {
    // A token minted under the dedicated secret must not verify if a deployment
    // later drops the secret and relies on a password that happens to match it.
    const token = createAdminSessionToken();
    delete process.env.ADMIN_SESSION_SECRET;
    process.env.ADMIN_PASSWORD = SECRET; // same string, different derivation
    expect(await verifyAdminSessionToken(token)).toBe(false);
  });
});

describe('token ids and revocation (RCU-8, #7812)', () => {
  it('mints a distinct UUID jti per session and exposes it with the expiry', () => {
    const now = 1_000_000_000_000;
    const a = readAdminSessionClaims(createAdminSessionToken(now), now);
    const b = readAdminSessionClaims(createAdminSessionToken(now), now);
    expect(a?.jti).toMatch(/^[0-9a-f-]{36}$/);
    expect(a?.jti).not.toBe(b?.jti);
    expect(a?.exp).toBe(now + ADMIN_SESSION_MAX_AGE_MS);
  });

  it('a signed-out token is refused while an untouched one still verifies', async () => {
    const signedOut = createAdminSessionToken();
    const other = createAdminSessionToken();
    expect(await verifyAdminSessionToken(signedOut)).toBe(true);

    expect(await revokeAdminSessionToken(signedOut)).toBe(true);

    expect(await verifyAdminSessionToken(signedOut)).toBe(false);
    expect(await verifyAdminSessionToken(other)).toBe(true);
  });

  it('records the revocation until the token would expire', async () => {
    const now = 1_000_000_000_000;
    const token = createAdminSessionToken(now);
    await revokeAdminSessionToken(token, now);
    const claims = readAdminSessionClaims(token, now);
    expect(mockRevoked.get(claims!.jti)).toBe(now + ADMIN_SESSION_MAX_AGE_MS);
  });

  it('signing out a forged, expired or missing token writes nothing', async () => {
    const now = 1_000_000_000_000;
    expect(await revokeAdminSessionToken(undefined)).toBe(false);
    expect(await revokeAdminSessionToken('forged.token')).toBe(false);
    expect(
      await revokeAdminSessionToken(createAdminSessionToken(now), now + ADMIN_SESSION_MAX_AGE_MS + 1)
    ).toBe(false);
    expect(mockRevoked.size).toBe(0);
  });

  it('refuses a correctly signed version 1 token (no jti, so never revocable)', async () => {
    const now = Date.now();
    const legacy = forgeToken({ v: 1, sub: 'admin', iat: now, exp: now + ADMIN_SESSION_MAX_AGE_MS }, SECRET);
    expect(await verifyAdminSessionToken(legacy)).toBe(false);
  });

  it.each([
    ['missing', undefined],
    ['not a UUID', 'drop table'],
    ['a number', 42],
  ])('refuses a signed token whose jti is %s', async (_label, jti) => {
    const now = Date.now();
    const forged = forgeToken({ v: 2, sub: 'admin', jti, iat: now, exp: now + ADMIN_SESSION_MAX_AGE_MS }, SECRET);
    expect(await verifyAdminSessionToken(forged)).toBe(false);
  });

  it('fails closed when the revocation list cannot be read', async () => {
    const token = createAdminSessionToken();
    mockLookupFails.value = true;
    const spy = jest.spyOn(console, 'error').mockImplementation(() => {});
    expect(await verifyAdminSessionToken(token)).toBe(false);
    spy.mockRestore();
  });
});
