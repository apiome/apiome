/**
 * @jest-environment node
 */
/**
 * The run pages' BFF routes — SCT-6.5 (#7407):
 * * `GET /api/contracts/runs` passes the checked query to `GET /v1/tenants/{slug}/contracts/runs` as the
 *   signed-in user, and refuses anything else with a 400 naming it, without calling REST;
 * * `GET /api/contracts/{slug}/runs/{n}/download?format=` asks REST with the format's `Accept` header
 *   and streams the report back as a file, naming a JSON answer itself;
 * * `POST /api/contracts/{slug}/runs` takes a strictness override for **Run again**.
 */

import { jest } from '@jest/globals';
import { NextRequest } from 'next/server';

type Seen = { url: string; method: string; accept: string | null; body: string | null };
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

import { GET as listRuns } from '../src/app/api/contracts/runs/route';
import { GET as download } from '../src/app/api/contracts/[slug]/runs/[number]/download/route';
import { POST as startRun } from '../src/app/api/contracts/[slug]/runs/route';

beforeEach(() => {
  seen.length = 0;
  reply = () => new Response(JSON.stringify({ items: [], next_cursor: null }), { status: 200 });
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const headers = new Headers(init?.headers);
    seen.push({ url: String(input), method: init?.method ?? 'GET', accept: headers.get('accept'), body: typeof init?.body === 'string' ? init.body : null });
    return reply();
  }) as unknown as typeof fetch;
});

const params = (slug: string, number = '2') => ({ params: Promise.resolve({ slug, number }) });

describe('/api/contracts/runs', () => {
  it('passes the checked query to REST', async () => {
    const response = await listRuns(new NextRequest('http://x/api/contracts/runs?limit=25&contract=mobile-checkout&verdict=failed&since=2026-11-01T12:00:00.000Z'));
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ success: true, items: [], next_cursor: null });
    expect(seen.map((call) => call.url)).toEqual([
      'http://rest/v1/tenants/acme/contracts/runs?contract=mobile-checkout&verdict=failed&since=2026-11-01T12%3A00%3A00.000Z&limit=25',
    ]);
  });

  it('refuses an unknown parameter without calling REST, and passes a refusal through', async () => {
    const refused = await listRuns(new NextRequest('http://x/api/contracts/runs?state=deleted'));
    expect(refused.status).toBe(400);
    expect(await refused.json()).toEqual({ success: false, error: 'state is not a parameter of this request.' });
    expect(seen).toEqual([]);
    reply = () => new Response(JSON.stringify({ detail: { code: 'contracts-run-invalid', message: 'not a cursor from this list' } }), { status: 422 });
    const bad = await listRuns(new NextRequest('http://x/api/contracts/runs?cursor=nope'));
    expect(bad.status).toBe(422);
    expect(await bad.json()).toEqual({ success: false, error: 'not a cursor from this list', code: 'contracts-run-invalid' });
  });
});

describe('/api/contracts/{slug}/runs/{n}/download', () => {
  it('asks REST for the format and streams the file back', async () => {
    reply = () =>
      new Response('<testsuites/>', {
        status: 200,
        headers: { 'Content-Type': 'application/junit+xml', 'Content-Disposition': 'attachment; filename="mobile-checkout-run-2.xml"' },
      });
    const response = await download(new NextRequest('http://x/api/contracts/mobile-checkout/runs/2/download?format=junit'), params('mobile-checkout'));
    expect(response.status).toBe(200);
    expect(await response.text()).toBe('<testsuites/>');
    expect(response.headers.get('content-disposition')).toBe('attachment; filename="mobile-checkout-run-2.xml"');
    expect(seen).toEqual([{ url: 'http://rest/v1/tenants/acme/contracts/mobile-checkout/runs/2', method: 'GET', accept: 'application/junit+xml', body: null }]);
  });

  it('names a JSON answer itself, and passes a run still checking through', async () => {
    reply = () => new Response('{"run":{}}', { status: 200, headers: { 'Content-Type': 'application/json' } });
    const json = await download(new NextRequest('http://x/api/contracts/mobile-checkout/runs/2/download?format=json'), params('mobile-checkout'));
    expect(json.headers.get('content-disposition')).toBe('attachment; filename="mobile-checkout-run-2.json"');
    expect(seen[0].accept).toBe('application/json');
    reply = () => new Response(JSON.stringify({ detail: { code: 'contracts-run-not-finished', message: 'The report is available when the run ends.' } }), { status: 409 });
    const running = await download(new NextRequest('http://x/api/contracts/mobile-checkout/runs/2/download?format=markdown'), params('mobile-checkout'));
    expect(running.status).toBe(409);
    expect(await running.json()).toMatchObject({ code: 'contracts-run-not-finished' });
  });

  it('refuses a bad format, handle or number without calling REST', async () => {
    expect((await download(new NextRequest('http://x/d?format=sarif'), params('mobile-checkout'))).status).toBe(400);
    expect((await download(new NextRequest('http://x/d?format=junit'), params('Not A Slug'))).status).toBe(400);
    expect((await download(new NextRequest('http://x/d?format=junit'), params('mobile-checkout', '0'))).status).toBe(400);
    expect(seen).toEqual([]);
  });
});

describe('Run again', () => {
  it('sends the version and the strictness override', async () => {
    reply = () => new Response(JSON.stringify({ number: 3, state: 'complete' }), { status: 201 });
    const request = new NextRequest('http://x/api/contracts/mobile-checkout/runs', { method: 'POST', body: JSON.stringify({ version: '1.0.0', profile: 'strict' }) });
    const response = await startRun(request, { params: Promise.resolve({ slug: 'mobile-checkout' }) });
    expect(response.status).toBe(201);
    expect(seen).toMatchObject([{ url: 'http://rest/v1/tenants/acme/contracts/mobile-checkout/runs', method: 'POST', body: '{"version":"1.0.0","profile":"strict"}' }]);
  });
});
