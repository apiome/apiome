/**
 * Tests for the Try It CORS-safe relay logic — SIM-3.2 (#4448).
 */

import { describe, expect, it, vi } from 'vitest';
import { base64ToBytes } from '../body';
import {
  checkTargetAllowed,
  crossOriginHeaders,
  deriveAllowedSpecOrigins,
  executeRelay,
  isBlockedIp,
  MAX_REQUEST_BODY_BYTES,
  parseRelayEnvelope,
  sanitizeRequestHeaders,
  sanitizeResponseHeaders,
  serverUrlWithDefaults,
  SSRF_BLOCKED_CODE,
  statusTextFor,
  type RelayHttpRequest,
  type RelayHttpResponse,
  type RelayPolicy,
  type RelayRequest,
} from '../relay';

/** A valid relay envelope, overridable per test. */
const envelope = (over: Record<string, unknown> = {}): Record<string, unknown> => ({
  url: 'https://api.example.com/pets/42',
  method: 'GET',
  headers: { 'X-Trace': 'abc' },
  body: null,
  target: { kind: 'custom', customHostConfirmed: true },
  context: { tenantSlug: 'acme', projectSlug: 'petstore', versionSlug: '1.2' },
  ...over,
});

/** A validated relay request, overridable per test. */
const relayRequest = (over: Partial<RelayRequest> = {}): RelayRequest => ({
  url: 'https://api.example.com/pets/42',
  method: 'GET',
  headers: {},
  body: null,
  target: { kind: 'custom', customHostConfirmed: true },
  context: { tenantSlug: 'acme', projectSlug: 'petstore', versionSlug: '1.2' },
  ...over,
});

const openPolicy: RelayPolicy = { mockBaseUrl: null, specOrigins: [] };

/** Wrap body text as the async-iterable stream shape the relay reads. */
function bodyStream(
  chunks: (string | Uint8Array)[],
  destroy = vi.fn()
): RelayHttpResponse['body'] {
  const encoder = new TextEncoder();
  const data = chunks.map((c) => (typeof c === 'string' ? encoder.encode(c) : c));
  const iterable = {
    async *[Symbol.asyncIterator]() {
      yield* data;
    },
    destroy,
  };
  return iterable;
}

/** A stubbed upstream response. */
function httpResponse(over: Partial<RelayHttpResponse> = {}): RelayHttpResponse {
  return {
    statusCode: 200,
    headers: { 'content-type': 'application/json' },
    body: bodyStream(['{"ok":true}']),
    ...over,
  };
}

/** Deps with a public-resolving DNS stub and a single canned response. */
function fakeDeps(
  httpRequest: RelayHttpRequest,
  over: Partial<Parameters<typeof executeRelay>[2]> = {}
) {
  return {
    httpRequest,
    resolve: vi.fn(async () => ['93.184.216.34']),
    ...over,
  };
}

describe('parseRelayEnvelope', () => {
  it('accepts a valid envelope and upper-cases the method', () => {
    const parsed = parseRelayEnvelope(envelope({ method: 'post', body: '{"a":1}' }));
    expect(parsed).toMatchObject({
      ok: true,
      request: { method: 'POST', body: '{"a":1}', url: 'https://api.example.com/pets/42' },
    });
  });

  it('rejects non-object payloads', () => {
    expect(parseRelayEnvelope(null)).toMatchObject({ ok: false });
    expect(parseRelayEnvelope('hi')).toMatchObject({ ok: false });
    expect(parseRelayEnvelope([1])).toMatchObject({ ok: false });
  });

  it('rejects missing or relative URLs', () => {
    expect(parseRelayEnvelope(envelope({ url: undefined }))).toMatchObject({ ok: false });
    expect(parseRelayEnvelope(envelope({ url: '/pets' }))).toMatchObject({ ok: false });
  });

  it('rejects non-http(s) schemes', () => {
    for (const url of ['ftp://example.com/x', 'file:///etc/passwd', 'gopher://example.com']) {
      expect(parseRelayEnvelope(envelope({ url }))).toMatchObject({ ok: false });
    }
  });

  it('rejects tunneling and diagnostic methods', () => {
    for (const method of ['CONNECT', 'TRACE', 'TRACK', 'trace']) {
      expect(parseRelayEnvelope(envelope({ method }))).toMatchObject({ ok: false });
    }
  });

  it('rejects malformed methods', () => {
    for (const method of ['GE T', 'GET\r\nHost: evil', '', 'X'.repeat(21), 7]) {
      expect(parseRelayEnvelope(envelope({ method }))).toMatchObject({ ok: false });
    }
  });

  it('rejects header injection attempts', () => {
    expect(
      parseRelayEnvelope(envelope({ headers: { 'X-Bad\r\nHost': 'x' } }))
    ).toMatchObject({ ok: false });
    expect(
      parseRelayEnvelope(envelope({ headers: { 'X-Bad': 'a\r\nHost: evil' } }))
    ).toMatchObject({ ok: false });
    expect(parseRelayEnvelope(envelope({ headers: { 'X-Bad': 42 } }))).toMatchObject({
      ok: false,
    });
  });

  it('rejects header values the HTTP client would refuse to send (RCB-7)', () => {
    for (const value of ['日本', 'caf\u0119', 'a\u0001b', 'a\u007fb']) {
      expect(parseRelayEnvelope(envelope({ headers: { 'X-Name': value } }))).toEqual({
        ok: false,
        detail: 'Invalid value for header X-Name.',
      });
    }
    // Tabs and Latin-1 are sendable.
    expect(parseRelayEnvelope(envelope({ headers: { 'X-Name': 'a\tcaf\u00e9' } }))).toMatchObject({
      ok: true,
    });
  });

  it('rejects request bodies over the cap', () => {
    const body = 'x'.repeat(MAX_REQUEST_BODY_BYTES + 1);
    expect(parseRelayEnvelope(envelope({ body }))).toMatchObject({ ok: false });
  });

  it('rejects bad target kinds and non-boolean confirmations', () => {
    expect(parseRelayEnvelope(envelope({ target: { kind: 'other' } }))).toMatchObject({
      ok: false,
    });
    expect(
      parseRelayEnvelope(envelope({ target: { kind: 'custom', customHostConfirmed: 'yes' } }))
    ).toMatchObject({ ok: false });
  });

  it('rejects missing context slugs', () => {
    expect(parseRelayEnvelope(envelope({ context: {} }))).toMatchObject({ ok: false });
    expect(
      parseRelayEnvelope(envelope({ context: { tenantSlug: 'a', projectSlug: 'b' } }))
    ).toMatchObject({ ok: false });
  });
});

