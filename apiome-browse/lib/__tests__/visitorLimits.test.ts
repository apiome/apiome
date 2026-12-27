/**
 * The per-visitor limits of the search routes, the search page and "Generate sample" (REL-9, #8097).
 * The database is a stand-in that answers at once, so only the limits decide.
 */

import { NextRequest } from 'next/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const db = vi.hoisted(() => ({
  runCatalogSuggest: vi.fn(),
  runAllHitVersions: vi.fn(),
  runCatalogSearch: vi.fn(),
  runHitVersionsLookup: vi.fn(),
}));
const incoming = vi.hoisted(() => ({ headers: new Headers() }));
vi.mock('../db/search', () => db);
vi.mock('../db/helper', () => ({ searchPublicMcpCatalog: vi.fn() }));
vi.mock('next/headers', () => ({ headers: async () => incoming.headers }));
vi.mock('../../src/app/search/SearchClient', () => ({ SearchClient: () => null }));
vi.mock('../../src/app/search/TooManySearches', () => ({ TooManySearches: () => null }));

import { resetAvailability } from '../db/availability';
import {
  DEFAULT_SUGGEST_PER_MINUTE,
  UNKNOWN_ADDRESS_SHARE,
  VisitorLimiter,
  resetVisitorLimits,
} from '../http/visitorLimit';

const SITE = 'https://browse.example.test';
const ADA = '203.0.113.7';
const GRACE = '198.51.100.9';

const EMPTY = { rows: [], total: 0, truncated: false, kinds: [], tookMs: 1 };
const from = (address: string) => new Headers({ 'x-forwarded-for': address });

/** The routes under test: how to load one afresh, and one request to it. */
const ROUTES = {
  suggest: {
    variable: 'BROWSE_SUGGEST_PER_MINUTE',
    load: async () => (await import('../../src/app/api/search/suggest/route')).GET,
    request: (headers: Headers) => new Request(`${SITE}/api/search/suggest?q=order`, { headers }),
  },
  'hit-versions': {
    variable: 'BROWSE_HIT_VERSIONS_PER_MINUTE',
    load: async () => (await import('../../src/app/api/search/hit-versions/route')).GET,
    request: (headers: Headers) =>
      new Request(`${SITE}/api/search/hit-versions?id=v:1&type=version&tenant=a&project=b&version=1`, { headers }),
  },
  sample: {
    variable: 'BROWSE_TRY_IT_SAMPLE_PER_MINUTE',
    load: async () => (await import('../../src/app/api/try-it/sample/route')).POST,
    request: (headers: Headers) =>
      new Request(`${SITE}/api/try-it/sample`, {
        method: 'POST',
        headers,
        body: JSON.stringify({ schema: { type: 'string' } }),
      }),
  },
};

let warn: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  vi.useFakeTimers();
  vi.resetModules();
  resetAvailability();
  resetVisitorLimits();
  db.runCatalogSuggest.mockReset().mockResolvedValue(EMPTY);
  db.runAllHitVersions.mockReset().mockResolvedValue([]);
  db.runCatalogSearch.mockReset().mockResolvedValue(EMPTY);
  db.runHitVersionsLookup.mockReset().mockResolvedValue({ versions: {}, counts: {} });
  warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe.each(Object.entries(ROUTES))('%s', (_name, { variable, load, request }) => {
  it('answers 429 with Retry-After over the limit, while another address is still served', async () => {
    vi.stubEnv(variable, '2');
    const route = await load();
    expect((await route(request(from(ADA)))).status).toBe(200);
    expect((await route(request(from(ADA)))).status).toBe(200);
    const refused = await route(request(from(ADA)));
    expect(refused.status).toBe(429);
    expect(refused.headers.get('Retry-After')).toBe('30');
    expect(refused.headers.get('Cache-Control')).toBe('no-store');
    expect((await refused.json()).detail).toContain('from your address');
    expect((await route(request(from(GRACE)))).status).toBe(200);
    // The wait it names is enough.
    vi.advanceTimersByTime(30_000);
    expect((await route(request(from(ADA)))).status).toBe(200);
  });

  it('gives a forged X-Forwarded-For no fresh budget', async () => {
    vi.stubEnv(variable, '1');
    const route = await load();
    expect((await route(request(from(`192.0.2.1, ${ADA}`)))).status).toBe(200);
    expect((await route(request(from(`192.0.2.2, ${ADA}`)))).status).toBe(429);
  });
});

it('a refused suggestion runs no search', async () => {
  vi.stubEnv('BROWSE_SUGGEST_PER_MINUTE', '1');
  const route = await ROUTES.suggest.load();
  await route(ROUTES.suggest.request(from(ADA)));
  await route(ROUTES.suggest.request(from(ADA)));
  expect(db.runCatalogSuggest).toHaveBeenCalledTimes(1);
});

