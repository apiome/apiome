/**
 * @jest-environment node
 *
 * Proxies refuse a malformed body — RCU-23 (#7827).
 *
 * Each of these routes used to turn a body it could not parse into `{}` and forward that write. The
 * real handlers run here with the session and the upstream `fetch` mocked: a malformed body is a
 * `400` and apiome-rest is never called.
 */

import { beforeEach, describe, expect, jest, test } from '@jest/globals';

jest.mock('@lib/auth/server-session', () => ({
  getAuthSession: jest.fn(async () => ({ user: { user_id: 'u-1', email: 'ada@acme.io', current_tenant_id: 't-1' } })),
}));

jest.mock('@lib/db/helper', () => ({ getTenantById: jest.fn(async () => ({ id: 't-1', slug: 'acme' })) }));

jest.mock('@lib/rest-auth', () => ({
  createRestAuthHeaders: jest.fn(() => ({ Authorization: 'Bearer test-token' })),
  getJwtSigningSecret: jest.fn(() => 'secret'),
  REST_API_BASE_URL: 'http://rest.test/v1',
}));

import { NextRequest } from 'next/server';
import { PUT as putCredentials } from '@/app/api/connectors/[id]/credentials/route';
import { PUT as putOwnershipPolicy } from '@/app/api/ownership-policy/route';
import { POST as addAllowlistEntry, PUT as putAllowlistPolicy } from '@/app/api/repositories/webhook-ip-allowlist/route';
import { POST as createCollection } from '@/app/api/mcp/collections/route';
import { POST as createProduct } from '@/app/api/products/[[...path]]/route';

const upstream = jest.fn(async () => new Response('{}', { status: 200 }));

beforeEach(() => {
  upstream.mockClear();
  global.fetch = upstream as unknown as typeof fetch;
});

const ROUTES: Array<[string, string, (request: NextRequest) => Promise<Response>]> = [
  ['connector credentials', 'PUT', (r) => putCredentials(r, { params: Promise.resolve({ id: 'c-1' }) })],
  ['ownership policy', 'PUT', (r) => putOwnershipPolicy(r)],
  ['webhook IP allow-list entry', 'POST', (r) => addAllowlistEntry(r)],
  ['webhook IP allow-list policy', 'PUT', (r) => putAllowlistPolicy(r)],
  ['MCP collection', 'POST', (r) => createCollection(r)],
  ['API product', 'POST', (r) => createProduct(r, { params: Promise.resolve({ path: [] }) })],
];

describe.each(ROUTES)('%s', (_name, method, handler) => {
  test.each(['{"a":', 'a=1', '[]', ''])('refuses %j without calling REST', async (body) => {
    const response = await handler(new NextRequest('http://ui.test/api/x', { method, body }));
    expect(response.status).toBe(400);
    expect(upstream).not.toHaveBeenCalled();
  });

  test('still forwards a JSON object', async () => {
    await handler(new NextRequest('http://ui.test/api/x', { method, body: '{"name":"x"}' }));
    expect(upstream).toHaveBeenCalledTimes(1);
  });
});
