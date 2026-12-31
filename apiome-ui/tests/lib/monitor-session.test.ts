/**
 * @jest-environment node
 *
 * The monitor site's session (OPS-1.26, #8383): `lib/auth/monitor-session.ts`,
 * `lib/auth/monitor-session-revocations.ts` and `lib/auth/monitor-config.ts`.
 *
 * Pins: a forged, expired or signed-out cookie is refused; an admin token is refused, and a monitor
 * token is refused by the admin console; the site is off without MONITOR_PASSWORD; and the sign-out
 * list works with PostgreSQL stopped (memory first), including after a restart (fail closed for
 * tokens older than the process until the list is read).
 *
 * PostgreSQL is `lib/db/db`, mocked: `mockDb.down` makes every query fail as a stopped server would.
 */
import { createHmac } from 'crypto';

const mockDb = {
  down: false,
  rows: new Map<string, number>(),
  queries: 0,
};
jest.mock('@lib/db/db', () => ({
  query: jest.fn(async (sql: string, params: unknown[] = []) => {
    mockDb.queries += 1;
    if (mockDb.down) throw new Error('connect ECONNREFUSED');
    if (sql.includes('INSERT INTO apiome.monitor_session_revocations')) {
      mockDb.rows.set(params[0] as string, params[1] as number);
      return { rows: [] };
    }
    if (sql.includes('WHERE jti = $1')) {
      const exp = mockDb.rows.get(params[0] as string);
      return { rows: exp === undefined ? [] : [{ exp }] };
    }
    if (sql.includes('SELECT jti::text')) {
      return { rows: [...mockDb.rows].map(([jti, exp]) => ({ jti, exp })) };
    }
    return { rows: [] };
  }),
}));

jest.mock('@lib/auth/admin-session-revocations', () => ({
  isAdminSessionRevoked: jest.fn(async () => false),
  revokeAdminSession: jest.fn(async () => undefined),
}));

import {
  createMonitorSessionToken,
  readMonitorSessionClaims,
  revokeMonitorSessionToken,
  verifyMonitorSessionToken,
  MONITOR_SESSION_MAX_AGE_MS,
} from '@lib/auth/monitor-session';
import {
  DATABASE_RETRY_MS,
  resetMonitorRevocationsForTests,
} from '@lib/auth/monitor-session-revocations';
import {
  assertMonitorSettings,
  isMonitorSiteEnabled,
  monitorSettingsProblem,
  resolveMonitorSigningKey,
} from '@lib/auth/monitor-config';
import { createAdminSessionToken, readAdminSessionClaims } from '@lib/auth/admin-session';

const ORIGINAL_ENV = { ...process.env };
const JTI = '6f1c1f2e-0d7a-4b8e-9a51-3f4c2b1d0e9a';
const okFetch = jest.fn(async () => new Response('{}', { status: 200 })) as unknown as typeof fetch;

/** Sign `payload` the way the monitor session does, under `key`. */
function forge(payload: Record<string, unknown>, key: string): string {
  const encoded = Buffer.from(JSON.stringify(payload), 'utf8').toString('base64url');
  return `${encoded}.${createHmac('sha256', key).update(encoded).digest('base64url')}`;
}

beforeEach(() => {
  process.env = { ...ORIGINAL_ENV };
  process.env.MONITOR_PASSWORD = 'route-test-monitor-value';
  process.env.MONITOR_SESSION_SECRET = 'route-test-monitor-key';
  process.env.ADMIN_PASSWORD = 'route-test-admin-value';
  process.env.ADMIN_SESSION_SECRET = 'route-test-admin-key';
  mockDb.down = false;
  mockDb.rows.clear();
  mockDb.queries = 0;
  resetMonitorRevocationsForTests(0);
  jest.spyOn(console, 'warn').mockImplementation(() => {});
  jest.spyOn(console, 'error').mockImplementation(() => {});
});

afterEach(() => {
  process.env = { ...ORIGINAL_ENV };
  jest.restoreAllMocks();
});

