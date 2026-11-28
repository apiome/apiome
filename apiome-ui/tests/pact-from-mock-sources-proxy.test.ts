/**
 * @jest-environment node
 */
/**
 * The BFF of **Generate a pact from a mock — more sources** — PFX-9.5 (#7323):
 * `/api/pact/from-mock/traffic`, `…/scenarios`, and `…/generate` with `traffic` or `scenarios`.
 *
 * * an unknown parameter or field is a 400 naming it — REST is not called;
 * * a checked call is forwarded as the signed-in user to the workspace's own path, never a tenant
 *   the browser names;
 * * REST's refusal keeps its status, its message and — for a generation — its code;
 * * no session (401) stops before REST.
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

import { GET as readTraffic } from '../src/app/api/pact/from-mock/traffic/route';
import { GET as readScenarios } from '../src/app/api/pact/from-mock/scenarios/route';
import { POST as generate } from '../src/app/api/pact/from-mock/generate/route';

const BASE = 'http://rest/v1/tenants/acme';
const MOCK = {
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
  installRest();
});

afterAll(() => {
  global.fetch = realFetch;
});

const get = (url: string) => request(url, undefined, 'GET');

describe('the traffic read', () => {
  it('forwards a checked filter to the workspace’s own path', async () => {
    const response = await readTraffic(
      await get(
        '/api/pact/from-mock/traffic?project=billing-api&version=2.7.0&consumer=Orders%20UI&since=2026-11-27T12%3A00%3A00.000Z&caller=none',
      ),
    );
    expect(response.status).toBe(200);
    expect(forwarded).toEqual([
      {
        url: `${BASE}/pact-broker/pacts/generate/traffic?project=billing-api&version=2.7.0&consumer=Orders+UI&since=2026-11-27T12%3A00%3A00.000Z&caller=none`,
        method: 'GET',
        body: undefined,
      },
    ]);
  });

  it.each([
    ['?project=a&version=b', 'consumer'],
    ['?project=a&version=b&consumer=c&tenant=other', 'tenant'],
    ['?project=a&version=b&consumer=c&since=yesterday', 'since'],
    ['?project=a&version=b&consumer=c&caller=ci-key', 'caller'],
  ])('refuses %s without calling REST', async (query, word) => {
    const response = await readTraffic(await get(`/api/pact/from-mock/traffic${query}`));
    expect(response.status).toBe(400);
    expect((await response.json()).error).toContain(word);
    expect(forwarded).toEqual([]);
  });

  it('keeps REST’s refusal, and stops without a session', async () => {
    restAnswer = () => ({ status: 404, body: { success: false, error: 'No version' } });
    const missing = await readTraffic(
      await get('/api/pact/from-mock/traffic?project=a&version=b&consumer=c'),
    );
    expect(missing.status).toBe(404);
    forwarded.length = 0;
    tenant = {
      error: NextResponse.json({ success: false, error: 'Unauthorized' }, { status: 401 }),
    };
    const anonymous = await readTraffic(
      await get('/api/pact/from-mock/traffic?project=a&version=b&consumer=c'),
    );
    expect(anonymous.status).toBe(401);
    expect(forwarded).toEqual([]);
  });
});

describe('the scenarios read', () => {
  it('forwards the project and version', async () => {
    const response = await readScenarios(
      await get('/api/pact/from-mock/scenarios?project=billing-api&version=2.7.0'),
    );
    expect(response.status).toBe(200);
    expect(forwarded[0].url).toBe(
      `${BASE}/pact-broker/pacts/generate/scenarios?project=billing-api&version=2.7.0`,
    );
  });

  it.each([
    ['?project=a', 'version'],
    ['?project=a&version=b&consumer=c', 'consumer'],
    ['?project=a&project=b&version=c', 'more than once'],
  ])('refuses %s without calling REST', async (query, word) => {
    const response = await readScenarios(await get(`/api/pact/from-mock/scenarios${query}`));
    expect(response.status).toBe(400);
    expect((await response.json()).error).toContain(word);
    expect(forwarded).toEqual([]);
  });
});

describe('generating from another source', () => {
  it('forwards past traffic and scenarios as REST reads them', async () => {
    restAnswer = () => ({ status: 200, body: { pact: null, report: {} } });
    const traffic = { ...MOCK, since: '2026-11-27T12:00:00.000Z' };
    expect(
      (await generate(await request('/api/pact/from-mock/generate', { traffic }))).status,
    ).toBe(200);
    const pairs = [{ operation: 'GET /invoices/{id}', scenario: 'not-found' }];
    await generate(
      await request('/api/pact/from-mock/generate', { scenarios: { ...MOCK, pairs } }),
    );
    expect(forwarded.map((call) => [call.url, call.body])).toEqual([
      [
        `${BASE}/pact-broker/pacts/generate`,
        { traffic, matching: 'type', fields: 'all', overrides: [], leave_out: [] },
      ],
      [
        `${BASE}/pact-broker/pacts/generate`,
        {
          scenarios: { ...MOCK, pairs },
          matching: 'type',
          fields: 'all',
          overrides: [],
          leave_out: [],
        },
      ],
    ]);
  });

  it('refuses a body with no source, or two, without calling REST', async () => {
    for (const body of [{}, { traffic: MOCK, scenarios: { ...MOCK, pairs: [] } }]) {
      const response = await generate(await request('/api/pact/from-mock/generate', body));
      expect(response.status).toBe(400);
      expect((await response.json()).error).toContain(
        'exactly one of session, traffic or scenarios',
      );
    }
    expect(forwarded).toEqual([]);
  });

  it('keeps the code of a scenarios refusal', async () => {
    restAnswer = () => ({
      status: 422,
      body: {
        detail: {
          code: 'pact-generate-scenarios-spec-unavailable',
          message: 'The mocked spec revision could not be rendered.',
        },
      },
    });
    const response = await generate(
      await request('/api/pact/from-mock/generate', {
        scenarios: { ...MOCK, pairs: [{ operation: 'GET /a', scenario: 'x' }] },
      }),
    );
    expect(response.status).toBe(422);
    expect(await response.json()).toMatchObject({
      code: 'pact-generate-scenarios-spec-unavailable',
      error: expect.stringContaining('could not be rendered'),
    });
  });
});
