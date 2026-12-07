/**
 * The Tenants page's membership writes — #7807.
 *
 * Each goes to `/api/access/members…` (apiome-rest, which keeps the seat limit, the access
 * ledger, the offboarding cleanup and the last administrator) and names its tenant in the
 * `x-apiome-tenant-id` header, because the drawer can manage a tenant other than the current one.
 */

import {
  addTenantMember,
  grantTenantAdministrator,
  removeTenantMember,
  revokeTenantAdministrator,
} from '@/app/components/ade/tenants/tenantMembersApi';
import { ACCESS_TENANT_HEADER } from '@lib/access-tenant';

const TENANT = '22222222-2222-4222-8222-222222222222';

const fetchMock = jest.fn();

/** A proxy answer in its `{success, data | error, code?}` envelope. */
function answer(status: number, body?: unknown) {
  return { status, json: async () => body };
}

beforeEach(() => {
  fetchMock.mockReset();
  global.fetch = fetchMock as unknown as typeof fetch;
});

function lastCall(): { url: string; init: RequestInit & { headers: Record<string, string> } } {
  const [url, init] = fetchMock.mock.calls[fetchMock.mock.calls.length - 1];
  return { url, init };
}

describe('tenantMembersApi', () => {
  it('adds a member through the seat-checked invite and returns their id', async () => {
    fetchMock.mockResolvedValue(
      answer(200, { success: true, data: { user_id: 'u-grace', email: 'grace@example.com' } }),
    );
    await expect(addTenantMember(TENANT, '  Grace@Example.com ')).resolves.toBe('u-grace');
    const { url, init } = lastCall();
    expect(url).toBe('/api/access/members');
    expect(init.method).toBe('POST');
    expect(init.headers[ACCESS_TENANT_HEADER]).toBe(TENANT);
    expect(init.headers['Content-Type']).toBe('application/json');
    expect(JSON.parse(String(init.body))).toEqual({ email: 'Grace@Example.com' });
  });

  it('carries the seat refusal’s machine code', async () => {
    fetchMock.mockResolvedValue(
      answer(403, { success: false, error: 'No seats', code: 'license-seats-exhausted' }),
    );
    await expect(addTenantMember(TENANT, 'grace@example.com')).rejects.toThrow(
      'No seats [license-seats-exhausted]',
    );
  });

  it('grants and revokes the administrator flag by user id', async () => {
    fetchMock.mockResolvedValue(answer(200, { success: true, data: { is_admin: true } }));
    await grantTenantAdministrator(TENANT, 'u/linus');
    expect(lastCall().url).toBe('/api/access/members/u%2Flinus/administrator');
    expect(lastCall().init.method).toBe('PUT');
    expect(lastCall().init.headers[ACCESS_TENANT_HEADER]).toBe(TENANT);

    fetchMock.mockResolvedValue(answer(204));
    await revokeTenantAdministrator(TENANT, 'u-linus');
    expect(lastCall().url).toBe('/api/access/members/u-linus/administrator');
    expect(lastCall().init.method).toBe('DELETE');
  });

  it('offboards a member in one call', async () => {
    fetchMock.mockResolvedValue(answer(204));
    await removeTenantMember(TENANT, 'u-linus');
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(lastCall().url).toBe('/api/access/members/u-linus');
    expect(lastCall().init.method).toBe('DELETE');
    expect(lastCall().init.headers[ACCESS_TENANT_HEADER]).toBe(TENANT);
  });

  it('throws the server’s sentence when the last administrator would go', async () => {
    fetchMock.mockResolvedValue(
      answer(409, { success: false, error: "This is the workspace's only administrator." }),
    );
    await expect(removeTenantMember(TENANT, 'u-ada')).rejects.toThrow(/only administrator/);
  });
});