describe('isBlockedIp', () => {
  it.each([
    '127.0.0.1',
    '127.255.255.254',
    '10.0.0.1',
    '10.255.255.255',
    '172.16.0.1',
    '172.31.255.255',
    '192.168.0.1',
    '192.168.255.255',
    '169.254.169.254', // cloud metadata
    '169.254.0.1',
    '100.100.100.200', // Alibaba metadata (CGNAT range)
    '100.64.0.1',
    '0.0.0.0',
    '192.0.0.8',
    '198.18.0.1',
    '224.0.0.1',
    '255.255.255.255',
  ])('blocks IPv4 %s', (ip) => {
    expect(isBlockedIp(ip)).toBe(true);
  });

  it.each(['8.8.8.8', '1.1.1.1', '93.184.216.34', '172.32.0.1', '100.128.0.1', '169.253.1.1'])(
    'allows public IPv4 %s',
    (ip) => {
      expect(isBlockedIp(ip)).toBe(false);
    }
  );

  it.each([
    '::1',
    '::',
    'fe80::1',
    'fe80::1%eth0',
    'fc00::1',
    'fd12:3456::1',
    'fec0::1',
    'ff02::1',
    '::ffff:10.0.0.1', // mapped RFC1918
    '::ffff:169.254.169.254', // mapped metadata
    '64:ff9b::a00:1', // NAT64-embedded 10.0.0.1
    '2002:a00:1::', // 6to4-embedded 10.0.0.1
    '[::1]', // bracketed, as URL hostnames arrive
    '::7f00:1', // IPv4-compatible 127.0.0.1
    '::10.0.0.1', // IPv4-compatible, dotted
    '::808:808', // IPv4-compatible is deprecated: blocked whatever it embeds
    '64:ff9b:1::1', // local-use NAT64
    '64:ff9b:1:ffff::a00:1',
    '2001::1', // Teredo
    '2001:0:4136:e378:8000:63bf:3fff:fdd2',
    '2001:db8::1', // documentation
    '2001:db8:ffff::1',
  ])('blocks IPv6 %s', (ip) => {
    expect(isBlockedIp(ip)).toBe(true);
  });

  it.each([
    '2606:4700::1111',
    '::ffff:8.8.8.8',
    '2400:cb00::1',
    '64:ff9b::808:808', // NAT64-embedded 8.8.8.8
    '2001:4860:4860::8888', // next to Teredo and the documentation range
    '2001:db9::1',
  ])(
    'allows public IPv6 %s',
    (ip) => {
      expect(isBlockedIp(ip)).toBe(false);
    }
  );

  it('blocks unparseable input (fail closed)', () => {
    expect(isBlockedIp('not-an-ip')).toBe(true);
    expect(isBlockedIp('1.2.3.4.5')).toBe(true);
    expect(isBlockedIp('::gggg')).toBe(true);
    expect(isBlockedIp('1::2::3')).toBe(true);
  });
});

