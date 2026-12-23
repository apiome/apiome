/**
 * @jest-environment node
 *
 * The server-action membership guard against a real PostgreSQL (#7806): a suspended member and the
 * members and administrators of a disabled or soft-deleted workspace are locked out, while an active
 * member, a pending invitee (as in apiome-rest) and an administrator of a live workspace get in.
 *
 * Skipped unless `ACTION_GUARD_TEST_DATABASE_URL` names a migrated database:
 *
 *   createdb apiome_guard
 *   node apiome-db/dist/cli.js migrate --database-url postgresql://localhost:5432/apiome_guard
 *   ACTION_GUARD_TEST_DATABASE_URL=postgresql://localhost:5432/apiome_guard \
 *     yarn workspace apiome-ui jest tests/action-guard-db.test.ts
 *
 * The suite creates its own workspaces and users and removes everything it wrote.
 * `tests/action-guard.test.ts` covers the same states without a database.
 */

import { randomUUID } from 'crypto';
import { afterAll, beforeAll, beforeEach, expect, jest, test } from '@jest/globals';
import { databaseSuite } from './helpers/database-suite';

// Skipped locally without the variable; required in CI (RCU-67, #7871).
const { url: DATABASE_URL, describeDb } = databaseSuite('ACTION_GUARD_TEST_DATABASE_URL');

jest.mock('next/headers', () => ({ cookies: jest.fn(), headers: jest.fn(() => null) }));
jest.mock('../lib/auth/admin-session', () => ({ verifyAdminSessionToken: jest.fn() }));
// The jest config no longer maps this module to a stub (RCU-67, #7871): mock it here, so each test
// signs in as the user it names (REL-7, #8094).
jest.mock('../lib/auth/server-session', () => ({ getAuthSession: jest.fn() }));
jest.mock('../lib/rest-auth', () => ({ REST_API_BASE_URL: 'http://rest.test/v1', createRestAuthHeaders: jest.fn() }));

type Guard = typeof import('../lib/auth/action-guard');
type Pool = { query: (sql: string, params?: unknown[]) => Promise<unknown>; end: () => Promise<void> };

const RUN = randomUUID().slice(0, 8);

/** The workspaces the suite creates, by lifecycle state. */
const TENANTS = { live: randomUUID(), disabled: randomUUID(), deleted: randomUUID() };

/** The users the suite creates, by their role in every workspace. */
const USERS = { active: randomUUID(), pending: randomUUID(), suspended: randomUUID(), admin: randomUUID() };

describeDb('the membership guard against PostgreSQL (#7806)', () => {
  let guard: Guard;
  let pool: Pool;
  let session: { getAuthSession: jest.Mock };

  /** Sign in as `userId`. */
  function signInAs(userId: string) {
    session.getAuthSession.mockResolvedValue({ user: { user_id: userId } } as never);
  }

  beforeAll(async () => {
    process.env.DATABASE_URL = DATABASE_URL;
    /* eslint-disable @typescript-eslint/no-require-imports */
    guard = require('../lib/auth/action-guard');
    pool = require('../lib/db/db');
    session = require('../lib/auth/server-session');
    /* eslint-enable @typescript-eslint/no-require-imports */

    for (const [role, id] of Object.entries(USERS)) {
      await pool.query(`INSERT INTO apiome.users (id, name, email, password) VALUES ($1, $2, $3, 'x')`, [
        id,
        `Guard ${role}`,
        `guard-${role}-${RUN}@example.test`,
      ]);
    }
    for (const [state, id] of Object.entries(TENANTS)) {
      await pool.query(
        `INSERT INTO apiome.tenants (id, name, slug, enabled, deleted_at)
         VALUES ($1, $2, $3, $4, CASE WHEN $5 THEN now() END)`,
        [id, `Guard ${state}`, `guard-${state}-${RUN}`, state !== 'disabled', state === 'deleted']
      );
      for (const status of ['active', 'pending', 'suspended'] as const) {
        await pool.query(`INSERT INTO apiome.tenant_users (tenant_id, user_id, status) VALUES ($1, $2, $3)`, [
          id,
          USERS[status],
          status,
        ]);
      }
      await pool.query(`INSERT INTO apiome.tenant_administrators (tenant_id, user_id) VALUES ($1, $2)`, [
        id,
        USERS.admin,
      ]);
    }
  });

  afterAll(async () => {
    if (!pool) return;
    await pool.query('DELETE FROM apiome.tenants WHERE id = ANY($1::uuid[])', [Object.values(TENANTS)]);
    await pool.query('DELETE FROM apiome.users WHERE id = ANY($1::uuid[])', [Object.values(USERS)]);
    await pool.end();
  });

  beforeEach(() => {
    session.getAuthSession.mockReset();
  });

  test('an active member, a pending invitee and an administrator of a live workspace get in', async () => {
    for (const userId of [USERS.active, USERS.pending, USERS.admin]) {
      signInAs(userId);
      await expect(guard.requireTenantMember(TENANTS.live)).resolves.toBeNull();
    }
    signInAs(USERS.admin);
    await expect(guard.requireTenantAdmin(TENANTS.live)).resolves.toBeNull();
    await expect(guard.tenantSlug(TENANTS.live)).resolves.toBe(`guard-live-${RUN}`);
  });

  test('a suspended member is refused as not found', async () => {
    signInAs(USERS.suspended);
    await expect(guard.requireTenantMember(TENANTS.live)).resolves.toBe(guard.NOT_FOUND);
    await expect(guard.requireTenantAdmin(TENANTS.live)).resolves.toBe(guard.NOT_FOUND);
  });

  test.each([['disabled'], ['deleted']] as const)(
    'a %s workspace refuses every member and its administrator, and has no slug',
    async (state) => {
      const tenantId = TENANTS[state];
      for (const userId of Object.values(USERS)) {
        signInAs(userId);
        await expect(guard.requireTenantMember(tenantId)).resolves.toBe(guard.NOT_FOUND);
        await expect(guard.requireTenantAdmin(tenantId)).resolves.toBe(guard.NOT_FOUND);
      }
      await expect(guard.tenantSlug(tenantId)).resolves.toBeNull();
    }
  );
});
