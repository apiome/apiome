/**
 * @jest-environment node
 */
/**
 * The BFF of **Generate a pact from a mock** — PFX-9.3 (#7321): `/api/pact/from-mock/sessions`,
 * `…/sessions/[sessionId]`, `…/generate` and `…/links`.
 *
 * * an unknown parameter or field is a 400 naming it — REST is not called;
 * * a checked call is forwarded as the signed-in user to the workspace's own path, never a tenant
 *   the browser names;
 * * REST's refusal keeps its status, its message and — for a generation — its code;
 * * a capture URL comes back on the mock address this deployment shows;
 * * no session (401) and no workspace (403) stop before REST.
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
  tenantUrl: (slug: string, path: string) => `http://rest/v1/tenants/${slug}/${path}`,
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

import { GET as listSessions } from '../src/app/api/pact/from-mock/sessions/route';
import { DELETE as deleteSession } from '../src/app/api/pact/from-mock/sessions/[sessionId]/route';
import { POST as generate } from '../src/app/api/pact/from-mock/generate/route';
import { POST as createLink } from '../src/app/api/pact/from-mock/links/route';

const SESSION = '8c7b2f4e-1d2a-4c3b-9e8f-0a1b2c3d4e5f';
const BASE = 'http://rest/v1/tenants/acme';
const LINK = {
  project: 'billing-api',
  version: '2.7.0',
  consumer: 'Orders UI',
  consumer_version: '3.4.0',
};
const realFetch = global.fetch;

async function request(url: string, body?: unknown, method = 'POST') {
  const { NextRequest } = await import('next/server');
  return new NextRequest(`http://localhost${url}`, {
    method,
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
}

/** The direct REST calls `answerWithRestCall` makes (generate, links). */
function installRest() {
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    forwarded.push({
      url: String(input),
      method: init?.method ?? 'GET',
      body: init?.body ? JSON.parse(String(init.body)) : undefined,
    });
    const answer = restAnswer();
    return {
      ok: answer.status < 400,
      status: answer.status,
      json: async () => answer.body,
    } as Response;
  }) as unknown as typeof fetch;
}

beforeEach(() => {
  forwarded.length = 0;
  restAnswer = () => ({ status: 200, body: { ok: true } });
  tenant = { user: { user_id: 'u-1' }, slug: 'acme' };
  process.env.APIOME_MOCK_PUBLIC_BASE_URL = 'https://mock.apiome.dev';
  installRest();
});

afterAll(() => {
  global.fetch = realFetch;
});

describe('the session list', () => {
  it('forwards the three filters with the largest page', async () => {
    const response = await listSessions(
      await request(
        '/api/pact/from-mock/sessions?project=billing-api&version=2.7.0&consumer=Orders%20UI',
        undefined,
        'GET',
      ),
    );
    expect(response.status).toBe(200);
    expect(forwarded).toEqual([
      {
        url: `${BASE}/pact-captures/sessions?limit=200&project=billing-api&version=2.7.0&consumer=Orders+UI`,
        method: 'GET',
        body: undefined,
      },
    ]);
  });

  it.each([
    ['?project=a&version=b', 'consumer'],
    ['?project=a&version=b&consumer=c&tenant=other', 'tenant'],
    ['?project=a&version=b&consumer=c&limit=5000', 'limit'],
  ])('refuses %s without calling REST', async (query, word) => {
    const response = await listSessions(
      await request(`/api/pact/from-mock/sessions${query}`, undefined, 'GET'),
    );
    expect(response.status).toBe(400);
    expect((await response.json()).error).toContain(word);
    expect(forwarded).toEqual([]);
  });

  it('keeps REST’s refusal', async () => {
    restAnswer = () => ({
      status: 403,
      body: { success: false, error: 'Missing permission pacts:view' },
    });
    const response = await listSessions(
      await request(
        '/api/pact/from-mock/sessions?project=a&version=b&consumer=c',
        undefined,
        'GET',
      ),
    );
    expect(response.status).toBe(403);
  });
});

describe('deleting a session', () => {
  it('forwards the delete of a session id', async () => {
    const response = await deleteSession(
      await request(`/api/pact/from-mock/sessions/${SESSION}`, undefined, 'DELETE'),
      {
        params: Promise.resolve({ sessionId: SESSION }),
      },
    );
    expect(response.status).toBe(200);
    expect(forwarded).toEqual([
      { url: `${BASE}/pact-captures/sessions/${SESSION}`, method: 'DELETE', body: undefined },
    ]);
  });

  it('answers 404 for anything that is not a session id, without calling REST', async () => {
    const response = await deleteSession(
      await request('/api/pact/from-mock/sessions/x', undefined, 'DELETE'),
      {
        params: Promise.resolve({ sessionId: '..%2Fsettings' }),
      },
    );
    expect(response.status).toBe(404);
    expect(forwarded).toEqual([]);
  });
});

