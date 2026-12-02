/**
 * @jest-environment node
 */
/**
 * The Contracts settings BFF route — SCT-6.8 (#7410): `GET /api/contracts/settings` passes REST's settings
 * through; `PUT` checks the body first (a 400 naming the problem, REST not called) and sends it as the
 * signed-in user; REST's refusals (403, a 422 naming a rule) come back as `{ success: false, error, code? }`.
 */

import { jest } from '@jest/globals';
import { NextRequest } from 'next/server';

type Seen = { url: string; method: string; body: string | null };
const seen: Seen[] = [];
let reply: () => Response;

jest.mock('@lib/connectors-proxy', () => ({
  resolveConnectorTenant: async () => ({ user: { user_id: 'u-1' }, slug: 'acme' }),
  tenantUrl: (slug: string, path: string) => `http://rest/v1/tenants/${slug}/${path}`,
}));
jest.mock('@lib/rest-auth', () => ({
  createRestAuthHeaders: () => ({ Authorization: 'Bearer session' }),
  REST_API_BASE_URL: 'http://rest/v1',
}));

import { GET, PUT } from '../src/app/api/contracts/settings/route';
import { DEFAULT_SETTINGS } from '../lib/contracts-settings';

const SETTINGS = { ...DEFAULT_SETTINGS, can_edit: true };
const BODY = {
  default_profile: 'strict',
  default_mode: 'consumer',
  run_keep_count: 50,
  run_keep_days: 30,
  ignore: [{ code: 'request.header.undeclared', reason: 'Added by the gateway.', expires: '' }],
  agent_run_start: true,
  gate_policy: 'block',
};
const put = (body: unknown) => PUT(new NextRequest('http://x/api/contracts/settings', { method: 'PUT', body: JSON.stringify(body) }));

beforeEach(() => {
  seen.length = 0;
  reply = () => new Response(JSON.stringify(SETTINGS), { status: 200 });
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    seen.push({ url: String(input), method: init?.method ?? 'GET', body: typeof init?.body === 'string' ? init.body : null });
    return reply();
  }) as unknown as typeof fetch;
});

describe('/api/contracts/settings', () => {
  it('reads the settings from REST', async () => {
    const response = await GET();
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ success: true, ...SETTINGS });
    expect(seen).toEqual([{ url: 'http://rest/v1/tenants/acme/contracts/settings', method: 'GET', body: null }]);
  });

  it('sends a checked save with the rules tidied', async () => {
    const response = await put(BODY);
    expect(response.status).toBe(200);
    expect(seen).toHaveLength(1);
    expect(seen[0]).toMatchObject({ url: 'http://rest/v1/tenants/acme/contracts/settings', method: 'PUT' });
    expect(JSON.parse(seen[0].body ?? '')).toEqual({ ...BODY, ignore: [{ code: 'request.header.undeclared', reason: 'Added by the gateway.' }] });
  });

  it('refuses a body REST would not take, without calling REST', async () => {
    const refused = await put({ ...BODY, gate_policy: 'ask' });
    expect(refused.status).toBe(400);
    expect(await refused.json()).toEqual({ success: false, error: 'gate_policy must be one of off, warn, block.' });
    expect((await put(null)).status).toBe(400);
    expect(seen).toEqual([]);
  });

  it('passes REST’s refusals through', async () => {
    reply = () => new Response(JSON.stringify({ detail: 'Permission denied: contracts:delete' }), { status: 403 });
    const denied = await put(BODY);
    expect(denied.status).toBe(403);
    expect(await denied.json()).toEqual({ success: false, error: 'Permission denied: contracts:delete' });

    reply = () =>
      new Response(JSON.stringify({ detail: { code: 'contracts-settings-invalid', message: 'ignore[0].code "x" matches no rule code', location: 'ignore' } }), {
        status: 422,
      });
    const invalid = await put(BODY);
    expect(invalid.status).toBe(422);
    expect(await invalid.json()).toEqual({ success: false, error: 'ignore[0].code "x" matches no rule code', code: 'contracts-settings-invalid' });
  });

  it('says so when REST cannot be reached', async () => {
    global.fetch = jest.fn(async () => {
      throw new Error('down');
    }) as unknown as typeof fetch;
    const response = await GET();
    expect(response.status).toBe(503);
    expect((await response.json()).success).toBe(false);
  });
});
