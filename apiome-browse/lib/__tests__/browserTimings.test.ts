/**
 * Browse reports how its pages felt (OPS-1.15, #8188): its list of pages, the sampling rate the proxy sends, and
 * `POST /api/browser-timings`. What is measured is tested with the shared module, in
 * `apiome-ui/tests/browser-timings-measure.test.tsx`.
 */

import { readdirSync } from 'node:fs';
import path from 'node:path';
import { NextRequest } from 'next/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { POST } from '../../src/app/api/browser-timings/route';
import { proxy } from '../../src/proxy';
import { REPORTS_PER_MINUTE } from '../browserTimings/endpoint';
import { routeTemplate } from '../browserTimings/report';
import { BROWSE_PAGES } from '../browserTimings/routes';
import { CACHED_ROUTE_REWRITES } from '../cached-routes';

const APP = path.join(__dirname, '..', '..', 'src', 'app');

/** The route of every `page.tsx` under `directory`. */
function pages(directory: string = APP): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    if (entry.isDirectory()) return pages(path.join(directory, entry.name));
    return entry.name === 'page.tsx' ? [`/${path.relative(APP, directory)}`] : [];
  });
}

const report = { route: '/tenant/[tenantSlug]', page_load_ms: 1080, click_delay_ms: 68 };
const rest = vi.fn();
let visitor = 0;

/** A browser's request, from a visitor of its own. */
function request(body: unknown = report, headers: Record<string, string> = {}): Request {
  const text = JSON.stringify(body);
  return new Request('http://localhost:3001/api/browser-timings', {
    method: 'POST',
    body: text,
    headers: {
      'Content-Type': 'application/json',
      'Content-Length': String(text.length),
      'X-Forwarded-For': `203.0.113.${visitor}`,
      'Sec-Fetch-Site': 'same-origin',
      ...headers,
    },
  });
}

beforeEach(() => {
  visitor += 1;
  rest.mockReset().mockImplementation(async () => new Response(null, { status: 204 }));
  vi.stubGlobal('fetch', rest);
  vi.stubEnv('APIOME_REST_INTERNAL_BASE_URL', 'http://rest:8000/v1');
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe('the list of pages', () => {
  it('holds every page a visitor can be on, under the address they see', () => {
    const rewritten = new Set(CACHED_ROUTE_REWRITES.map((rewrite) => rewrite.source));
    const visited = [...pages().filter((route) => !route.startsWith('/shared/')), ...rewritten];
    expect([...BROWSE_PAGES].sort()).toEqual(visited.sort());
  });

  it('names a page without what the visitor opened', () => {
    expect(routeTemplate('/', BROWSE_PAGES)).toBe('/');
    expect(routeTemplate('/tenant/acme-corp/products', BROWSE_PAGES)).toBe('/tenant/[tenantSlug]/products');
    expect(routeTemplate('/tenant/acme-corp/orders-api/1.1.0', BROWSE_PAGES)).toBe(
      '/tenant/[tenantSlug]/[projectSlug]/[versionSlug]'
    );
    expect(routeTemplate('/acme-corp', BROWSE_PAGES)).toBeNull();
  });
});

describe('the proxy', () => {
  const header = () => proxy(new NextRequest('http://localhost:3001/mcp')).headers.get('server-timing');

  it('tells a page the sampling rate as it is set now', () => {
    expect(header()).toBe('apiome-browser-timings;dur=0.1');
    vi.stubEnv('APIOME_BROWSER_TIMINGS_SAMPLE_RATE', '1');
    expect(header()).toBe('apiome-browser-timings;dur=1');
  });

  it('tells it nothing at 0, so the browser sends nothing', () => {
    vi.stubEnv('APIOME_BROWSER_TIMINGS_SAMPLE_RATE', '0');
    expect(header()).toBeNull();
  });
});

describe('POST /api/browser-timings', () => {
  it('passes the report on to REST as Browse’s, and nothing about the visitor', async () => {
    expect((await POST(request())).status).toBe(204);
    const [url, init] = rest.mock.calls[0];
    expect(url).toBe('http://rest:8000/v1/internal/browser-timings');
    expect(JSON.parse(init.body)).toEqual({ app: 'browse', ...report });
    expect(init.headers).toEqual({ 'Content-Type': 'application/json' });
    expect(JSON.stringify(init)).not.toContain('203.0.113');
  });

  it('refuses anything but a template and the two timings', async () => {
    for (const body of [
      { ...report, tenant: 'acme-corp' },
      { ...report, route: '/tenant/acme-corp' },
      { route: report.route },
    ]) {
      expect((await POST(request(body))).status).toBe(400);
    }
    expect(rest).not.toHaveBeenCalled();
  });

  it('refuses a request another site sent', async () => {
    expect((await POST(request(report, { 'Sec-Fetch-Site': 'cross-site' }))).status).toBe(403);
  });

  it('limits each address', async () => {
    for (let i = 0; i < REPORTS_PER_MINUTE; i += 1) expect((await POST(request())).status).toBe(204);
    const refused = await POST(request());
    expect(refused.status).toBe(429);
    expect(Number(refused.headers.get('retry-after'))).toBeGreaterThan(0);
    visitor += 1;
    expect((await POST(request())).status).toBe(204);
  });

  it('accepts nothing with the setting at 0', async () => {
    vi.stubEnv('APIOME_BROWSER_TIMINGS_SAMPLE_RATE', '0');
    expect((await POST(request())).status).toBe(404);
    expect(rest).not.toHaveBeenCalled();
  });
});
