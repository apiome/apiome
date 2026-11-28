/**
 * @jest-environment node
 */
/**
 * The BFF of **Serve pacts as a mock** — PFX-9.7 (#7325): `PUT /api/pact/stubs/[provider]/[name]`.
 *
 * * a bad provider or name, an unknown field or value is a 400 naming it — REST is not called;
 * * a checked body is forwarded as the signed-in user to the workspace's own path;
 * * REST's refusal keeps its status; no session (401) stops before REST.
 */

import { NextResponse } from 'next/server';

const forwarded: Array<{ url: string; method: string; body?: unknown }> = [];
let restAnswer: () => { status: number; body: unknown } = () => ({
  status: 200,
  body: { ok: true },
});
let tenant: { user: { user_id: string }; slug: string } | { error: NextResponse } = {
  user: { user_id: 'u-1' },
  slug: 'acme',
};

jest.mock('@lib/connectors-proxy', () => ({
  resolveConnectorTenant: async () => tenant,
  tenantUrl: (slug: string, path: string) =>
    `http://rest/v1/tenants/${slug}${path.startsWith('/') ? '' : '/'}${path}`,
  forwardConnectorRequest: async (url: string, init: { method: string; body?: unknown }) => {
    forwarded.push({ url, method: init.method, body: init.body });
    const answer = restAnswer();
    return NextResponse.json(answer.body, { status: answer.status });
  },
}));
jest.mock('@lib/rest-auth', () => ({
  createRestAuthHeaders: () => ({ Authorization: 'Bearer session' }),
  REST_API_BASE_URL: 'http://rest/v1',
}));

import { PUT } from '../src/app/api/pact/stubs/[provider]/[name]/route';

async function put(body: unknown) {
  const { NextRequest } = await import('next/server');
  return new NextRequest('http://localhost/api/pact/stubs/x/main', {
    method: 'PUT',
    body: typeof body === 'string' ? body : JSON.stringify(body),
  });
}

const params = (provider: string, name: string) => ({
  params: Promise.resolve({ provider, name }),
});
const BODY = { sources: [{ kind: 'main' }], fallback: 'not-implemented' };

beforeEach(() => {
  forwarded.length = 0;
  restAnswer = () => ({ status: 200, body: { ok: true } });
  tenant = { user: { user_id: 'u-1' }, slug: 'acme' };
});

describe('PUT /api/pact/stubs/[provider]/[name]', () => {
  it('forwards a checked body to the workspace path, encoding the provider', async () => {
    const answer = await PUT(await put(BODY), params('Billing Service', 'main'));
    expect(answer.status).toBe(200);
    expect(forwarded).toEqual([
      {
        url: 'http://rest/v1/tenants/acme/pact-stubs/Billing%20Service/main',
        method: 'PUT',
        body: BODY,
      },
    ]);
  });

  it.each([
    [params('', 'main'), BODY, 'The provider is missing.'],
    [params('x', 'Main'), BODY, 'A stub name is 1–63 lowercase letters, digits and dashes.'],
    [params('x', 'main'), { ...BODY, extra: true }, 'Unsupported field extra.'],
    [
      params('x', 'main'),
      { sources: [{ kind: 'tag' }], fallback: 'spec' },
      'Source 1: kind must be one of main, deployed, version.',
    ],
    [params('x', 'main'), 'not json', 'The body must be a JSON object.'],
  ])('refuses a bad request without calling REST', async (route, body, error) => {
    const answer = await PUT(await put(body), route);
    expect(answer.status).toBe(400);
    expect(await answer.json()).toEqual({ success: false, error });
    expect(forwarded).toEqual([]);
  });

  it('keeps REST’s refusal and stops without a session', async () => {
    restAnswer = () => ({
      status: 403,
      body: { success: false, error: 'Missing permission: pacts:create' },
    });
    expect((await PUT(await put(BODY), params('x', 'main'))).status).toBe(403);
    tenant = { error: NextResponse.json({ success: false, error: 'Sign in' }, { status: 401 }) };
    forwarded.length = 0;
    expect((await PUT(await put(BODY), params('x', 'main'))).status).toBe(401);
    expect(forwarded).toEqual([]);
  });
});
