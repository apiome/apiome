/**
 * @jest-environment node
 *
 * `/api/access/*` acting in a named tenant — #7807.
 *
 * The Tenants page manages every workspace the viewer administers, so its membership writes
 * name the tenant in `x-apiome-tenant-id`. The proxy only turns that id into a slug — apiome-rest
 * authorizes the signed-in user against the slug — so what this suite pins is that the slug in
 * the forwarded URL is the named tenant's, that a request without the header still acts in the
 * session's current tenant, and that a signed-out caller, a malformed id or an unknown tenant is
 * refused before anything reaches REST.
 */

const getAuthSession = jest.fn();
jest.mock('@lib/auth/server-session', () => ({ getAuthSession: () => getAuthSession() }));

const getTenantById = jest.fn();
jest.mock('@lib/db/helper', () => ({ getTenantById: (id: string) => getTenantById(id) }));

jest.mock('@lib/rest-auth', () => ({ getJwtSigningSecret: () => 'test-secret' }));

import { NextRequest } from 'next/server';
import { DELETE, PUT } from '../src/app/api/access/[...path]/route';
import { ACCESS_TENANT_HEADER } from '@lib/access-tenant';

const CURRENT = '11111111-1111-4111-8111-111111111111';
const OTHER = '22222222-2222-4222-8222-222222222222';
const SLUGS: Record<string, string> = { [CURRENT]: 'acme', [OTHER]: 'globex' };

const fetchMock = jest.fn();

const ctx = (path: string[]) => ({ params: Promise.resolve({ path }) });

function request(method: string, headers: Record<string, string> = {}) {
  return new NextRequest('http://localhost/api/access/members/u-9', { method, headers });
}

beforeEach(() => {
  getAuthSession.mockReset();
  getAuthSession.mockResolvedValue({
    user: { user_id: 'u-ada', email: 'ada@example.com', name: 'Ada', current_tenant_id: CURRENT },
  });
  getTenantById.mockReset();
  getTenantById.mockImplementation(async (id: string) => (SLUGS[id] ? { id, slug: SLUGS[id] } : null));
  fetchMock.mockReset();
  // FastAPI labels its empty 204 `application/json`; the proxy must not read a body from it.
  fetchMock.mockResolvedValue(
    new Response(null, { status: 204, headers: { 'content-type': 'application/json' } }),
  );
  global.fetch = fetchMock as unknown as typeof fetch;
});

describe('/api/access/* with a named tenant', () => {
  it('forwards to the named tenant’s slug, not the current one', async () => {
    const response = await DELETE(
      request('DELETE', { [ACCESS_TENANT_HEADER]: OTHER }),
      ctx(['members', 'u-9']),
    );
    expect(response.status).toBe(204);
    expect(getTenantById).toHaveBeenCalledWith(OTHER);
    expect(fetchMock.mock.calls[0][0]).toMatch(/\/access\/globex\/members\/u-9$/);
    expect(fetchMock.mock.calls[0][1].method).toBe('DELETE');
    // The viewer is still who signs the call: REST decides whether they may act in globex.
    expect(fetchMock.mock.calls[0][1].headers.Authorization).toMatch(/^Bearer /);
  });

  it('answers an empty 204 even when REST labels it with no content type', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }));
    const response = await DELETE(
      request('DELETE', { [ACCESS_TENANT_HEADER]: OTHER }),
      ctx(['members', 'u-9', 'administrator']),
    );
    expect(response.status).toBe(204);
  });

  it('acts in the session’s current tenant without the header', async () => {
    await PUT(request('PUT'), ctx(['members', 'u-9', 'administrator']));
    expect(fetchMock.mock.calls[0][0]).toMatch(/\/access\/acme\/members\/u-9\/administrator$/);
  });

  it('refuses a signed-out caller before any lookup', async () => {
    getAuthSession.mockResolvedValue(null);
    const response = await DELETE(
      request('DELETE', { [ACCESS_TENANT_HEADER]: OTHER }),
      ctx(['members', 'u-9']),
    );
    expect(response.status).toBe(401);
    expect(getTenantById).not.toHaveBeenCalled();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('refuses a tenant id that is not a UUID', async () => {
    const response = await DELETE(
      request('DELETE', { [ACCESS_TENANT_HEADER]: "x' OR 1=1" }),
      ctx(['members', 'u-9']),
    );
    expect(response.status).toBe(400);
    expect(getTenantById).not.toHaveBeenCalled();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('refuses a tenant that does not exist', async () => {
    const response = await DELETE(
      request('DELETE', { [ACCESS_TENANT_HEADER]: '33333333-3333-4333-8333-333333333333' }),
      ctx(['members', 'u-9']),
    );
    expect(response.status).toBe(404);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('passes a REST refusal through, so the page can show it', async () => {
    fetchMock.mockResolvedValue(
      Response.json(
        { detail: "This is the workspace's only administrator. Make someone else an administrator first." },
        { status: 409 },
      ),
    );
    const response = await DELETE(
      request('DELETE', { [ACCESS_TENANT_HEADER]: OTHER }),
      ctx(['members', 'u-9', 'administrator']),
    );
    expect(response.status).toBe(409);
    expect((await response.json()).error).toMatch(/only administrator/);
  });
});
