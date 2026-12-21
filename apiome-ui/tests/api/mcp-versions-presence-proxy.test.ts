/**
 * @jest-environment node
 *
 * RCU-50 (#7854): the MCP versions proxy forwards `cursor` / `limit` (the list used to stop at 200
 * silently), and the new presence-matrix proxy reads the server-computed grid.
 *
 * The tenant always comes from the session; the endpoint id must be a UUID; only the named query
 * parameters are forwarded, and only in their expected shapes; a signed-out caller is refused
 * before any upstream call; the upstream status (e.g. a cross-tenant 404) is kept.
 */

import { beforeEach, describe, expect, jest, test } from '@jest/globals';

const proxyRestGet = jest.fn<
  (user: unknown, path: string) => Promise<{ data: unknown; error: string | null; status: number }>
>();
const getAuthenticatedTenantContext = jest.fn<() => Promise<unknown>>();

jest.mock('@lib/primitives-api-proxy', () => ({
  getAuthenticatedTenantContext: () => getAuthenticatedTenantContext(),
  proxyRestGet: (user: unknown, path: string) => proxyRestGet(user, path),
}));

import { NextRequest } from 'next/server';
import { GET as getVersions } from '@/app/api/mcp/endpoints/[endpointId]/versions/route';
import { GET as getPresence } from '@/app/api/mcp/endpoints/[endpointId]/insight/presence/route';

const EP = '11111111-1111-4111-8111-111111111111';
const ctx = (endpointId: string) => ({ params: Promise.resolve({ endpointId }) });
const versionsRequest = (query = '') =>
  new NextRequest(`http://ui.test/api/mcp/endpoints/${EP}/versions${query}`);
const presenceRequest = (query = '') =>
  new Request(`http://ui.test/api/mcp/endpoints/${EP}/insight/presence${query}`);

beforeEach(() => {
  proxyRestGet.mockReset();
  proxyRestGet.mockResolvedValue({ data: { success: true }, error: null, status: 200 });
  getAuthenticatedTenantContext.mockReset();
  getAuthenticatedTenantContext.mockResolvedValue({
    ok: true,
    user: { user_id: 'u-1' },
    tenantSlug: 'acme',
  });
});

describe('the MCP versions proxy', () => {
  test('proxies the first page to the tenant-scoped REST route', async () => {
    const res = await getVersions(versionsRequest(), ctx(EP));
    expect(res.status).toBe(200);
    expect(proxyRestGet.mock.calls[0][1]).toBe(`/mcp/acme/endpoints/${EP}/versions`);
  });

  test('forwards cursor and limit, and nothing else', async () => {
    await getVersions(versionsRequest('?cursor=eyJrIjpbMV19&limit=50&tenant=other'), ctx(EP));
    expect(proxyRestGet.mock.calls[0][1]).toBe(
      `/mcp/acme/endpoints/${EP}/versions?limit=50&cursor=eyJrIjpbMV19`,
    );
  });

  test('rejects a malformed cursor or limit and a non-UUID id without calling upstream', async () => {
    expect((await getVersions(versionsRequest('?limit=abc'), ctx(EP))).status).toBe(400);
    expect((await getVersions(versionsRequest('?cursor=..%2Fadmin'), ctx(EP))).status).toBe(400);
    expect((await getVersions(versionsRequest(), ctx('../../admin'))).status).toBe(400);
    expect(proxyRestGet).not.toHaveBeenCalled();
  });

  test('refuses a signed-out caller before any upstream call', async () => {
    getAuthenticatedTenantContext.mockResolvedValue({ ok: false, error: 'Unauthorized', status: 401 });
    const res = await getVersions(versionsRequest('?cursor=abc'), ctx(EP));
    expect(res.status).toBe(401);
    expect(proxyRestGet).not.toHaveBeenCalled();
  });

  test('keeps the upstream error status (another tenant reads as 404)', async () => {
    proxyRestGet.mockResolvedValue({ data: null, error: 'MCP endpoint not found', status: 404 });
    const res = await getVersions(versionsRequest(), ctx(EP));
    expect(res.status).toBe(404);
    expect(await res.json()).toEqual({ success: false, error: 'MCP endpoint not found' });
  });
});

describe('the MCP presence-matrix proxy', () => {
  test('proxies to the tenant-scoped REST presence route', async () => {
    const grid = { success: true, columns: [], rows: [], truncated: false };
    proxyRestGet.mockResolvedValue({ data: grid, error: null, status: 200 });
    const res = await getPresence(presenceRequest(), ctx(EP));
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual(grid);
    expect(proxyRestGet.mock.calls[0][1]).toBe(`/mcp/acme/endpoints/${EP}/insight/presence`);
  });

  test('forwards an integer limit only', async () => {
    await getPresence(presenceRequest('?limit=500&tenant=other'), ctx(EP));
    expect(proxyRestGet.mock.calls[0][1]).toBe(`/mcp/acme/endpoints/${EP}/insight/presence?limit=500`);
    expect((await getPresence(presenceRequest('?limit=1;drop'), ctx(EP))).status).toBe(400);
    expect((await getPresence(presenceRequest(), ctx('nope'))).status).toBe(400);
    expect(proxyRestGet).toHaveBeenCalledTimes(1);
  });

  test('refuses a signed-out caller before any upstream call', async () => {
    getAuthenticatedTenantContext.mockResolvedValue({ ok: false, error: 'Unauthorized', status: 401 });
    expect((await getPresence(presenceRequest(), ctx(EP))).status).toBe(401);
    expect(proxyRestGet).not.toHaveBeenCalled();
  });

  test('keeps the upstream error status (another tenant reads as 404)', async () => {
    proxyRestGet.mockResolvedValue({ data: null, error: 'MCP endpoint not found', status: 404 });
    expect((await getPresence(presenceRequest(), ctx(EP))).status).toBe(404);
  });
});
