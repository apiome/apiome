/**
 * @jest-environment node
 */
/**
 * `GET /api/contracts` — SCT-6.1 (#7403): the list read is passed to
 * `GET /v1/tenants/{slug}/contracts` as the signed-in user with its parameters in a fixed order,
 * `?summary=1` pages through the list into the landing's counts, and anything else is a 400 naming
 * it, without calling REST.
 */

import { jest } from '@jest/globals';
import { NextRequest } from 'next/server';

const fetched: string[] = [];

jest.mock('@lib/connectors-proxy', () => ({
  resolveConnectorTenant: async () => ({ user: { user_id: 'u-1' }, slug: 'acme' }),
  tenantUrl: (slug: string, path: string) => `http://rest/v1/tenants/${slug}/${path}`,
}));
jest.mock('@lib/rest-auth', () => ({
  createRestAuthHeaders: () => ({ Authorization: 'Bearer session' }),
  REST_API_BASE_URL: 'http://rest/v1',
}));

import { GET } from '../src/app/api/contracts/route';

const ROW = {
  id: 'c-1',
  slug: 'checkout-flow',
  name: 'Checkout flow',
  project: { id: 'p-1', slug: 'payments-api', name: 'Payments API' },
  revision: { number: 1, case_count: 4 },
  latest_verdict: 'failed',
};

beforeEach(() => {
  fetched.length = 0;
  global.fetch = jest.fn(async (input: RequestInfo | URL) => {
    fetched.push(String(input));
    return new Response(JSON.stringify({ items: [ROW], next_cursor: null }), { status: 200 });
  }) as unknown as typeof fetch;
});

const get = (query: string) => GET(new NextRequest(`http://x/api/contracts${query}`));

describe('/api/contracts', () => {
  it('passes the list read to REST with its parameters in a fixed order', async () => {
    const response = await get('?limit=25&verdict=failed&q=check');
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ items: [ROW], next_cursor: null });
    expect(fetched).toEqual(['http://rest/v1/tenants/acme/contracts?q=check&verdict=failed&limit=25']);
  });

  it('answers the summary from the list', async () => {
    const response = await get('?summary=1');
    expect(response.status).toBe(200);
    expect(await response.json()).toMatchObject({ contracts: 1, cases: 4, verdicts: { failed: 1 }, truncated: false });
    expect(fetched).toEqual(['http://rest/v1/tenants/acme/contracts?limit=100']);
  });

  it.each([
    ['an unknown parameter', '?state=deleted'],
    ['a repeated parameter', '?q=a&q=b'],
    ['an empty parameter', '?q='],
    ['an unknown verdict', '?verdict=red'],
    ['an out-of-range limit', '?limit=500'],
    ['a summary with other parameters', '?summary=1&q=x'],
    ['a summary that is not 1', '?summary=true'],
  ])('refuses %s without calling REST', async (_what, query) => {
    const response = await get(query);
    expect(response.status).toBe(400);
    expect(await response.json()).toMatchObject({ success: false });
    expect(fetched).toEqual([]);
  });

  it('passes REST’s refusal on as an error', async () => {
    global.fetch = jest.fn(async () => new Response(JSON.stringify({ detail: 'Permission denied' }), { status: 403 })) as unknown as typeof fetch;
    const response = await get('');
    expect(response.status).toBe(403);
    expect(await response.json()).toEqual({ success: false, error: 'Permission denied' });
  });

  it('says when REST cannot be reached', async () => {
    global.fetch = jest.fn(async () => {
      throw new Error('ECONNREFUSED');
    }) as unknown as typeof fetch;
    const response = await get('');
    expect(response.status).toBe(503);
  });
});
