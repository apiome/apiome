/**
 * `POST /api/try-it` is not an open proxy (RCB-3, #7582).
 *
 * Before the fix any script could post `{target:{kind:'custom',customHostConfirmed:true}}` with
 * a public version's slugs and have Browse relay it, without limit. These tests drive the route
 * handler with the version lookup mocked: a request that passes every guard reaches the lookup
 * (which answers "unknown version", so nothing is sent on the network); one that does not is
 * answered before it.
 */

import { createServer, type IncomingHttpHeaders } from 'node:http';
import type { AddressInfo } from 'node:net';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { getTryItVersion } = vi.hoisted(() => ({ getTryItVersion: vi.fn() }));
vi.mock('../db/tryIt', () => ({ getTryItVersion }));

import { POST as postSample } from '../../src/app/api/try-it/sample/route';
import { chunkedBody } from '../http/__tests__/chunkedBody';
import { mintRelayToken, RELAY_TOKEN_HEADER } from '../tryit/relayToken';

const SECRET = 'route-test-secret-route-test-secret';
const CONTEXT = { tenantSlug: 'acme', projectSlug: 'payments', versionSlug: '2.0.0' };

/** Load the route fresh, so it reads the environment the test set. */
async function loadRoute(env: Record<string, string> = {}) {
  vi.resetModules();
  vi.stubEnv('BROWSE_TRY_IT_TOKEN_SECRET', SECRET);
  for (const [name, value] of Object.entries(env)) vi.stubEnv(name, value);
  return import('../../src/app/api/try-it/route');
}

/** A relay POST as the Try It panel sends it, with overrides. */
function relayPost({
  kind = 'spec',
  context = CONTEXT,
  token = mintRelayToken(CONTEXT, { secret: SECRET }),
  origin = 'same-origin' as 'same-origin' | 'cross-site' | 'none',
  ip = '203.0.113.7',
  url = 'https://api.example.com/pets',
  headers: composedHeaders = { Authorization: 'Bearer stolen' },
}: {
  kind?: 'spec' | 'mock' | 'custom';
  context?: typeof CONTEXT;
  token?: string | null;
  origin?: 'same-origin' | 'cross-site' | 'none';
  ip?: string;
  url?: string;
  headers?: Record<string, string>;
} = {}): Request {
  const headers: Record<string, string> = {
    'content-type': 'application/json',
    'x-forwarded-for': ip,
  };
  if (origin !== 'none') headers['sec-fetch-site'] = origin;
  if (token) headers[RELAY_TOKEN_HEADER] = token;
  return new Request('http://browse.test/api/try-it', {
    method: 'POST',
    headers,
    body: JSON.stringify({
      url,
      method: 'GET',
      headers: composedHeaders,
      body: null,
      target: kind === 'custom' ? { kind, customHostConfirmed: true } : { kind },
      context,
    }),
  });
}

beforeEach(() => {
  getTryItVersion.mockReset();
  getTryItVersion.mockResolvedValue(null);
});

afterEach(() => {
  vi.unstubAllEnvs();
});

