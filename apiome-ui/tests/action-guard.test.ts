/**
 * lib/auth/action-guard — the checks every server action opens with.
 *
 * Each check must refuse a signed-out caller, treat a resource outside the caller's workspaces as
 * not found, take role grants from apiome-rest and fail closed when REST cannot answer.
 */

import { describe, test, expect, jest, beforeEach } from '@jest/globals';

// The session this suite scripts (RCU-67, #7871: server tests no longer get it implicitly).
jest.mock('../lib/auth/server-session', () => jest.requireActual('./__mocks__/server-session'));

jest.mock('../lib/db/db', () => ({ query: jest.fn() }));
jest.mock('../lib/rest-auth', () => ({
  REST_API_BASE_URL: 'http://rest.test/v1',
  createRestAuthHeaders: jest.fn(() => ({ Authorization: 'Bearer test' })),
}));
jest.mock('next/headers', () => ({ cookies: jest.fn() }));
jest.mock('../lib/auth/admin-session', () => ({ verifyAdminSessionToken: jest.fn() }));

import * as guard from '../lib/auth/action-guard';
import * as dbModule from '../lib/db/db';
import * as sessionModule from '../lib/auth/server-session';
import * as headersModule from 'next/headers';
import * as adminSessionModule from '../lib/auth/admin-session';

const db = dbModule as unknown as { query: jest.Mock };
const session = sessionModule as unknown as { getAuthSession: jest.Mock };
const headers = headersModule as unknown as { cookies: jest.Mock };
const adminSession = adminSessionModule as unknown as { verifyAdminSessionToken: jest.Mock };
const fetchMock = jest.fn<typeof fetch>();

/** Sign in as user-1 with tenant-1 selected. */
function signIn() {
  session.getAuthSession.mockResolvedValue({ user: { user_id: 'user-1', current_tenant_id: 'tenant-1' } } as never);
}

/** A workspace's lifecycle state in the stub. */
type TenantState = 'live' | 'disabled' | 'deleted';

/**
 * Answer the guard's queries: user-1 is a member of `memberOf` (with `memberStatus`), an
 * administrator of `adminOf`, the workspaces are in `tenantStates` (default live), and resources
 * resolve to `resourceTenant`.
 *
 * The membership, administrator and slug statements are answered by honouring only the filters the
 * SQL itself spells out — suspended rows, soft-deleted and disabled workspaces — so a statement that
 * forgets a filter lets that state through and the tests below catch it (#7806).
 */
function stubDb({
  memberOf = ['tenant-1'],
  memberStatus = 'active' as 'active' | 'pending' | 'suspended',
  adminOf = [] as string[],
  tenantStates = {} as Record<string, TenantState>,
  resourceTenant = 'tenant-1' as string | null,
} = {}) {
  db.query.mockImplementation(async (sql: unknown, params: unknown) => {
    const text = String(sql);
    const [first] = params as unknown[];
    const tenant = String(first);
    const state = tenantStates[tenant] ?? 'live';
    // A statement sees a workspace unless it filters that workspace's state out.
    const tenantVisible =
      state === 'live' ||
      (state === 'deleted' && !text.includes('deleted_at IS NULL')) ||
      (state === 'disabled' && !/\bt\.enabled\b/.test(text));
    const one = (yes: boolean) => ({ rows: yes ? [{ '?column?': 1 }] : [] });
    if (text.includes('apiome.tenant_users tu')) {
      const memberCounts =
        memberOf.includes(tenant) && !(memberStatus === 'suspended' && text.includes("tu.status <> 'suspended'"));
      return one(tenantVisible && (memberCounts || adminOf.includes(tenant)));
    }
    if (text.includes('JOIN apiome.tenant_administrators ta')) return one(tenantVisible && adminOf.includes(tenant));
    if (text.includes('SELECT t.slug')) return { rows: tenantVisible ? [{ slug: 'acme' }] : [] };
    return { rows: resourceTenant ? [{ tenant_id: resourceTenant, project_id: 'proj-1', found: 1 }] : [] };
  });
}

/** apiome-rest answers `permissions/me` with these grants. */
function grants(body: guard.TenantGrants, status = 200) {
  fetchMock.mockResolvedValue({ ok: status === 200, status, json: async () => body } as Response);
}

