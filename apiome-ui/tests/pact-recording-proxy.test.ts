/**
 * @jest-environment node
 */
/**
 * The BFF of **Keep it current from CI** — PFX-9.6 (#7324): `/api/pact/from-mock/recording-settings`
 * (`GET`, `PUT`) and `/api/pact/from-mock/held` (`GET`), `…/held/[heldId]` (`GET`),
 * `…/held/[heldId]/approve` and `…/held/[heldId]/discard` (`POST`).
 *
 * * an unknown parameter or field, a bad value or a malformed id is refused (400 / 404) naming it —
 *   REST is not called;
 * * a checked call is forwarded as the signed-in user to the workspace's own path;
 * * REST's refusal keeps its status;
 * * no session (401) stops before REST.
 */

import { NextResponse } from 'next/server';

const forwarded: Array<{ url: string; method: string; body?: unknown }> = [];
let restAnswer: () => { status: number; body: unknown } = () => ({ status: 200, body: { ok: true } });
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

import {
  GET as readSetting,
  PUT as saveSetting,
} from '../src/app/api/pact/from-mock/recording-settings/route';
import { GET as listHeld } from '../src/app/api/pact/from-mock/held/route';
import { GET as readHeld } from '../src/app/api/pact/from-mock/held/[heldId]/route';
import { POST as approve } from '../src/app/api/pact/from-mock/held/[heldId]/approve/route';
import { POST as discard } from '../src/app/api/pact/from-mock/held/[heldId]/discard/route';

const BASE = 'http://rest/v1/tenants/acme';
const HELD = '33333333-3333-4333-8333-333333333333';
const NAMES = { project: 'billing-api', version: '2.7.0', consumer: 'Orders UI' };

async function request(url: string, method = 'GET', body?: unknown) {
  const { NextRequest } = await import('next/server');
  return new NextRequest(`http://localhost${url}`, {
    method,
    ...(body === undefined ? {} : { body: typeof body === 'string' ? body : JSON.stringify(body) }),
  });
}

const params = (heldId: string) => ({ params: Promise.resolve({ heldId }) });

beforeEach(() => {
  forwarded.length = 0;
  restAnswer = () => ({ status: 200, body: { ok: true } });
  tenant = { user: { user_id: 'u-1' }, slug: 'acme' };
});

describe('recording settings', () => {
  it('forwards a checked read to the workspace’s settings', async () => {
    const response = await readSetting(
      await request(`/api/pact/from-mock/recording-settings?${new URLSearchParams(NAMES)}`),
    );
    expect(response.status).toBe(200);
    expect(forwarded).toEqual([
      {
        url: `${BASE}/pact-recording/settings?project=billing-api&version=2.7.0&consumer=Orders+UI`,
        method: 'GET',
        body: undefined,
      },
    ]);
  });

  it.each([
    ['an unknown parameter', { ...NAMES, tenant: 'other' }, 'Unsupported parameter tenant'],
    ['a missing consumer', { project: 'billing-api', version: '2.7.0' }, 'Give the consumer'],
    ['a consumer with a space at its end', { ...NAMES, consumer: 'Orders UI ' }, 'space at its start or end'],
    ['an empty project', { ...NAMES, project: '' }, 'The project must be a name'],
  ])('refuses %s without calling REST', async (_label, query, message) => {
    const response = await readSetting(
      await request(`/api/pact/from-mock/recording-settings?${new URLSearchParams(query)}`),
    );
    expect(response.status).toBe(400);
    expect((await response.json()).error).toContain(message);
    expect(forwarded).toHaveLength(0);
  });

  it('refuses a repeated parameter', async () => {
    const response = await readSetting(
      await request(
        `/api/pact/from-mock/recording-settings?${new URLSearchParams(NAMES)}&consumer=Other`,
      ),
    );
    expect(response.status).toBe(400);
    expect(forwarded).toHaveLength(0);
  });

  it('saves exactly the checked policy', async () => {
    const body = { ...NAMES, publish_when: 'always', if_looser: 'hold' };
    const response = await saveSetting(
      await request('/api/pact/from-mock/recording-settings', 'PUT', body),
    );
    expect(response.status).toBe(200);
    expect(forwarded).toEqual([{ url: `${BASE}/pact-recording/settings`, method: 'PUT', body }]);
  });

  it.each([
    [{ ...NAMES, publish_when: 'sometimes', if_looser: 'hold' }, 'publish_when must be one of'],
    [{ ...NAMES, publish_when: 'always', if_looser: 'ignore' }, 'if_looser must be one of'],
    [{ ...NAMES, publish_when: 'always' }, 'if_looser must be one of'],
    [{ ...NAMES, publish_when: 'always', if_looser: 'hold', notify: true }, 'Unsupported field notify'],
    ['not json', 'The body must be a JSON object'],
  ])('refuses an invalid policy %#', async (body, message) => {
    const response = await saveSetting(
      await request('/api/pact/from-mock/recording-settings', 'PUT', body),
    );
    expect(response.status).toBe(400);
    expect((await response.json()).error).toContain(message);
    expect(forwarded).toHaveLength(0);
  });

  it('keeps REST’s refusal and stops without a session', async () => {
    restAnswer = () => ({ status: 403, body: { detail: 'Missing permission: pacts:edit' } });
    const body = { ...NAMES, publish_when: 'always', if_looser: 'hold' };
    const refused = await saveSetting(
      await request('/api/pact/from-mock/recording-settings', 'PUT', body),
    );
    expect(refused.status).toBe(403);
    tenant = { error: NextResponse.json({ error: 'Sign in' }, { status: 401 }) };
    forwarded.length = 0;
    const anonymous = await saveSetting(
      await request('/api/pact/from-mock/recording-settings', 'PUT', body),
    );
    expect(anonymous.status).toBe(401);
    expect(forwarded).toHaveLength(0);
  });
});