describe('settings', () => {
  test('the site is off without MONITOR_PASSWORD, and never falls back to ADMIN_PASSWORD', () => {
    delete process.env.MONITOR_PASSWORD;
    expect(isMonitorSiteEnabled()).toBe(false);
    expect(resolveMonitorSigningKey()).toBeNull();
    expect(() => createMonitorSessionToken()).toThrow(/MONITOR_PASSWORD/);
  });

  test('a blank MONITOR_PASSWORD is unset', () => {
    process.env.MONITOR_PASSWORD = '   ';
    expect(isMonitorSiteEnabled()).toBe(false);
  });

  test('the key is MONITOR_SESSION_SECRET, else derived from MONITOR_PASSWORD', () => {
    expect(resolveMonitorSigningKey()).toBe('route-test-monitor-key');
    delete process.env.MONITOR_SESSION_SECRET;
    expect(resolveMonitorSigningKey()).toBe('apiome-monitor-session:route-test-monitor-value');
  });

  test('the same password for both sites is refused at start-up', () => {
    process.env.MONITOR_PASSWORD = 'route-test-admin-value';
    expect(monitorSettingsProblem()).toMatch(/MONITOR_PASSWORD is the same as ADMIN_PASSWORD/);
    expect(() => assertMonitorSettings()).toThrow(/Refusing to start/);
  });

  test('the same session secret for both sites is refused at start-up', () => {
    process.env.MONITOR_SESSION_SECRET = 'route-test-admin-key';
    expect(() => assertMonitorSettings()).toThrow(/MONITOR_SESSION_SECRET is the same/);
  });

  test('different settings, or the site off, start', () => {
    expect(() => assertMonitorSettings()).not.toThrow();
    process.env.MONITOR_PASSWORD = '';
    process.env.ADMIN_PASSWORD = '';
    expect(() => assertMonitorSettings()).not.toThrow();
  });
});

describe('tokens', () => {
  test('a new session verifies', async () => {
    expect(await verifyMonitorSessionToken(createMonitorSessionToken())).toBe(true);
  });

  test('a forged cookie is refused', async () => {
    const now = Date.now();
    const payload = { v: 1, sub: 'monitor', jti: JTI, iat: now, exp: now + 1000 };
    expect(await verifyMonitorSessionToken(forge(payload, 'not-the-key'))).toBe(false);
    expect(await verifyMonitorSessionToken('monitor')).toBe(false);
    expect(await verifyMonitorSessionToken('')).toBe(false);
    expect(await verifyMonitorSessionToken(undefined)).toBe(false);
  });

  test('an expired cookie is refused', async () => {
    const issued = Date.now() - MONITOR_SESSION_MAX_AGE_MS - 1;
    expect(await verifyMonitorSessionToken(createMonitorSessionToken(issued))).toBe(false);
  });

  test('a token of another subject or version is refused, even under the right key', () => {
    const now = Date.now();
    const base = { v: 1, sub: 'monitor', jti: JTI, iat: now, exp: now + 1000 };
    expect(readMonitorSessionClaims(forge(base, 'route-test-monitor-key'))).not.toBeNull();
    expect(readMonitorSessionClaims(forge({ ...base, sub: 'admin' }, 'route-test-monitor-key'))).toBeNull();
    expect(readMonitorSessionClaims(forge({ ...base, v: 2 }, 'route-test-monitor-key'))).toBeNull();
  });

  test('an admin session does not open the monitor site', async () => {
    expect(await verifyMonitorSessionToken(createAdminSessionToken())).toBe(false);
  });

  test('a monitor session does not open the admin console', () => {
    expect(readAdminSessionClaims(createMonitorSessionToken())).toBeNull();
  });

  test('changing the password signs every session out (derived key)', async () => {
    delete process.env.MONITOR_SESSION_SECRET;
    const token = createMonitorSessionToken();
    process.env.MONITOR_PASSWORD = 'route-test-new-value';
    expect(await verifyMonitorSessionToken(token)).toBe(false);
  });
});