beforeEach(() => {
  db.query.mockReset();
  session.getAuthSession.mockReset();
  session.getAuthSession.mockResolvedValue(null as never);
  fetchMock.mockReset();
  global.fetch = fetchMock as unknown as typeof fetch;
  headers.cookies.mockReset();
  adminSession.verifyAdminSessionToken.mockReset();
});

describe('requireSelf', () => {
  test('refuses a signed-out caller', async () => {
    await expect(guard.requireSelf('user-1')).resolves.toBe(guard.UNAUTHORIZED);
  });

  test("refuses another user's id", async () => {
    signIn();
    await expect(guard.requireSelf('user-2')).resolves.toBe(guard.UNAUTHORIZED);
  });

  test('allows the caller', async () => {
    signIn();
    await expect(guard.requireSelf('user-1')).resolves.toBeNull();
  });

  test('requireSelfOrNobody allows an absent user only when signed in', async () => {
    await expect(guard.requireSelfOrNobody(undefined)).resolves.toBe(guard.UNAUTHORIZED);
    signIn();
    await expect(guard.requireSelfOrNobody(null)).resolves.toBeNull();
    await expect(guard.requireSelfOrNobody('user-2')).resolves.toBe(guard.UNAUTHORIZED);
  });
});

// RCU-21 (#7825): a session past a workspace's two-factor deadline has no caller, so every guard
// refuses it as signed out — before it reads anything.
describe('a two-factor-overdue session', () => {
  function signInOverdue() {
    session.getAuthSession.mockResolvedValue({
      user: { user_id: 'user-1', current_tenant_id: 'tenant-1' },
      twoFactorOverdue: true,
    } as never);
  }

  test('has no caller', async () => {
    signInOverdue();
    await expect(guard.getActionCaller()).resolves.toBeNull();
  });

  test('is refused by every guard without a query or a REST call', async () => {
    signInOverdue();
    stubDb({ adminOf: ['tenant-1'] });
    grants({ is_admin: true });
    await expect(guard.requireSignedIn()).resolves.toBe(guard.UNAUTHORIZED);
    await expect(guard.requireSelf('user-1')).resolves.toBe(guard.UNAUTHORIZED);
    await expect(guard.requireTenantMember('tenant-1')).resolves.toBe(guard.UNAUTHORIZED);
    await expect(guard.requireTenantAdmin('tenant-1')).resolves.toBe(guard.UNAUTHORIZED);
    await expect(guard.requireTenantPermission('tenant-1', 'projects:edit')).resolves.toBe(guard.UNAUTHORIZED);
    expect(db.query).not.toHaveBeenCalled();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  test('a session that owes nothing keeps its caller', async () => {
    session.getAuthSession.mockResolvedValue({
      user: { user_id: 'user-1', current_tenant_id: 'tenant-1' },
      twoFactorOverdue: false,
    } as never);
    await expect(guard.getActionCaller()).resolves.toMatchObject({ userId: 'user-1', tenantId: 'tenant-1' });
  });
});

describe('requireTenantMember', () => {
  test('refuses a signed-out caller without querying', async () => {
    await expect(guard.requireTenantMember('tenant-1')).resolves.toBe(guard.UNAUTHORIZED);
    expect(db.query).not.toHaveBeenCalled();
  });

  test('reports a workspace the caller is not in as not found', async () => {
    signIn();
    stubDb();
    await expect(guard.requireTenantMember('tenant-2')).resolves.toBe(guard.NOT_FOUND);
  });

  test('reports an unresolved resource as not found', async () => {
    signIn();
    await expect(guard.requireTenantMember(null)).resolves.toBe(guard.NOT_FOUND);
  });

  test('allows a member', async () => {
    signIn();
    stubDb();
    await expect(guard.requireTenantMember('tenant-1')).resolves.toBeNull();
  });
});

describe('requireTenantAdmin', () => {
  test('refuses a member who is not an administrator', async () => {
    signIn();
    stubDb();
    await expect(guard.requireTenantAdmin('tenant-1')).resolves.toBe(guard.forbidden('tenant:admin'));
  });

  test('allows an administrator', async () => {
    signIn();
    stubDb({ adminOf: ['tenant-1'] });
    await expect(guard.requireTenantAdmin('tenant-1')).resolves.toBeNull();
  });

  test('says not found for a workspace the caller is not in', async () => {
    signIn();
    // An administrator elsewhere (tenant-2) is not in tenant-3.
    stubDb({ adminOf: ['tenant-2'] });
    await expect(guard.requireTenantAdmin('tenant-3')).resolves.toBe(guard.NOT_FOUND);
  });
});

describe('locked-out states (#7806)', () => {
  test('a suspended member is refused as not found', async () => {
    signIn();
    stubDb({ memberStatus: 'suspended' });
    await expect(guard.requireTenantMember('tenant-1')).resolves.toBe(guard.NOT_FOUND);
  });

  test('a pending member still counts, as in apiome-rest', async () => {
    signIn();
    stubDb({ memberStatus: 'pending' });
    await expect(guard.requireTenantMember('tenant-1')).resolves.toBeNull();
  });

  test('an administrator whose member row is suspended still counts as an administrator', async () => {
    signIn();
    stubDb({ memberStatus: 'suspended', adminOf: ['tenant-1'] });
    await expect(guard.requireTenantMember('tenant-1')).resolves.toBeNull();
    await expect(guard.requireTenantAdmin('tenant-1')).resolves.toBeNull();
  });

  test.each<[TenantState]>([['disabled'], ['deleted']])(
    'a %s workspace refuses its members and administrators',
    async (state) => {
      signIn();
      stubDb({ adminOf: ['tenant-1'], tenantStates: { 'tenant-1': state } });
      await expect(guard.requireTenantMember('tenant-1')).resolves.toBe(guard.NOT_FOUND);
      await expect(guard.requireTenantAdmin('tenant-1')).resolves.toBe(guard.NOT_FOUND);
      await expect(guard.requireTenantPermission('tenant-1', 'projects:edit')).resolves.toBe(guard.NOT_FOUND);
      expect(fetchMock).not.toHaveBeenCalled();
    }
  );

  test.each<[TenantState]>([['disabled'], ['deleted']])('a %s workspace has no slug', async (state) => {
    stubDb({ tenantStates: { 'tenant-1': state } });
    await expect(guard.tenantSlug('tenant-1')).resolves.toBeNull();
  });

  test('the administrator check alone refuses a disabled workspace', async () => {
    signIn();
    // Membership passes (stubbed live), but the administrator statement must filter the state itself.
    db.query.mockImplementation(async (sql: unknown) => {
      const text = String(sql);
      if (text.includes('apiome.tenant_users tu')) return { rows: [{ '?column?': 1 }] };
      if (text.includes('JOIN apiome.tenant_administrators ta')) {
        return { rows: /\bt\.enabled\b/.test(text) && text.includes('deleted_at IS NULL') ? [] : [{ '?column?': 1 }] };
      }
      return { rows: [] };
    });
    await expect(guard.requireTenantAdmin('tenant-1')).resolves.toBe(guard.forbidden('tenant:admin'));
  });

  test('a live workspace still answers its slug', async () => {
    stubDb();
    await expect(guard.tenantSlug('tenant-1')).resolves.toBe('acme');
  });
});

describe('requireTenantPermission', () => {
  test('refuses a member without the grant', async () => {
    signIn();
    stubDb();
    grants({ is_admin: false, permissions: ['api_keys:view'] });
    await expect(guard.requireTenantPermission('tenant-1', 'api_keys:delete')).resolves.toBe(
      guard.forbidden('api_keys:delete')
    );
    expect(fetchMock).toHaveBeenCalledWith(
      'http://rest.test/v1/access/acme/permissions/me',
      expect.objectContaining({ cache: 'no-store' })
    );
  });

  test('allows a member holding the grant, and a tenant administrator', async () => {
    signIn();
    stubDb();
    grants({ permissions: ['api_keys:delete'] });
    await expect(guard.requireTenantPermission('tenant-1', 'api_keys:delete')).resolves.toBeNull();
    grants({ is_admin: true, permissions: [] });
    await expect(guard.requireTenantPermission('tenant-1', 'versions:publish')).resolves.toBeNull();
  });

  test('does not ask REST about a workspace the caller is not in', async () => {
    signIn();
    stubDb();
    await expect(guard.requireTenantPermission('tenant-2', 'api_keys:delete')).resolves.toBe(guard.NOT_FOUND);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  test.each([
    ['REST answers an error status', () => grants({ is_admin: true }, 503)],
    ['REST is unreachable', () => fetchMock.mockRejectedValue(new Error('ECONNREFUSED'))],
  ])('fails closed when %s', async (_case, arrange) => {
    signIn();
    stubDb();
    arrange();
    await expect(guard.requireTenantPermission('tenant-1', 'projects:create')).resolves.toBe(
      guard.forbidden('projects:create')
    );
  });

  test('gives up on a REST service that never answers, and fails closed (RCU-35)', async () => {
    signIn();
    stubDb();
    const deadline = new AbortController();
    const timeout = jest.spyOn(AbortSignal, 'timeout').mockReturnValue(deadline.signal);
    // Hangs until the request's own signal aborts it, as a real fetch does.
    fetchMock.mockImplementation(
      (_url, init) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(new Error('TimeoutError')));
          deadline.abort();
        })
    );
    try {
      await expect(guard.requireTenantPermission('tenant-1', 'projects:create')).resolves.toBe(
        guard.forbidden('projects:create')
      );
      expect(timeout).toHaveBeenCalledWith(5_000);
    } finally {
      timeout.mockRestore();
    }
  });
});

describe('requireSuperAdmin', () => {
  test('allows a verified admin_session cookie', async () => {
    headers.cookies.mockResolvedValue({ get: () => ({ value: 'signed' }) } as never);
    adminSession.verifyAdminSessionToken.mockReturnValue(true as never);
    await expect(guard.requireSuperAdmin()).resolves.toBeNull();
  });

  test('refuses a missing or forged cookie — a user session is not enough', async () => {
    signIn();
    headers.cookies.mockResolvedValue({ get: () => undefined } as never);
    adminSession.verifyAdminSessionToken.mockReturnValue(false as never);
    await expect(guard.requireSuperAdmin()).resolves.toBe(guard.UNAUTHORIZED);
  });

  test('refuses when cookies cannot be read', async () => {
    headers.cookies.mockRejectedValue(new Error('outside a request') as never);
    await expect(guard.requireSuperAdmin()).resolves.toBe(guard.UNAUTHORIZED);
  });
});

describe('tenant resolvers', () => {
  test('resolve a resource to its workspace', async () => {
    stubDb({ resourceTenant: 'tenant-9' });
    await expect(guard.tenantOfVersion('v-1')).resolves.toBe('tenant-9');
    await expect(guard.tenantOfApiKey('k-1')).resolves.toBe('tenant-9');
    await expect(guard.versionScope('v-1')).resolves.toEqual({ tenantId: 'tenant-9', projectId: 'proj-1' });
  });

  test('resolve a missing, empty or malformed id to null', async () => {
    stubDb({ resourceTenant: null });
    await expect(guard.tenantOfClass('c-gone')).resolves.toBeNull();
    await expect(guard.tenantOfProject('')).resolves.toBeNull();
    await expect(guard.tenantOfApiKey(42)).resolves.toBeNull();
    db.query.mockRejectedValue(new Error('invalid input syntax for type uuid') as never);
    await expect(guard.tenantOfClass('not-a-uuid')).resolves.toBeNull();
  });

  test('tenantOfClasses needs every class found, all in one workspace', async () => {
    db.query.mockResolvedValue({ rows: [{ tenant_id: 'tenant-1', found: 2 }] } as never);
    await expect(guard.tenantOfClasses(['c-1', 'c-2'])).resolves.toBe('tenant-1');
    db.query.mockResolvedValue({ rows: [{ tenant_id: 'tenant-1', found: 1 }] } as never);
    await expect(guard.tenantOfClasses(['c-1', 'c-missing'])).resolves.toBeNull();
    db.query.mockResolvedValue({
      rows: [
        { tenant_id: 'tenant-1', found: 2 },
        { tenant_id: 'tenant-2', found: 2 },
      ],
    } as never);
    await expect(guard.tenantOfClasses(['c-1', 'c-other'])).resolves.toBeNull();
    await expect(guard.tenantOfClasses([])).resolves.toBeNull();
    await expect(guard.tenantOfClasses('c-1')).resolves.toBeNull();
  });
});