describe('serverUrlWithDefaults / deriveAllowedSpecOrigins', () => {
  it('substitutes variable defaults and first enum values', () => {
    expect(
      serverUrlWithDefaults('https://{env}.example.com/{base}', {
        env: { default: 'api' },
        base: { enum: ['v1', 'v2'] },
      })
    ).toBe('https://api.example.com/v1');
  });

  it('leaves unresolvable variables in place', () => {
    expect(serverUrlWithDefaults('https://{env}.example.com', {})).toBe(
      'https://{env}.example.com'
    );
    expect(serverUrlWithDefaults('https://{env}.example.com', null)).toBe(
      'https://{env}.example.com'
    );
  });

  it('derives unique origins and skips unusable rows', () => {
    expect(
      deriveAllowedSpecOrigins([
        { url: 'https://api.example.com/v1' },
        { url: 'https://api.example.com/v2' }, // same origin
        { url: 'https://{env}.example.com', variables: { env: { default: 'staging' } } },
        { url: 'https://{env}.example.com', variables: null }, // unresolved template
        { url: '/relative' },
        { url: 'ftp://files.example.com' },
        { url: '' },
      ])
    ).toEqual(['https://api.example.com', 'https://staging.example.com']);
  });
});

describe('checkTargetAllowed', () => {
  const policy: RelayPolicy = {
    mockBaseUrl: 'http://mock.example.com/acme/petstore/1.2',
    specOrigins: ['https://api.example.com'],
  };

  it('allows mock targets under the version’s mock base URL', () => {
    expect(
      checkTargetAllowed('http://mock.example.com/acme/petstore/1.2/pets', { kind: 'mock' }, policy)
    ).toEqual({ allowed: true });
  });

  it('refuses mock targets when the mock is disabled or the origin differs', () => {
    expect(
      checkTargetAllowed('http://mock.example.com/x', { kind: 'mock' }, openPolicy)
    ).toMatchObject({ allowed: false });
    expect(
      checkTargetAllowed('http://other.example.com/x', { kind: 'mock' }, policy)
    ).toMatchObject({ allowed: false });
  });

  it('allows only the path of a mock base URL that has one, not its whole host (RCB-6)', () => {
    const shared: RelayPolicy = {
      mockBaseUrl: 'https://api.example.com/mock/acme/petstore/1.2',
      specOrigins: [],
    };
    const verdict = (path: string) =>
      checkTargetAllowed(`https://api.example.com${path}`, { kind: 'mock' }, shared).allowed;
    expect(verdict('/mock/acme/petstore/1.2/pets')).toBe(true);
    expect(verdict('/acme/petstore/1.2/pets')).toBe(false);
    expect(verdict('/admin')).toBe(false);
  });

  it('allows spec targets only for declared origins', () => {
    expect(checkTargetAllowed('https://api.example.com/pets', { kind: 'spec' }, policy)).toEqual({
      allowed: true,
    });
    expect(
      checkTargetAllowed('https://evil.example.com/pets', { kind: 'spec' }, policy)
    ).toMatchObject({ allowed: false });
    // Same host, different port/scheme is a different origin.
    expect(
      checkTargetAllowed('http://api.example.com/pets', { kind: 'spec' }, policy)
    ).toMatchObject({ allowed: false });
  });

  it('allows custom targets only with explicit confirmation', () => {
    expect(
      checkTargetAllowed(
        'https://anything.example.com/x',
        { kind: 'custom', customHostConfirmed: true },
        policy
      )
    ).toEqual({ allowed: true });
    expect(
      checkTargetAllowed('https://anything.example.com/x', { kind: 'custom' }, policy)
    ).toMatchObject({ allowed: false });
  });
});

describe('header hygiene', () => {
  it('strips cookies and transport headers from requests and pins identity encoding', () => {
    const clean = sanitizeRequestHeaders({
      Cookie: 'session=secret',
      Host: 'evil.example.com',
      'Content-Length': '999',
      'Transfer-Encoding': 'chunked',
      'Accept-Encoding': 'gzip',
      'Proxy-Authorization': 'Basic xxx',
      'Content-Type': 'application/json',
      Authorization: 'Bearer token',
      'X-Trace': 'abc',
    });
    expect(clean).toEqual({
      'Content-Type': 'application/json',
      Authorization: 'Bearer token',
      'X-Trace': 'abc',
      'accept-encoding': 'identity',
    });
  });

  it('keeps only the allow-listed headers for cross-origin redirects (RCB-7)', () => {
    const kept = {
      Accept: 'application/json',
      'Accept-Language': 'en',
      'Content-Type': 'application/json',
      'User-Agent': 'test',
      'accept-encoding': 'identity',
    };
    expect(
      crossOriginHeaders({
        ...kept,
        Authorization: 'Bearer token',
        'X-API-Key': 'k',
        'x-access-token': 't',
        'X-Goog-Api-Key': 'k',
        apikey: 'k',
        'X-Custom-Key': 'k',
        'X-Trace': 'abc',
      })
    ).toEqual(kept);
  });

  it('strips Set-Cookie from responses and joins multi-valued headers', () => {
    expect(
      sanitizeResponseHeaders({
        'set-cookie': ['a=1', 'b=2'],
        'Set-Cookie2': 'c=3',
        vary: ['Accept', 'Origin'],
        'content-type': 'application/json',
        empty: undefined,
      })
    ).toEqual({ vary: 'Accept, Origin', 'content-type': 'application/json' });
  });
});