describe('sign-out', () => {
  test('a signed-out cookie is refused; PostgreSQL and apiome-rest are told', async () => {
    const token = createMonitorSessionToken();
    const result = await revokeMonitorSessionToken(token, Date.now(), okFetch);
    expect(result).toEqual({ revoked: true, database: true, rest: true });
    expect(mockDb.rows.has(readMonitorSessionClaims(token)!.jti)).toBe(true);
    expect(await verifyMonitorSessionToken(token)).toBe(false);
    expect(okFetch).toHaveBeenCalledWith(
      expect.stringMatching(/\/monitor\/session$/),
      expect.objectContaining({ method: 'DELETE' })
    );
  });

  test('another session survives one sign-out', async () => {
    const a = createMonitorSessionToken();
    const b = createMonitorSessionToken();
    await revokeMonitorSessionToken(a, Date.now(), okFetch);
    expect(await verifyMonitorSessionToken(b)).toBe(true);
  });

  test('signing out a forged token does nothing', async () => {
    expect(await revokeMonitorSessionToken('forged.token', Date.now(), okFetch)).toEqual({
      revoked: false,
      database: false,
      rest: false,
    });
  });

  test('a sign-out from elsewhere (another process) is read from PostgreSQL', async () => {
    const token = createMonitorSessionToken();
    const claims = readMonitorSessionClaims(token)!;
    expect(await verifyMonitorSessionToken(token)).toBe(true);
    mockDb.rows.set(claims.jti, claims.exp);
    expect(await verifyMonitorSessionToken(token)).toBe(false);
  });
});

describe('with PostgreSQL stopped', () => {
  test('a new session verifies, and a signed-out one is refused', async () => {
    mockDb.down = true;
    const token = createMonitorSessionToken();
    expect(await verifyMonitorSessionToken(token)).toBe(true);

    const result = await revokeMonitorSessionToken(token, Date.now(), okFetch);
    expect(result).toEqual({ revoked: true, database: false, rest: true });
    expect(await verifyMonitorSessionToken(token)).toBe(false);
  });

  test('a sign-out made while it was down is written once it answers again', async () => {
    mockDb.down = true;
    const now = Date.now();
    const token = createMonitorSessionToken(now);
    await revokeMonitorSessionToken(token, now, okFetch);
    mockDb.down = false;
    await verifyMonitorSessionToken(createMonitorSessionToken(now), now + DATABASE_RETRY_MS + 1);
    expect(mockDb.rows.has(readMonitorSessionClaims(token)!.jti)).toBe(true);
  });

  test('it is not asked again while it is known to be down', async () => {
    mockDb.down = true;
    const now = Date.now();
    const token = createMonitorSessionToken(now);
    await verifyMonitorSessionToken(token, now);
    const asked = mockDb.queries;
    await verifyMonitorSessionToken(token, now + 1000);
    expect(mockDb.queries).toBe(asked);
  });

  test('after a restart, a token older than the process is refused until the list is read', async () => {
    const issued = Date.now() - 60_000;
    const token = createMonitorSessionToken(issued);
    resetMonitorRevocationsForTests(Date.now()); // the restart
    mockDb.down = true;
    expect(await verifyMonitorSessionToken(token)).toBe(false);
    // A new sign-in works.
    expect(await verifyMonitorSessionToken(createMonitorSessionToken())).toBe(true);
  });

  test('once the list was read, it keeps answering from memory', async () => {
    const issued = Date.now() - 60_000;
    const kept = createMonitorSessionToken(issued);
    const signedOut = createMonitorSessionToken(issued);
    const claims = readMonitorSessionClaims(signedOut)!;
    mockDb.rows.set(claims.jti, claims.exp);
    resetMonitorRevocationsForTests(Date.now());
    expect(await verifyMonitorSessionToken(kept)).toBe(true); // reads the list
    mockDb.down = true;
    expect(await verifyMonitorSessionToken(kept)).toBe(true);
    expect(await verifyMonitorSessionToken(signedOut)).toBe(false);
  });
});
