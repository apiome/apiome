/**
 * @jest-environment node
 */
/**
 * `getAuthenticatedTenantContext` — the opening check of the `/api/*` proxy routes (#7806).
 *
 * A signed-out caller is 401, a session without a workspace is 400, and a missing, soft-deleted
 * (hidden by `getTenantById`) or disabled workspace is 404, so "Disable tenant" in the admin console
 * stops the proxy routes as well as the server actions. A member past a workspace's two-factor
 * deadline is 403 (RCU-21, #7825).
 */

import { beforeEach, describe, expect, jest, test } from '@jest/globals';

jest.mock('@lib/auth/server-session', () => ({ getAuthSession: jest.fn() }));
jest.mock('@lib/db/helper', () => ({ getTenantById: jest.fn() }));
jest.mock('@lib/rest-auth', () => ({
  REST_API_BASE_URL: 'http://rest.test/v1',
  createRestAuthHeaders: () => ({ Authorization: 'Bearer t' }),
}));

import { getAuthSession } from '@lib/auth/server-session';
import { getTenantById } from '@lib/db/helper';
import { getAuthenticatedTenantContext, TWO_FACTOR_REQUIRED_ERROR } from '@lib/primitives-api-proxy';

const mockSession = getAuthSession as unknown as jest.Mock;
const mockTenant = getTenantById as unknown as jest.Mock;

const USER = { user_id: 'user-1', current_tenant_id: 'tenant-1' };

beforeEach(() => {
  mockSession.mockReset();
  mockTenant.mockReset();
});

describe('getAuthenticatedTenantContext', () => {
  test('refuses a signed-out caller with 401 without reading the workspace', async () => {
    mockSession.mockResolvedValue(null as never);
    await expect(getAuthenticatedTenantContext()).resolves.toEqual({ ok: false, status: 401, error: 'Unauthorized' });
    expect(mockTenant).not.toHaveBeenCalled();
  });

  test('refuses a session with no workspace selected with 400', async () => {
    mockSession.mockResolvedValue({ user: { user_id: 'user-1' } } as never);
    await expect(getAuthenticatedTenantContext()).resolves.toMatchObject({ ok: false, status: 400 });
  });

  // RCU-21 (#7825): a member past a workspace's two-factor deadline is refused before any read.
  test('refuses a two-factor-overdue session with 403 without reading the workspace', async () => {
    mockSession.mockResolvedValue({ user: USER, twoFactorOverdue: true } as never);
    await expect(getAuthenticatedTenantContext()).resolves.toEqual({
      ok: false,
      status: 403,
      error: TWO_FACTOR_REQUIRED_ERROR,
    });
    expect(mockTenant).not.toHaveBeenCalled();
  });

  test('answers a session that owes nothing (twoFactorOverdue false)', async () => {
    mockSession.mockResolvedValue({ user: USER, twoFactorOverdue: false } as never);
    mockTenant.mockResolvedValue({ id: 'tenant-1', slug: 'acme', enabled: true } as never);
    await expect(getAuthenticatedTenantContext()).resolves.toMatchObject({ ok: true, tenantSlug: 'acme' });
  });

  test('answers a live workspace with its slug', async () => {
    mockSession.mockResolvedValue({ user: USER } as never);
    mockTenant.mockResolvedValue({ id: 'tenant-1', slug: 'acme', enabled: true } as never);
    await expect(getAuthenticatedTenantContext()).resolves.toEqual({ ok: true, user: USER, tenantSlug: 'acme' });
  });

  test('refuses a disabled workspace as not found', async () => {
    mockSession.mockResolvedValue({ user: USER } as never);
    mockTenant.mockResolvedValue({ id: 'tenant-1', slug: 'acme', enabled: false } as never);
    await expect(getAuthenticatedTenantContext()).resolves.toEqual({
      ok: false,
      status: 404,
      error: 'Tenant not found',
    });
  });

  test('refuses a missing or soft-deleted workspace as not found', async () => {
    mockSession.mockResolvedValue({ user: USER } as never);
    mockTenant.mockResolvedValue(null as never);
    await expect(getAuthenticatedTenantContext()).resolves.toMatchObject({ ok: false, status: 404 });
  });
});
