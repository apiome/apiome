/**
 * Browse publishes its request metrics (OPS-1.3, #8174): its route labels, and the shared module it re-exports.
 */

import { createServer, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import { afterEach, describe, expect, it } from 'vitest';

import { HttpMetrics, REQUEST_DURATION_BUCKETS, httpMetrics, watchRequests } from '../httpMetrics';
import { BROWSE_ROUTE_PATHS, BROWSE_ROUTE_PREFIXES, browseRouteLabeler } from '../routes';

describe('Browse route labels', () => {
  it('names a fixed route, never the path', () => {
    const label = browseRouteLabeler('');
    expect(BROWSE_ROUTE_PREFIXES).toEqual(['/_next', '/api/try-it', '/api', '/monaco-editor']);
    expect(BROWSE_ROUTE_PATHS).toEqual(['/livez', '/readyz']);
    expect(label('/_next/static/chunks/main.js')).toBe('/_next');
    expect(label('/api/try-it?target=https://example.com')).toBe('/api/try-it');
    expect(label('/api/search?q=acme-corp')).toBe('/api');
    expect(label('/monaco-editor/min/vs/loader.js')).toBe('/monaco-editor');
    expect(label('/livez')).toBe('/livez');
    expect(label('/readyz')).toBe('/readyz');
    expect(label('/acme-corp/orders-api/1.1.0')).toBe('page');
    expect(label('/')).toBe('page');
  });

  it('removes the base path the site is built with', () => {
    const label = browseRouteLabeler('/browse');
    expect(label('/browse/livez')).toBe('/livez');
    expect(label('/browse/api/search')).toBe('/api');
    expect(label('/browse/acme-corp')).toBe('page');
  });
});

describe('the shared module', () => {
  let server: Server | null = null;
  let stop: (() => void) | null = null;

  afterEach(async () => {
    stop?.();
    if (server) await new Promise<void>((resolve) => server?.close(() => resolve()));
    server = null;
  });

  it('is apiome-ui’s: the same buckets as REST and one registry per process', () => {
    expect(REQUEST_DURATION_BUCKETS).toHaveLength(12);
    expect(REQUEST_DURATION_BUCKETS[0]).toBe(0.005);
    expect(REQUEST_DURATION_BUCKETS[11]).toBe(10.24);
    expect(httpMetrics()).toBe(httpMetrics());
  });

  it('counts a request by Browse route', async () => {
    const metrics = new HttpMetrics();
    stop = watchRequests({ route: browseRouteLabeler(''), metrics });
    server = createServer((_req, res) => res.end('ok'));
    await new Promise<void>((resolve) => server?.listen(0, '127.0.0.1', () => resolve()));
    const { port } = server.address() as AddressInfo;
    await (await fetch(`http://127.0.0.1:${port}/acme-corp/orders-api/1.1.0`)).text();
    await new Promise((resolve) => setTimeout(resolve, 20));
    const text = metrics.render();
    expect(text).toContain('apiome_event_loop_delay_seconds_count 0');
    expect(text).toMatch(/^apiome_http_request_duration_seconds_count\{route="page",method="GET",status_class="2xx"\} 1/m);
    expect(text).not.toContain('acme-corp');
  });
});
