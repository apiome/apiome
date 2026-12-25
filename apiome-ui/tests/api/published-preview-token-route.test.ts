/**
 * @jest-environment node
 *
 * The preview-token exchange — RCU-61 (#7865): the workspace comes from the session, the API key
 * goes to REST in a header and never in a URL, and nobody signed out, in another workspace or
 * holding a restricted key gets a token.
 */

import { beforeEach, describe, expect, jest, test } from '@jest/globals';

const mockContext = jest.fn(async (): Promise<unknown> => undefined);

jest.mock('@lib/primitives-api-proxy', () => ({
  getAuthenticatedTenantContext: () => mockContext(),
}));
jest.mock('@lib/rest-auth', () => ({ getRestApiBaseUrl: () => 'http://rest.test/v1' }));

import { NextRequest } from 'next/server';
import { POST } from '@/app/api/published/preview-token/route';

const KEY = 'sk_live_secret';
const BODY = { projectSlug: 'payments-api', version: '2.2.0', apiKey: KEY };

let upstream: { url: string; init?: RequestInit }[] = [];
let reply: () => Response;

beforeEach(() => {
  upstream = [];
  mockContext.mockReset();
  mockContext.mockResolvedValue({ ok: true, user: { user_id: 'u-1' }, tenantSlug: 'acme' });
  reply = () => Response.json({ token: '17.abc', expires_at: 17 });
  global.fetch = jest.fn(async (input: unknown, init?: RequestInit) => {
    upstream.push({ url: String(input), init });
    return reply();
  }) as unknown as typeof fetch;
});

function post(body: unknown) {
  return POST(
    new NextRequest('http://ui.test/api/published/preview-token', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: typeof body === 'string' ? body : JSON.stringify(body),
    })
  );
}

describe('POST /api/published/preview-token', () => {
  test('exchanges the key for a token, with the key in a header only', async () => {
    const response = await post({ ...BODY, apiKey: `  ${KEY} `, tenantSlug: 'globex' });

    expect(response.status).toBe(200);
    expect(response.headers.get('cache-control')).toBe('no-store');
    expect(await response.json()).toEqual({ success: true, token: '17.abc', expiresAt: 17 });
    expect(upstream).toHaveLength(1);
    // The session's workspace, whatever the body says.
    expect(upstream[0].url).toBe('http://rest.test/v1/preview-token/acme/payments-api/2.2.0');
    expect(upstream[0].init?.method).toBe('POST');
    expect(upstream[0].init?.headers).toEqual({ 'X-API-Key': KEY });
    expect(upstream[0].init?.body).toBeUndefined();
  });

  test.each([
    ['signed out', 401, 'Unauthorized'],
    ['in a disabled workspace', 404, 'Tenant not found'],
  ])('refuses a caller who is %s before calling REST', async (_name, status, error) => {
    mockContext.mockResolvedValue({ ok: false, status, error });
    const response = await post(BODY);
    expect(response.status).toBe(status);
    expect(await response.json()).toEqual({ success: false, error });
    expect(upstream).toHaveLength(0);
  });

  test.each([
    ["another workspace's key", 401, 'API key does not have access to this tenant'],
    ['a restricted key', 403, 'API key scope does not allow this operation.'],
  ])("keeps REST's refusal of %s", async (_name, status, detail) => {
    reply = () => Response.json({ detail }, { status });
    const response = await post(BODY);
    expect(response.status).toBe(status);
    expect(await response.json()).toEqual({ success: false, error: detail });
  });

  test.each([
    ['a malformed body', '{'],
    ['no key', { projectSlug: 'p', version: '1' }],
    ['a blank key', { ...BODY, apiKey: '  ' }],
    ['a key that is not header-safe', { ...BODY, apiKey: 'sk_1\r\nX-Evil: 1' }],
    ['a project that leaves its path segment', { ...BODY, projectSlug: '../tenants' }],
  ])('answers 400 to %s without calling REST', async (_name, body) => {
    const response = await post(body);
    expect(response.status).toBe(400);
    expect(upstream).toHaveLength(0);
  });

  test('answers 502 when REST cannot be reached', async () => {
    reply = () => {
      throw new TypeError('fetch failed');
    };
    expect((await post(BODY)).status).toBe(502);
  });
});