describe('POST /api/try-it guards (RCB-3)', () => {
  it('refuses the anonymous custom-host relay from the report before any lookup', async () => {
    const { POST } = await loadRoute();
    const response = await POST(relayPost({ kind: 'custom', origin: 'none', token: null }));
    expect(response.status).toBe(403);
    expect(getTryItVersion).not.toHaveBeenCalled();
  });

  it('refuses a POST from another site, even with a valid token', async () => {
    const { POST } = await loadRoute();
    const response = await POST(relayPost({ origin: 'cross-site' }));
    expect(response.status).toBe(403);
    expect((await response.json()).detail).toMatch(/this site/);
    expect(getTryItVersion).not.toHaveBeenCalled();
  });

  it('requires the page token, for the same version', async () => {
    const { POST } = await loadRoute();
    expect((await POST(relayPost({ token: null }))).status).toBe(403);
    const otherVersion = mintRelayToken({ ...CONTEXT, versionSlug: '1.0.0' }, { secret: SECRET });
    expect((await POST(relayPost({ token: otherVersion }))).status).toBe(403);
    const expired = mintRelayToken(CONTEXT, { secret: SECRET, ttlMs: -1000 });
    const response = await POST(relayPost({ token: expired }));
    expect(response.status).toBe(403);
    expect((await response.json()).detail).toMatch(/expired/);
    expect(getTryItVersion).not.toHaveBeenCalled();
  });

  it('lets a page request with a valid token through to the policy lookup', async () => {
    const { POST } = await loadRoute();
    const response = await POST(relayPost());
    expect(getTryItVersion).toHaveBeenCalledWith('acme', 'payments', '2.0.0');
    expect(response.status).toBe(403);
    expect((await response.json()).detail).toBe('Unknown or unpublished API version.');
  });

  it('refuses custom hosts unless the operator turns them on', async () => {
    const off = await loadRoute();
    const refused = await off.POST(relayPost({ kind: 'custom' }));
    expect(refused.status).toBe(403);
    expect((await refused.json()).detail).toMatch(/custom hosts/);
    expect(getTryItVersion).not.toHaveBeenCalled();

    const on = await loadRoute({ BROWSE_TRY_IT_CUSTOM_HOSTS: 'on' });
    await on.POST(relayPost({ kind: 'custom' }));
    expect(getTryItVersion).toHaveBeenCalledTimes(1);
  });

  it('limits one client address with 429 and Retry-After, before the lookup', async () => {
    const { POST } = await loadRoute({ BROWSE_TRY_IT_CLIENT_PER_MINUTE: '2' });
    await POST(relayPost());
    await POST(relayPost());
    const limited = await POST(relayPost());
    expect(limited.status).toBe(429);
    expect(Number(limited.headers.get('Retry-After'))).toBeGreaterThanOrEqual(1);
    expect(getTryItVersion).toHaveBeenCalledTimes(2);
    // Another address is not affected.
    expect((await POST(relayPost({ ip: '198.51.100.9' }))).status).toBe(403);
    expect(getTryItVersion).toHaveBeenCalledTimes(3);
  });

  it('gives a forged X-Forwarded-For no fresh budget (REL-9, #8097)', async () => {
    const { POST } = await loadRoute({ BROWSE_TRY_IT_CLIENT_PER_MINUTE: '1' });
    expect((await POST(relayPost({ ip: '192.0.2.1, 203.0.113.7' }))).status).toBe(403);
    expect((await POST(relayPost({ ip: '192.0.2.2, 203.0.113.7' }))).status).toBe(429);
  });

  it('limits one version across clients', async () => {
    const { POST } = await loadRoute({ BROWSE_TRY_IT_VERSION_PER_MINUTE: '2' });
    await POST(relayPost({ ip: '192.0.2.1' }));
    await POST(relayPost({ ip: '192.0.2.2' }));
    const limited = await POST(relayPost({ ip: '192.0.2.3' }));
    expect(limited.status).toBe(429);
    expect((await limited.json()).detail).toMatch(/this API/i);
    expect(getTryItVersion).toHaveBeenCalledTimes(2);
  });

  it('caps the relayed requests running at once and frees the slot afterwards', async () => {
    const { POST } = await loadRoute({ BROWSE_TRY_IT_MAX_CONCURRENT: '1' });
    let finish!: (value: null) => void;
    getTryItVersion.mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)));

    const first = POST(relayPost({ ip: '192.0.2.1' }));
    await vi.waitFor(() => expect(getTryItVersion).toHaveBeenCalledTimes(1));
    const busy = await POST(relayPost({ ip: '192.0.2.2' }));
    expect(busy.status).toBe(429);
    expect(busy.headers.get('Retry-After')).toBe('1');

    finish(null);
    expect((await first).status).toBe(403);
    expect((await POST(relayPost({ ip: '192.0.2.3' }))).status).toBe(403);
    expect(getTryItVersion).toHaveBeenCalledTimes(2);
  });

  it('frees the slot when the lookup throws', async () => {
    const { POST } = await loadRoute({ BROWSE_TRY_IT_MAX_CONCURRENT: '1' });
    getTryItVersion.mockRejectedValueOnce(new Error('boom'));
    await expect(POST(relayPost())).rejects.toThrow('boom');
    expect((await POST(relayPost())).status).toBe(403);
  });
});

