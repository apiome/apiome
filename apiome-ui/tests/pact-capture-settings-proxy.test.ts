/**
 * @jest-environment node
 */
/**
 * The BFF of **Settings → Mock capture** — RMK-6 (#7730): `/api/pact/capture-settings` (`GET`, `PUT`)
 * forwards a checked call to the workspace's own path, refuses an unknown parameter or field by name
 * without calling REST, and keeps REST's refusal.
 */

import { NextRequest, NextResponse } from 'next/server';

const forwarded: Array<{ url: string; method: string; body?: unknown }> = [];
let restStatus = 200;

jest.mock('@lib/connectors-proxy', () => ({
  resolveConnectorTenant: async () => ({ user: { user_id: 'u-1' }, slug: 'acme' }),
  tenantUrl: (slug: string, path: string) => `http://rest/v1/tenants/${slug}/${path}`,
  forwardConnectorRequest: async (url: string, init: { method: string; body?: unknown }) => {
    forwarded.push({ url, method: init.method, body: init.body });
    return NextResponse.json({}, { status: restStatus });
  },
}));
jest.mock('@lib/rest-auth', () => ({ createRestAuthHeaders: () => ({}), REST_API_BASE_URL: 'http://rest/v1' }));

import { GET, PUT } from '../src/app/api/pact/capture-settings/route';

const REST = 'http://rest/v1/tenants/acme/pact-captures/settings';
const request = (query = '', body?: unknown) =>
  new NextRequest(`http://localhost/api/pact/capture-settings${query}`, {
    method: body === undefined ? 'GET' : 'PUT',
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });

beforeEach(() => {
  forwarded.length = 0;
  restStatus = 200;
});

it('reads and saves the workspace’s settings', async () => {
  const body = { allowed_cidrs: ['203.0.113.0/24'], retention_days: 7 };
  expect((await GET(request())).status).toBe(200);
  expect((await PUT(request('', body))).status).toBe(200);
  expect(forwarded).toEqual([
    { url: REST, method: 'GET', body: undefined },
    { url: REST, method: 'PUT', body },
  ]);
});

it('refuses an unknown parameter or field by name without calling REST', async () => {
  const read = await GET(request('?tenant=other'));
  expect(read.status).toBe(400);
  expect((await read.json()).error).toContain('tenant');
  const save = await PUT(request('', { tenant: 'other' }));
  expect(save.status).toBe(400);
  expect((await save.json()).error).toContain('tenant');
  expect(forwarded).toEqual([]);
});

it('keeps REST’s refusal', async () => {
  restStatus = 403;
  expect((await PUT(request('', { allowed_cidrs: [] }))).status).toBe(403);
});