it('typing never meets the default limit', async () => {
  const route = await ROUTES.suggest.load();
  // The palette asks 160 ms after a key. Slower than that, every key is a request: 200 ms a key is the
  // most requests a typist can cause. Forty queries of 12 letters, with a second to read each result.
  for (let query = 0; query < 40; query += 1) {
    for (let letter = 0; letter < 12; letter += 1) {
      vi.advanceTimersByTime(200);
      expect((await route(ROUTES.suggest.request(from(ADA)))).status).toBe(200);
    }
    vi.advanceTimersByTime(1_000);
  }
});

describe('the search page', () => {
  /** Load the proxy and the page as Next does, apart, and visit the page as an address. */
  async function loadSite() {
    const { proxy } = await import('../../src/proxy');
    vi.resetModules();
    const { default: SearchPage } = await import('../../src/app/search/page');
    const { TooManySearches } = await import('../../src/app/search/TooManySearches');
    /** The proxy's refusal, or nothing when it lets the request through. */
    const viaProxy = (address: string, path = '/search?q=order') => {
      const response = proxy(new NextRequest(`${SITE}${path}`, { headers: from(address) }));
      return response.headers.has('x-middleware-next') ? undefined : response;
    };
    const render = async (address: string) => {
      incoming.headers = from(address);
      const element = await SearchPage({ searchParams: Promise.resolve({ q: 'order' }) });
      return element.type === TooManySearches ? 'refused' : 'results';
    };
    return { viaProxy, render };
  }

  it('answers 429 and says so once the budget is spent, for that address and that page only', async () => {
    vi.stubEnv('BROWSE_SEARCH_PER_MINUTE', '2');
    const { viaProxy, render } = await loadSite();
    for (let i = 0; i < 2; i += 1) {
      expect(viaProxy(ADA)).toBeUndefined();
      expect(await render(ADA)).toBe('results');
    }
    const refused = viaProxy(ADA);
    expect(refused?.status).toBe(429);
    expect(refused?.headers.get('Retry-After')).toBe('30');
    expect(await refused?.text()).toContain('Too many searches from your address.');
    expect(viaProxy(`192.0.2.1, ${ADA}`)?.status).toBe(429);
    expect(viaProxy(GRACE)).toBeUndefined();
    expect(viaProxy(ADA, '/')).toBeUndefined();
  });

  it('runs no search for a request that passed the proxy together with the last allowed one', async () => {
    vi.stubEnv('BROWSE_SEARCH_PER_MINUTE', '1');
    const { viaProxy, render } = await loadSite();
    expect([viaProxy(ADA), viaProxy(ADA)]).toEqual([undefined, undefined]);
    expect(await render(ADA)).toBe('results');
    expect(await render(ADA)).toBe('refused');
    expect(db.runCatalogSearch).toHaveBeenCalledTimes(1);
  });

  it('a prefetched link costs nothing: it passes the proxy and never runs the page', async () => {
    vi.stubEnv('BROWSE_SEARCH_PER_MINUTE', '1');
    const { viaProxy, render } = await loadSite();
    for (let i = 0; i < 10; i += 1) expect(viaProxy(ADA)).toBeUndefined();
    expect(await render(ADA)).toBe('results');
  });
});

describe('VisitorLimiter', () => {
  it('lets the callers without an address share one large bucket, and logs that once', () => {
    const limiter = new VisitorLimiter(2);
    const other = new VisitorLimiter(2);
    other.take(new Headers());
    for (let i = 0; i < 2 * UNKNOWN_ADDRESS_SHARE; i += 1) {
      expect(limiter.take(new Headers()).allowed).toBe(true);
    }
    expect(limiter.take(new Headers()).allowed).toBe(false);
    expect(limiter.take(from(ADA)).allowed).toBe(true);
    expect(warn).toHaveBeenCalledTimes(1);
    expect(warn.mock.calls[0][0]).toContain('X-Forwarded-For');
  });

  it('remembers a bounded number of addresses, however many call', () => {
    const limiter = new VisitorLimiter(DEFAULT_SUGGEST_PER_MINUTE);
    for (let i = 0; i < 25_000; i += 1) limiter.take(from(`10.${i >> 16}.${(i >> 8) & 255}.${i & 255}`));
    const { known, unknown } = limiter as unknown as Record<string, { buckets: Map<string, unknown> }>;
    expect(known.buckets.size).toBe(10_000);
    expect(unknown.buckets.size).toBe(0);
  });
});