describe('held pacts', () => {
  it('lists with the checked filter', async () => {
    await listHeld(await request('/api/pact/from-mock/held?status=held&limit=3'));
    await listHeld(await request('/api/pact/from-mock/held'));
    expect(forwarded.map((call) => call.url)).toEqual([
      `${BASE}/pact-recording/held?status=held&limit=3`,
      `${BASE}/pact-recording/held`,
    ]);
  });

  it.each([
    ['status=lost', 'status must be one of'],
    ['limit=0', 'limit must be a whole number'],
    ['limit=201', 'limit must be a whole number'],
    ['status=held&status=all', 'more than once'],
    ['tenant=other', 'Unsupported parameter tenant'],
  ])('refuses ?%s without calling REST', async (query, message) => {
    const response = await listHeld(await request(`/api/pact/from-mock/held?${query}`));
    expect(response.status).toBe(400);
    expect((await response.json()).error).toContain(message);
    expect(forwarded).toHaveLength(0);
  });

  it('reads, approves and discards one by id', async () => {
    await readHeld(await request(`/api/pact/from-mock/held/${HELD}`), params(HELD));
    await approve(await request(`/api/pact/from-mock/held/${HELD}/approve`, 'POST'), params(HELD));
    await discard(
      await request(`/api/pact/from-mock/held/${HELD}/discard`, 'POST', { note: 'moved' }),
      params(HELD),
    );
    await discard(await request(`/api/pact/from-mock/held/${HELD}/discard`, 'POST'), params(HELD));
    expect(forwarded).toEqual([
      { url: `${BASE}/pact-recording/held/${HELD}`, method: 'GET', body: undefined },
      { url: `${BASE}/pact-recording/held/${HELD}/approve`, method: 'POST', body: undefined },
      { url: `${BASE}/pact-recording/held/${HELD}/discard`, method: 'POST', body: { note: 'moved' } },
      { url: `${BASE}/pact-recording/held/${HELD}/discard`, method: 'POST', body: {} },
    ]);
  });

  it('answers a malformed id with 404 and never calls REST', async () => {
    for (const response of [
      await readHeld(await request('/api/pact/from-mock/held/x'), params('../settings')),
      await approve(await request('/api/pact/from-mock/held/x/approve', 'POST'), params('x')),
      await discard(await request('/api/pact/from-mock/held/x/discard', 'POST'), params('x')),
    ])
      expect(response.status).toBe(404);
    expect(forwarded).toHaveLength(0);
  });

  it.each([
    [{ note: 'x', force: true }, 'Unsupported field force'],
    [{ note: 'x'.repeat(1001) }, 'at most 1000'],
    ['{not json', 'The body must be JSON'],
  ])('refuses a bad discard body %#', async (body, message) => {
    const response = await discard(
      await request(`/api/pact/from-mock/held/${HELD}/discard`, 'POST', body),
      params(HELD),
    );
    expect(response.status).toBe(400);
    expect((await response.json()).error).toContain(message);
    expect(forwarded).toHaveLength(0);
  });

  it('keeps REST’s 409 for an already decided pact', async () => {
    restAnswer = () => ({ status: 409, body: { detail: { code: 'pact-held-already-decided' } } });
    const response = await approve(
      await request(`/api/pact/from-mock/held/${HELD}/approve`, 'POST'),
      params(HELD),
    );
    expect(response.status).toBe(409);
  });
});