describe('executeRelay', () => {
  it('relays an allowed request and returns the envelope with timing and size', async () => {
    let time = 1000;
    const httpRequest = vi.fn<RelayHttpRequest>(async () => {
      time += 120;
      return httpResponse();
    });
    const outcome = await executeRelay(
      relayRequest({ headers: { Cookie: 'secret', 'X-Trace': 'abc' } }),
      openPolicy,
      fakeDeps(httpRequest, { now: () => time })
    );
    expect(outcome).toEqual({
      kind: 'response',
      envelope: {
        status: 200,
        statusText: 'OK',
        headers: { 'content-type': 'application/json' },
        body: '{"ok":true}',
        bodyEncoding: 'text',
        durationMs: 120,
        sizeBytes: 11,
        truncated: false,
      },
    });
    // Cookie never reaches the target; the trace header does.
    const sentHeaders = httpRequest.mock.calls[0][1].headers;
    expect(sentHeaders).not.toHaveProperty('Cookie');
    expect(sentHeaders).toMatchObject({ 'X-Trace': 'abc' });
  });

  it('refuses targets failing the allow-policy without touching the network', async () => {
    const httpRequest = vi.fn();
    const outcome = await executeRelay(
      relayRequest({ target: { kind: 'custom' } }), // unconfirmed
      openPolicy,
      fakeDeps(httpRequest)
    );
    expect(outcome).toMatchObject({ kind: 'refused' });
    expect(httpRequest).not.toHaveBeenCalled();
  });

  it('refuses literal metadata, RFC1918, and loopback IP targets', async () => {
    const httpRequest = vi.fn();
    for (const host of ['169.254.169.254', '10.0.0.5', '127.0.0.1', '[::1]', '192.168.1.10']) {
      const outcome = await executeRelay(
        relayRequest({ url: `http://${host}/latest/meta-data/` }),
        openPolicy,
        fakeDeps(httpRequest)
      );
      expect(outcome).toMatchObject({ kind: 'refused', detail: expect.stringContaining('SSRF') });
    }
    expect(httpRequest).not.toHaveBeenCalled();
  });

  it('refuses hostnames whose resolved addresses include a blocked IP', async () => {
    const httpRequest = vi.fn();
    const outcome = await executeRelay(
      relayRequest({ url: 'https://rebind.example.com/x' }),
      openPolicy,
      fakeDeps(httpRequest, {
        resolve: vi.fn(async () => ['93.184.216.34', '169.254.169.254']),
      })
    );
    expect(outcome).toMatchObject({ kind: 'refused', detail: expect.stringContaining('SSRF') });
    expect(httpRequest).not.toHaveBeenCalled();
  });

  it('returns a 502 gateway envelope when the host does not resolve', async () => {
    const outcome = await executeRelay(
      relayRequest({ url: 'https://nxdomain.example.com/x' }),
      openPolicy,
      fakeDeps(vi.fn(), { resolve: vi.fn(async () => Promise.reject(new Error('ENOTFOUND'))) })
    );
    expect(outcome).toMatchObject({
      kind: 'response',
      envelope: { status: 502, body: expect.stringContaining('Could not resolve') },
    });
  });

  it('treats a connect-time SSRF block (DNS rebinding defense) as a refusal', async () => {
    const blocked = Object.assign(new Error('blocked'), { code: SSRF_BLOCKED_CODE });
    const outcome = await executeRelay(
      relayRequest(),
      openPolicy,
      fakeDeps(vi.fn(async () => Promise.reject(blocked)))
    );
    expect(outcome).toMatchObject({ kind: 'refused', detail: expect.stringContaining('SSRF') });
  });

  it('returns a 502 gateway envelope for connection failures', async () => {
    const outcome = await executeRelay(
      relayRequest(),
      openPolicy,
      fakeDeps(vi.fn(async () => Promise.reject(new Error('connect ECONNREFUSED'))))
    );
    expect(outcome).toMatchObject({
      kind: 'response',
      envelope: { status: 502, statusText: 'Bad Gateway', truncated: false },
    });
  });

  it('truncates bodies at the cap with a truncated flag', async () => {
    const big = 'x'.repeat(700);
    const outcome = await executeRelay(
      relayRequest(),
      openPolicy,
      fakeDeps(
        vi.fn(async () => httpResponse({ body: bodyStream([big, big]) })),
        { maxBodyBytes: 1000 }
      )
    );
    expect(outcome).toMatchObject({
      kind: 'response',
      envelope: { status: 200, sizeBytes: 1000, truncated: true },
    });
    if (outcome.kind === 'response') {
      expect(outcome.envelope.body).toHaveLength(1000);
    }
  });

  it('does not flag bodies that end exactly at the cap', async () => {
    const outcome = await executeRelay(
      relayRequest(),
      openPolicy,
      fakeDeps(
        vi.fn(async () => httpResponse({ body: bodyStream(['x'.repeat(1000)]) })),
        { maxBodyBytes: 1000 }
      )
    );
    expect(outcome).toMatchObject({
      kind: 'response',
      envelope: { sizeBytes: 1000, truncated: false },
    });
  });

  it('aborts at the time budget and returns a 504 gateway envelope', async () => {
    const httpRequest: RelayHttpRequest = (_url, init) =>
      new Promise((_resolvePromise, rejectPromise) => {
        init.signal.addEventListener('abort', () => rejectPromise(new Error('aborted')));
      });
    const outcome = await executeRelay(
      relayRequest(),
      openPolicy,
      fakeDeps(httpRequest, { timeoutMs: 25 })
    );
    expect(outcome).toMatchObject({
      kind: 'response',
      envelope: { status: 504, statusText: 'Gateway Timeout' },
    });
  });

  it('returns the 504 envelope when the resolver never answers (RCB-7)', async () => {
    const httpRequest = vi.fn<RelayHttpRequest>();
    const outcome = await executeRelay(
      relayRequest(),
      openPolicy,
      fakeDeps(httpRequest, { resolve: () => new Promise(() => {}), timeoutMs: 25 })
    );
    expect(outcome).toMatchObject({
      kind: 'response',
      envelope: { status: 504, gateway: true, body: expect.stringContaining('did not respond') },
    });
    expect(httpRequest).not.toHaveBeenCalled();
  });

  it('returns the 504 envelope when the HTTP client ignores the abort while connecting (RCB-7)', async () => {
    const httpRequest = vi.fn<RelayHttpRequest>(() => new Promise(() => {}));
    const outcome = await executeRelay(
      relayRequest(),
      openPolicy,
      fakeDeps(httpRequest, { timeoutMs: 25 })
    );
    expect(outcome).toMatchObject({
      kind: 'response',
      envelope: { status: 504, gateway: true, body: expect.stringContaining('did not respond') },
    });
    expect(httpRequest).toHaveBeenCalledTimes(1);
  });

  it('refuses localhost names without asking the resolver', async () => {
    const resolve = vi.fn(async () => ['93.184.216.34']);
    for (const host of ['localhost', 'LOCALHOST.', 'api.localhost']) {
      const outcome = await executeRelay(
        relayRequest({ url: `http://${host}:8000/` }),
        openPolicy,
        fakeDeps(vi.fn(), { resolve })
      );
      expect(outcome).toMatchObject({ kind: 'refused', detail: expect.stringContaining('SSRF') });
    }
    expect(resolve).not.toHaveBeenCalled();
  });

  it.each([
    ['ECONNREFUSED', 'the connection was refused'],
    ['ENOTFOUND', 'the host name could not be resolved'],
    ['UND_ERR_CONNECT_TIMEOUT', 'the connection timed out'],
    ['UND_ERR_SOCKET', 'the connection was closed'],
    ['CERT_HAS_EXPIRED', 'its TLS certificate could not be verified'],
    ['SOMETHING_ELSE', 'the request failed'],
  ])('describes %s with a fixed phrase, never the raw error (RCB-7)', async (code, phrase) => {
    const raw = Object.assign(new Error('connect 127.0.0.1:8775 raw detail'), { code });
    for (const err of [raw, new Error('raw detail', { cause: raw })]) {
      const outcome = await executeRelay(
        relayRequest(),
        openPolicy,
        fakeDeps(vi.fn(async () => Promise.reject(err)))
      );
      expect(outcome).toMatchObject({
        kind: 'response',
        envelope: {
          status: 502,
          body: `Relay notice: could not reach https://api.example.com (${phrase}).`,
        },
      });
    }
  });

  it('flags the body as truncated when the stream aborts mid-read', async () => {
    const body: RelayHttpResponse['body'] = {
      async *[Symbol.asyncIterator]() {
        yield new TextEncoder().encode('partial');
        throw new Error('aborted');
      },
    };
    const outcome = await executeRelay(
      relayRequest(),
      openPolicy,
      fakeDeps(vi.fn(async () => httpResponse({ body })))
    );
    expect(outcome).toMatchObject({
      kind: 'response',
      envelope: { body: 'partial', truncated: true },
    });
  });

  it('follows redirects and re-checks the SSRF guard on every hop', async () => {
    const destroy = vi.fn();
    const httpRequest = vi.fn(async () =>
      httpResponse({
        statusCode: 302,
        headers: { location: 'http://internal.example.com/admin' },
        body: bodyStream([], destroy),
      })
    );
    const resolve = vi.fn(async (hostname: string) =>
      hostname === 'internal.example.com' ? ['10.0.0.7'] : ['93.184.216.34']
    );
    const outcome = await executeRelay(
      relayRequest(),
      openPolicy,
      fakeDeps(httpRequest, { resolve })
    );
    expect(outcome).toMatchObject({ kind: 'refused', detail: expect.stringContaining('SSRF') });
    expect(httpRequest).toHaveBeenCalledTimes(1);
    expect(destroy).toHaveBeenCalled();
  });

  it('rewrites 303 redirects to GET, drops the body, and strips credentials cross-origin', async () => {
    const calls: { url: string; method: string; headers: Record<string, string>; body: string | null }[] = [];
    const httpRequest: RelayHttpRequest = async (url, init) => {
      calls.push({ url, method: init.method, headers: init.headers, body: init.body });
      if (calls.length === 1) {
        return httpResponse({
          statusCode: 303,
          headers: { location: 'https://other.example.com/created' },
          body: bodyStream([]),
        });
      }
      return httpResponse({ body: bodyStream(['done']) });
    };
    const outcome = await executeRelay(
      relayRequest({
        method: 'POST',
        body: '{"a":1}',
        headers: { Authorization: 'Bearer t', 'Content-Type': 'application/json', 'X-Trace': 'z' },
      }),
      openPolicy,
      fakeDeps(httpRequest)
    );
    expect(outcome).toMatchObject({ kind: 'response', envelope: { status: 200, body: 'done' } });
    expect(calls).toHaveLength(2);
    expect(calls[1]).toMatchObject({
      url: 'https://other.example.com/created',
      method: 'GET',
      body: null,
    });
    expect(calls[1].headers).not.toHaveProperty('Authorization');
    expect(calls[1].headers).not.toHaveProperty('Content-Type');
    expect(calls[1].headers).not.toHaveProperty('X-Trace');
  });

  it('never sends a header it does not know across origins, on any later hop (RCB-7)', async () => {
    const locations = [
      'https://api.example.com/v2', // same origin: the key goes along
      'https://other.example.com/', // another origin: it does not
      'https://api.example.com/v3', // nor when the chain comes back
    ];
    const sent: Record<string, string>[] = [];
    const httpRequest: RelayHttpRequest = async (_url, init) => {
      const location = locations[sent.length];
      sent.push(init.headers);
      return location
        ? httpResponse({ statusCode: 307, headers: { location }, body: bodyStream([]) })
        : httpResponse();
    };
    await executeRelay(
      relayRequest({ headers: { 'X-Custom-Key': 'secret', Accept: 'application/json' } }),
      openPolicy,
      fakeDeps(httpRequest)
    );
    expect(sent.map((headers) => headers['X-Custom-Key'])).toEqual([
      'secret',
      'secret',
      undefined,
      undefined,
    ]);
    expect(sent[3]).toEqual({ Accept: 'application/json', 'accept-encoding': 'identity' });
  });

  it('keeps method and body on 307 redirects within the same origin', async () => {
    const calls: { method: string; body: string | null; headers: Record<string, string> }[] = [];
    const httpRequest: RelayHttpRequest = async (_url, init) => {
      calls.push({ method: init.method, body: init.body, headers: init.headers });
      if (calls.length === 1) {
        return httpResponse({
          statusCode: 307,
          headers: { location: '/v2/pets' },
          body: bodyStream([]),
        });
      }
      return httpResponse();
    };
    await executeRelay(
      relayRequest({ method: 'POST', body: '{"a":1}', headers: { Authorization: 'Bearer t' } }),
      openPolicy,
      fakeDeps(httpRequest)
    );
    expect(calls[1]).toMatchObject({ method: 'POST', body: '{"a":1}' });
    expect(calls[1].headers).toMatchObject({ Authorization: 'Bearer t' });
  });

  it('refuses redirects to non-http(s) schemes', async () => {
    const httpRequest = vi.fn(async () =>
      httpResponse({
        statusCode: 302,
        headers: { location: 'file:///etc/passwd' },
        body: bodyStream([]),
      })
    );
    const outcome = await executeRelay(relayRequest(), openPolicy, fakeDeps(httpRequest));
    expect(outcome).toMatchObject({ kind: 'refused' });
  });

  it('relays the final 3xx once the redirect cap is reached', async () => {
    const httpRequest = vi.fn(async () =>
      httpResponse({
        statusCode: 302,
        headers: { location: 'https://api.example.com/loop' },
        body: bodyStream(['moved']),
      })
    );
    const outcome = await executeRelay(
      relayRequest(),
      openPolicy,
      fakeDeps(httpRequest, { maxRedirects: 2 })
    );
    expect(outcome).toMatchObject({ kind: 'response', envelope: { status: 302, body: 'moved' } });
    expect(httpRequest).toHaveBeenCalledTimes(3);
  });

  it('exempts the version’s mock from the IP guard', async () => {
    const httpRequest = vi.fn<RelayHttpRequest>(async () => httpResponse({ body: bodyStream(['mocked']) }));
    const resolve = vi.fn(async () => ['127.0.0.1']);
    const policy: RelayPolicy = { mockBaseUrl: 'http://localhost:8775/acme/petstore/1.2', specOrigins: [] };
    const outcome = await executeRelay(
      relayRequest({
        url: 'http://localhost:8775/acme/petstore/1.2/pets',
        target: { kind: 'mock' },
      }),
      policy,
      fakeDeps(httpRequest, { resolve })
    );
    expect(outcome).toMatchObject({ kind: 'response', envelope: { status: 200, body: 'mocked' } });
    // No DNS pre-check ran and the unguarded connection path was requested.
    expect(resolve).not.toHaveBeenCalled();
    expect(httpRequest.mock.calls[0][1].ipGuard).toBe(false);
  });

  it('re-applies the IP guard when the mock redirects away from its origin', async () => {
    const httpRequest = vi.fn(async () =>
      httpResponse({
        statusCode: 302,
        headers: { location: 'http://169.254.169.254/latest/meta-data/' },
        body: bodyStream([]),
      })
    );
    const policy: RelayPolicy = { mockBaseUrl: 'http://localhost:8775/acme/petstore/1.2', specOrigins: [] };
    const outcome = await executeRelay(
      relayRequest({ url: 'http://localhost:8775/acme/petstore/1.2/pets', target: { kind: 'mock' } }),
      policy,
      fakeDeps(httpRequest)
    );
    expect(outcome).toMatchObject({ kind: 'refused', detail: expect.stringContaining('SSRF') });
  });

  // RCB-6 (#7585): the exemption follows the kind of target asked for, not each hop's URL.
  describe('the mock exemption is for mock targets, on the first hop, under the version', () => {
    const MOCK_BASE_URL = 'http://localhost:8775/acme/petstore/1.2';
    const policy: RelayPolicy = {
      mockBaseUrl: MOCK_BASE_URL,
      specOrigins: ['https://api.example.com', 'http://localhost:8775'],
    };
    /** `localhost` is loopback; every other host is public. */
    const resolve = vi.fn(async (hostname: string) =>
      hostname === 'localhost' ? ['127.0.0.1'] : ['93.184.216.34']
    );
    /** An upstream that redirects its first request to `location` and answers any other. */
    const redirectingTo = (location: string) =>
      vi
        .fn<RelayHttpRequest>(async () => httpResponse())
        .mockImplementationOnce(async () =>
          httpResponse({ statusCode: 307, headers: { location }, body: bodyStream([]) })
        );

    it.each([
      ['spec', { kind: 'spec' }],
      ['custom', { kind: 'custom', customHostConfirmed: true }],
    ] as const)('refuses a redirect into the mock origin from a %s target', async (_kind, target) => {
      const httpRequest = redirectingTo(`${MOCK_BASE_URL}/__capture__/field-usage`);
      const outcome = await executeRelay(
        relayRequest({ method: 'POST', body: '{"a":1}', target }),
        policy,
        fakeDeps(httpRequest, { resolve })
      );
      expect(outcome).toMatchObject({ kind: 'refused', detail: expect.stringContaining('SSRF') });
      expect(httpRequest).toHaveBeenCalledTimes(1);
      expect(httpRequest.mock.calls[0][1].ipGuard).toBe(true);
    });

    it('guards a redirect from the mock back into its own origin', async () => {
      const httpRequest = redirectingTo(`${MOCK_BASE_URL}/pets/1`);
      const outcome = await executeRelay(
        relayRequest({ url: `${MOCK_BASE_URL}/pets`, target: { kind: 'mock' } }),
        policy,
        fakeDeps(httpRequest, { resolve })
      );
      expect(outcome).toMatchObject({ kind: 'refused', detail: expect.stringContaining('SSRF') });
      expect(httpRequest).toHaveBeenCalledTimes(1);
    });

    it('guards a spec server declared on the mock origin', async () => {
      const httpRequest = vi.fn<RelayHttpRequest>(async () => httpResponse());
      const outcome = await executeRelay(
        relayRequest({ url: `${MOCK_BASE_URL}/pets`, target: { kind: 'spec' } }),
        policy,
        fakeDeps(httpRequest, { resolve })
      );
      expect(outcome).toMatchObject({ kind: 'refused', detail: expect.stringContaining('SSRF') });
      expect(httpRequest).not.toHaveBeenCalled();
    });

    it.each([
      'http://localhost:8775/__preview__',
      'http://localhost:8775/acme/petstore/1.20/pets',
      'http://localhost:8775/acme/petstore/1.2/../../../__preview__',
      'http://localhost:8775/acme/petstore/1.2/%2e%2e/2.0/pets',
    ])('refuses a mock target outside the version: %s', async (url) => {
      const httpRequest = vi.fn<RelayHttpRequest>(async () => httpResponse());
      const outcome = await executeRelay(
        relayRequest({ url, target: { kind: 'mock' } }),
        policy,
        fakeDeps(httpRequest, { resolve })
      );
      expect(outcome).toMatchObject({ kind: 'refused' });
      expect(httpRequest).not.toHaveBeenCalled();
    });
  });

  it('never leaks Set-Cookie back to the browser', async () => {
    const outcome = await executeRelay(
      relayRequest(),
      openPolicy,
      fakeDeps(
        vi.fn(async () =>
          httpResponse({
            headers: { 'set-cookie': ['sid=secret'], 'content-type': 'text/plain' },
            body: bodyStream(['ok']),
          })
        )
      )
    );
    expect(outcome).toMatchObject({
      kind: 'response',
      envelope: { headers: { 'content-type': 'text/plain' } },
    });
    if (outcome.kind === 'response') {
      expect(outcome.envelope.headers).not.toHaveProperty('set-cookie');
    }
  });
});