describe('generating', () => {
  it('forwards the checked body as the signed-in user and passes the answer through', async () => {
    restAnswer = () => ({
      status: 200,
      body: { pact: { interactions: [] }, report: { bytes: 10 } },
    });
    const response = await generate(
      await request('/api/pact/from-mock/generate', {
        session: SESSION,
        matching: 'spec',
        leave_out: ['GET /health returns 200'],
      }),
    );
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ pact: { interactions: [] }, report: { bytes: 10 } });
    expect(forwarded).toEqual([
      {
        url: `${BASE}/pact-broker/pacts/generate`,
        method: 'POST',
        body: {
          session: SESSION,
          matching: 'spec',
          fields: 'all',
          overrides: [],
          leave_out: ['GET /health returns 200'],
        },
      },
    ]);
  });

  it.each([
    [{ session: SESSION, tenant: 'other' }, 'tenant'],
    [{ session: 'nope' }, 'session'],
    [{ session: SESSION, matching: 'loose' }, 'matching'],
    ['not json', 'JSON object'],
  ])('refuses %j without calling REST', async (body, word) => {
    const response = await generate(await request('/api/pact/from-mock/generate', body));
    expect(response.status).toBe(400);
    expect((await response.json()).error).toContain(word);
    expect(forwarded).toEqual([]);
  });

  it('keeps the status, the message and the code of a refusal', async () => {
    restAnswer = () => ({
      status: 404,
      body: {
        detail: { code: 'capture-session-not-found', message: `No capture session ${SESSION}.` },
      },
    });
    const expired = await generate(
      await request('/api/pact/from-mock/generate', { session: SESSION }),
    );
    expect(expired.status).toBe(404);
    expect(await expired.json()).toEqual({
      success: false,
      error: `No capture session ${SESSION}.`,
      code: 'capture-session-not-found',
    });

    restAnswer = () => ({ status: 403, body: { detail: 'Missing permission versions:view' } });
    const denied = await generate(
      await request('/api/pact/from-mock/generate', { session: SESSION }),
    );
    expect(denied.status).toBe(403);
    expect(await denied.json()).toEqual({
      success: false,
      error: 'Missing permission versions:view',
      code: null,
    });
  });

  it('answers 503 when REST cannot be reached', async () => {
    global.fetch = jest.fn(async () => {
      throw new Error('ECONNREFUSED');
    }) as unknown as typeof fetch;
    const response = await generate(
      await request('/api/pact/from-mock/generate', { session: SESSION }),
    );
    expect(response.status).toBe(503);
    expect((await response.json()).error).toContain('unavailable');
  });

  it('stops before REST without a session or a workspace', async () => {
    tenant = {
      error: NextResponse.json({ success: false, error: 'Unauthorized' }, { status: 401 }),
    };
    const response = await generate(
      await request('/api/pact/from-mock/generate', { session: SESSION }),
    );
    expect(response.status).toBe(401);
    expect(forwarded).toEqual([]);
  });
});

describe('a capture URL', () => {
  it('forwards the four fields and answers the URL on this deployment’s mock address', async () => {
    restAnswer = () => ({
      status: 201,
      body: {
        id: 'l1',
        token: 'mcap_x',
        url: 'http://localhost:8775/acme/billing-api/2.7.0/~capture/mcap_x',
        expires_at: '2026-12-05T10:00:00Z',
      },
    });
    const response = await createLink(await request('/api/pact/from-mock/links', LINK));
    expect(response.status).toBe(201);
    expect(await response.json()).toMatchObject({
      url: 'https://mock.apiome.dev/acme/billing-api/2.7.0/~capture/mcap_x',
      expires_at: '2026-12-05T10:00:00Z',
    });
    expect(forwarded).toEqual([{ url: `${BASE}/pact-captures/links`, method: 'POST', body: LINK }]);
  });

  it('refuses an unknown field without calling REST', async () => {
    const response = await createLink(
      await request('/api/pact/from-mock/links', { ...LINK, expires_in_days: 90 }),
    );
    expect(response.status).toBe(400);
    expect((await response.json()).error).toContain('expires_in_days');
    expect(forwarded).toEqual([]);
  });

  it('keeps REST’s refusal', async () => {
    restAnswer = () => ({
      status: 404,
      body: {
        detail: { code: 'capture-version-not-found', message: 'No version 2.7.0 in billing-api.' },
      },
    });
    const response = await createLink(await request('/api/pact/from-mock/links', LINK));
    expect(response.status).toBe(404);
    expect(await response.json()).toEqual({
      success: false,
      error: 'No version 2.7.0 in billing-api.',
    });
  });
});