describe('POST /api/try-it input limits (RCB-7, #7586)', () => {
  it('stops reading a chunked body at the cap', async () => {
    const { POST } = await loadRoute();
    const chunked = chunkedBody(64 * 1024, 1000);
    const response = await POST(
      new Request('http://browse.test/api/try-it', {
        method: 'POST',
        headers: { 'sec-fetch-site': 'same-origin', 'x-forwarded-for': '203.0.113.7' },
        body: chunked.stream,
        duplex: 'half',
      } as RequestInit)
    );
    expect(response.status).toBe(413);
    expect(chunked.pulled()).toBeLessThan(100);
  });

  it('answers 400 for a header value that cannot be sent', async () => {
    const { POST } = await loadRoute();
    const response = await POST(relayPost({ headers: { 'X-Name': '日本' } }));
    expect(response.status).toBe(400);
    expect((await response.json()).detail).toBe('Invalid value for header X-Name.');
  });

  it('does not name the mock’s address when it is down', async () => {
    const closed = createServer();
    await new Promise<void>((resolve) => closed.listen(0, '127.0.0.1', resolve));
    const { port } = closed.address() as AddressInfo;
    await new Promise((resolve) => closed.close(resolve));
    const origin = `http://localhost:${port}`;
    getTryItVersion.mockResolvedValue({ mock_enabled: true, version_id: '2.0.0', servers: [] });
    const { POST } = await loadRoute({ APIOME_MOCK_PUBLIC_BASE_URL: origin });
    const response = await POST(
      relayPost({ kind: 'mock', url: `${origin}/acme/payments/2.0.0/pets` })
    );
    expect(await response.json()).toMatchObject({
      status: 502,
      body: `Relay notice: could not reach ${origin} (the connection was refused).`,
    });
  });
});

describe('POST /api/try-it/sample (RCB-7, #7586)', () => {
  it('stops reading a chunked body at the cap', async () => {
    const chunked = chunkedBody(64 * 1024, 1000);
    const response = await postSample(
      new Request('http://browse.test/api/try-it/sample', {
        method: 'POST',
        body: chunked.stream,
        duplex: 'half',
      } as RequestInit)
    );
    expect(response.status).toBe(413);
    expect(chunked.pulled()).toBeLessThan(10);
  });

  it('still answers a schema within the cap', async () => {
    const response = await postSample(
      new Request('http://browse.test/api/try-it/sample', {
        method: 'POST',
        body: JSON.stringify({ schema: { type: 'string' }, seed: 1 }),
      })
    );
    expect(response.status).toBe(200);
    expect(typeof (await response.json()).value).toBe('string');
  });

  it('still answers 400 for a body that is not JSON', async () => {
    const response = await postSample(
      new Request('http://browse.test/api/try-it/sample', { method: 'POST', body: '{' })
    );
    expect(response.status).toBe(400);
  });
});

describe('POST /api/try-it to the mock (#7736)', () => {
  it('names the visitor, not this server, to the mock', async () => {
    let received: IncomingHttpHeaders = {};
    const mock = createServer((request, response) => {
      received = request.headers;
      response.end('{}');
    });
    await new Promise<void>((resolve) => mock.listen(0, '127.0.0.1', resolve));
    try {
      const origin = `http://127.0.0.1:${(mock.address() as AddressInfo).port}`;
      getTryItVersion.mockResolvedValue({ mock_enabled: true, version_id: '2.0.0', servers: [] });
      const { POST } = await loadRoute({
        APIOME_MOCK_PUBLIC_BASE_URL: origin,
        APIOME_MOCK_CLIENT_ADDRESS_SECRET: 'route-test-client-address',
      });
      const response = await POST(
        relayPost({ kind: 'mock', url: `${origin}/acme/payments/2.0.0/pets` })
      );
      expect(response.status).toBe(200);
      expect(received['x-apiome-client-address']).toMatch(/^\d+;203\.0\.113\.7;[0-9a-f]{64}$/);
    } finally {
      mock.closeAllConnections();
      mock.close();
    }
  });
});

describe('POST /api/try-it without a configured mock (RCB-6, #7585)', () => {
  it('has no mock origin in production when APIOME_MOCK_PUBLIC_BASE_URL is unset', async () => {
    getTryItVersion.mockResolvedValue({ mock_enabled: true, version_id: '2.0.0', servers: [] });
    const { POST } = await loadRoute({ NODE_ENV: 'production', APIOME_MOCK_PUBLIC_BASE_URL: '' });
    const response = await POST(
      relayPost({ kind: 'mock', url: 'http://localhost:8775/acme/payments/2.0.0/pets' })
    );
    expect(response.status).toBe(403);
    expect((await response.json()).detail).toMatch(/mock is not/i);
  });
});