describe('statusTextFor', () => {
  it('maps common codes and falls back to an empty string', () => {
    expect(statusTextFor(200)).toBe('OK');
    expect(statusTextFor(504)).toBe('Gateway Timeout');
    expect(statusTextFor(299)).toBe('');
  });
});

describe('executeRelay — body encoding (SIM-3.3)', () => {
  it('relays text bodies as text', async () => {
    const outcome = await executeRelay(
      relayRequest(),
      openPolicy,
      fakeDeps(vi.fn(async () => httpResponse()))
    );
    expect(outcome).toMatchObject({
      kind: 'response',
      envelope: { body: '{"ok":true}', bodyEncoding: 'text' },
    });
  });

  it('relays binary bodies base64-encoded, byte-exact', async () => {
    const png = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, 0xff]);
    const outcome = await executeRelay(
      relayRequest(),
      openPolicy,
      fakeDeps(
        vi.fn(async () =>
          httpResponse({ headers: { 'content-type': 'image/png' }, body: bodyStream([png]) })
        )
      )
    );
    expect(outcome.kind).toBe('response');
    if (outcome.kind === 'response') {
      expect(outcome.envelope.bodyEncoding).toBe('base64');
      expect(outcome.envelope.sizeBytes).toBe(png.length);
      expect(Array.from(base64ToBytes(outcome.envelope.body))).toEqual(Array.from(png));
    }
  });

  it('keeps a text body viewable as text when the cap cuts a codepoint in half', async () => {
    // 'ab' + 4-byte dog emoji; a 4-byte cap slices the emoji after its second byte.
    const bytes = new TextEncoder().encode('ab🐕');
    const outcome = await executeRelay(
      relayRequest(),
      openPolicy,
      fakeDeps(vi.fn(async () => httpResponse({ body: bodyStream([bytes]) })), {
        maxBodyBytes: 4,
      })
    );
    expect(outcome).toMatchObject({
      kind: 'response',
      envelope: { body: 'ab', bodyEncoding: 'text', truncated: true, sizeBytes: 4 },
    });
  });

  it('flags synthesized gateway envelopes so the viewer can phrase them as failures', async () => {
    const unreachable = await executeRelay(
      relayRequest(),
      openPolicy,
      fakeDeps(
        vi.fn(async () => {
          throw new Error('ECONNREFUSED');
        })
      )
    );
    expect(unreachable).toMatchObject({
      kind: 'response',
      envelope: { status: 502, gateway: true, bodyEncoding: 'text' },
    });

    const timedOut = await executeRelay(
      relayRequest(),
      openPolicy,
      fakeDeps(
        vi.fn(
          (_url, init) =>
            new Promise((_resolve, reject) => {
              init.signal.addEventListener('abort', () => reject(new Error('aborted')));
            })
        ) as unknown as RelayHttpRequest,
        { timeoutMs: 5 }
      )
    );
    expect(timedOut).toMatchObject({
      kind: 'response',
      envelope: { status: 504, gateway: true },
    });
  });

  it('does not flag genuine upstream responses as gateway failures', async () => {
    const outcome = await executeRelay(
      relayRequest(),
      openPolicy,
      fakeDeps(vi.fn(async () => httpResponse({ statusCode: 502, body: bodyStream(['upstream said no']) })))
    );
    expect(outcome.kind).toBe('response');
    if (outcome.kind === 'response') {
      expect(outcome.envelope.status).toBe(502);
      expect(outcome.envelope.gateway).toBeUndefined();
    }
  });
});
