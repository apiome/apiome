/**
 * @jest-environment node
 */
/**
 * The request metrics of the Next.js servers (OPS-1.3, #8174): `lib/metrics/http-metrics.ts`.
 */

import { EventEmitter } from 'node:events';
import { readFileSync } from 'node:fs';
import { createServer, request as httpRequest, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import path from 'node:path';

import {
  CLIENT_CLOSED_REQUEST,
  CONTENT_TYPE,
  HttpMetrics,
  LOOP_DELAY_BUCKETS,
  REQUEST_DURATION_BUCKETS,
  httpMetrics,
  methodLabel,
  metricsPort,
  routeLabeler,
  startMetricsServer,
  statusClass,
  trackRequest,
  watchEventLoop,
  watchRequests,
  type RequestStart,
} from '../lib/metrics/http-metrics';
import { UI_ROUTE_PREFIXES, uiRouteLabel } from '../lib/metrics/routes';

/** One sample's value in the text format, or undefined. */
function sample(text: string, name: string, labels: Record<string, string> = {}): number | undefined {
  const wanted = Object.entries(labels);
  for (const line of text.split('\n')) {
    if (line.startsWith('#') || !line) continue;
    const match = /^([a-zA-Z_:][\w:]*)(?:\{(.*)\})? (.+)$/.exec(line);
    if (!match || match[1] !== name) continue;
    const found = Object.fromEntries([...(match[2] ?? '').matchAll(/(\w+)="((?:[^"\\]|\\.)*)"/g)].map((m) => [m[1], m[2]]));
    if (Object.keys(found).length === wanted.length && wanted.every(([key, value]) => found[key] === value)) {
      return match[3] === '+Inf' ? Infinity : Number(match[3]);
    }
  }
  return undefined;
}

function listen(server: Server): Promise<number> {
  return new Promise((resolve) => server.listen(0, '127.0.0.1', () => resolve((server.address() as AddressInfo).port)));
}

function close(server: Server): Promise<void> {
  return new Promise((resolve) => server.close(() => resolve()));
}

function waitFor(check: () => boolean, ms = 2000): Promise<void> {
  const until = Date.now() + ms;
  return new Promise((resolve, reject) => {
    const tick = () => (check() ? resolve() : Date.now() > until ? reject(new Error('timed out')) : setTimeout(tick, 5));
    tick();
  });
}

describe('names, labels and buckets match REST', () => {
  it('uses the twelve buckets of apiome-rest/src/app/prometheus_metrics.py', () => {
    const source = readFileSync(path.resolve(__dirname, '../../apiome-rest/src/app/prometheus_metrics.py'), 'utf8');
    expect(source).toContain('tuple(round(0.005 * 2**i, 3) for i in range(12))');
    expect(REQUEST_DURATION_BUCKETS).toEqual(Array.from({ length: 12 }, (_, i) => Math.round(0.005 * 2 ** i * 1000) / 1000));
  });

  it('uses the event loop delay buckets of apiome-mcp/src/apiome_mcp/service_metrics.py', () => {
    const source = readFileSync(path.resolve(__dirname, '../../apiome-mcp/src/apiome_mcp/service_metrics.py'), 'utf8');
    expect(source).toContain('tuple(round(0.001 * 2**i, 3) for i in range(13))');
    expect(source).toContain('"apiome_event_loop_delay_seconds"');
    expect(LOOP_DELAY_BUCKETS).toEqual(Array.from({ length: 13 }, (_, i) => Math.round(0.001 * 2 ** i * 1000) / 1000));
  });

  it('renders the same metric and label names', () => {
    const metrics = new HttpMetrics();
    metrics.started();
    metrics.finished({ route: '/api', method: 'GET', statusCode: 503, seconds: 0.03 });
    const text = metrics.render();
    expect(text).toContain('# TYPE apiome_http_request_duration_seconds histogram');
    expect(text).toContain('# TYPE apiome_http_server_errors_total counter');
    expect(text).toContain('# TYPE apiome_http_requests_in_flight gauge');
    expect(sample(text, 'apiome_http_request_duration_seconds_count', { route: '/api', method: 'GET', status_class: '5xx' })).toBe(1);
    expect(sample(text, 'apiome_http_server_errors_total', { route: '/api', method: 'GET' })).toBe(1);
  });
});

describe('HttpMetrics', () => {
  it('keeps cumulative buckets, the count and the sum', () => {
    const metrics = new HttpMetrics();
    for (const seconds of [0.001, 0.03, 0.03, 20]) {
      metrics.started();
      metrics.finished({ route: 'page', method: 'get', statusCode: 200, seconds });
    }
    const text = metrics.render();
    const labels = { route: 'page', method: 'GET', status_class: '2xx' };
    expect(sample(text, 'apiome_http_request_duration_seconds_bucket', { ...labels, le: '0.005' })).toBe(1);
    expect(sample(text, 'apiome_http_request_duration_seconds_bucket', { ...labels, le: '0.04' })).toBe(3);
    expect(sample(text, 'apiome_http_request_duration_seconds_bucket', { ...labels, le: '10.24' })).toBe(3);
    expect(sample(text, 'apiome_http_request_duration_seconds_bucket', { ...labels, le: '+Inf' })).toBe(4);
    expect(sample(text, 'apiome_http_request_duration_seconds_count', labels)).toBe(4);
    expect(sample(text, 'apiome_http_request_duration_seconds_sum', labels)).toBeCloseTo(20.061);
    expect(sample(text, 'apiome_http_requests_in_flight')).toBe(0);
    expect(text).not.toContain('apiome_http_server_errors_total{');
  });

  it('folds unknown methods and statuses into other', () => {
    expect(methodLabel('BREW')).toBe('other');
    expect(methodLabel(undefined)).toBe('other');
    expect(methodLabel('patch')).toBe('PATCH');
    expect(statusClass(404)).toBe('4xx');
    expect(statusClass(CLIENT_CLOSED_REQUEST)).toBe('4xx');
    expect(statusClass(42)).toBe('other');
  });

  it('gives an added counter a series for every value from the start, and other for the rest', () => {
    const metrics = new HttpMetrics();
    const counter = metrics.counter('apiome_test_things', 'Things.', 'kind', ['a', 'b']);
    counter.inc('a');
    counter.inc('ada@example.com');
    expect(metrics.counter('apiome_test_things', 'Things.', 'kind', ['a', 'b'])).toBeDefined();
    const text = metrics.render();
    expect(sample(text, 'apiome_test_things_total', { kind: 'a' })).toBe(1);
    expect(sample(text, 'apiome_test_things_total', { kind: 'b' })).toBe(0);
    expect(sample(text, 'apiome_test_things_total', { kind: 'other' })).toBe(1);
    expect(text).not.toContain('ada@example.com');
  });

  it('is one per process, whichever bundle asks', () => {
    expect(httpMetrics()).toBe(httpMetrics());
  });
});

describe('the event loop delay', () => {
  it('keeps cumulative buckets without labels, from the start', () => {
    const metrics = new HttpMetrics();
    expect(sample(metrics.render(), 'apiome_event_loop_delay_seconds_count')).toBe(0);
    for (const seconds of [-0.001, 0.003, 0.05, 9]) metrics.observeLoopDelay(seconds);
    const text = metrics.render();
    expect(text).toContain('# TYPE apiome_event_loop_delay_seconds histogram');
    expect(sample(text, 'apiome_event_loop_delay_seconds_bucket', { le: '0.001' })).toBe(1);
    expect(sample(text, 'apiome_event_loop_delay_seconds_bucket', { le: '0.004' })).toBe(2);
    expect(sample(text, 'apiome_event_loop_delay_seconds_bucket', { le: '4.096' })).toBe(3);
    expect(sample(text, 'apiome_event_loop_delay_seconds_bucket', { le: '+Inf' })).toBe(4);
    expect(sample(text, 'apiome_event_loop_delay_seconds_sum')).toBeCloseTo(9.053);
  });

  it('sees a loop that was held', async () => {
    const metrics = new HttpMetrics();
    const stop = watchEventLoop(metrics, 10);
    try {
      const until = performance.now() + 200;
      while (performance.now() < until);
      await waitFor(() => (sample(metrics.render(), 'apiome_event_loop_delay_seconds_count') ?? 0) > 0);
    } finally {
      stop();
    }
    const text = metrics.render();
    const all = sample(text, 'apiome_event_loop_delay_seconds_bucket', { le: '+Inf' }) ?? 0;
    expect(all - (sample(text, 'apiome_event_loop_delay_seconds_bucket', { le: '0.128' }) ?? 0)).toBe(1);
  });
});

describe('route labels', () => {
  it('names a fixed route, never the path', () => {
    expect(UI_ROUTE_PREFIXES).toEqual(['/_next', '/api/auth', '/api']);
    expect(uiRouteLabel('/_next/static/chunks/app.js')).toBe('/_next');
    expect(uiRouteLabel('/api/auth/sign-in/email')).toBe('/api/auth');
    expect(uiRouteLabel('/api/projects/acme-corp?tenant=acme-corp')).toBe('/api');
    expect(uiRouteLabel('/api')).toBe('/api');
    expect(uiRouteLabel('/apiary')).toBe('page');
    expect(uiRouteLabel('/ade/acme-corp/orders-api')).toBe('page');
    expect(uiRouteLabel(undefined)).toBe('page');
  });

  it('removes the base path and knows exact paths', () => {
    const label = routeLabeler({ prefixes: ['/api'], exact: ['/livez'], basePath: '/browse/' });
    expect(label('/browse/livez')).toBe('/livez');
    expect(label('/browse/livez/')).toBe('/livez');
    expect(label('/browse/api/search?q=pets')).toBe('/api');
    expect(label('/browse')).toBe('page');
    expect(label('/browsers/api')).toBe('page');
  });
});

describe('trackRequest', () => {
  function fakeStart(method = 'GET', url = '/api/x'): RequestStart & { response: EventEmitter & { headersSent: boolean; statusCode: number } } {
    const response = Object.assign(new EventEmitter(), { headersSent: false, statusCode: 200 });
    return { request: { method, url } as never, response: response as never } as never;
  }

  it('counts a request in flight until its response closes, once', () => {
    const metrics = new HttpMetrics();
    let clock = 1000;
    const start = fakeStart();
    trackRequest(start, metrics, uiRouteLabel, () => clock);
    expect(metrics.inFlight).toBe(1);
    clock += 250;
    start.response.headersSent = true;
    start.response.statusCode = 201;
    start.response.emit('close');
    start.response.emit('close');
    expect(metrics.inFlight).toBe(0);
    const text = metrics.render();
    const labels = { route: '/api', method: 'GET', status_class: '2xx' };
    expect(sample(text, 'apiome_http_request_duration_seconds_count', labels)).toBe(1);
    expect(sample(text, 'apiome_http_request_duration_seconds_sum', labels)).toBeCloseTo(0.25);
  });

  it('records a caller who left before an answer as a 4xx, never a server error', () => {
    const metrics = new HttpMetrics();
    const start = fakeStart('POST', '/api/auth/sign-in/email');
    trackRequest(start, metrics, uiRouteLabel);
    start.response.emit('close');
    const text = metrics.render();
    expect(sample(text, 'apiome_http_request_duration_seconds_count', { route: '/api/auth', method: 'POST', status_class: '4xx' })).toBe(1);
    expect(text).not.toContain('apiome_http_server_errors_total{');
  });
});

describe('a real server', () => {
  it('is counted through the diagnostics channel, a closed stream included, and the metrics server is not', async () => {
    const metrics = new HttpMetrics();
    let metricsServer: Server | null = null;
    const stop = watchRequests({ route: uiRouteLabel, metrics, ignore: () => metricsServer });
    const app = createServer((req, res) => {
      if (req.url?.startsWith('/api/stream')) {
        res.writeHead(200, { 'Content-Type': 'text/event-stream' });
        res.write('data: 1\n\n');
        return; // never ends: the caller closes it
      }
      res.writeHead(req.url === '/api/boom' ? 500 : 200).end('ok');
    });
    try {
      const port = await listen(app);
      await fetch(`http://127.0.0.1:${port}/ade/acme-corp/orders-api`);
      await fetch(`http://127.0.0.1:${port}/api/boom`);

      const streamClosed = new Promise<void>((resolve) => {
        const req = httpRequest({ host: '127.0.0.1', port, path: '/api/stream/acme-corp' }, (res) => {
          res.once('data', () => {
            expect(metrics.inFlight).toBe(1);
            req.destroy();
            resolve();
          });
        });
        req.on('error', () => undefined);
        req.end();
      });
      await streamClosed;
      await waitFor(() => metrics.inFlight === 0);

      metricsServer = startMetricsServer(0, metrics, '127.0.0.1');
      await new Promise((resolve) => metricsServer?.once('listening', resolve));
      const metricsAt = (metricsServer?.address() as AddressInfo).port;
      const scraped = await fetch(`http://127.0.0.1:${metricsAt}/metrics`);
      expect(scraped.headers.get('content-type')).toBe(CONTENT_TYPE);
      const text = await scraped.text();
      expect(sample(text, 'apiome_http_request_duration_seconds_count', { route: 'page', method: 'GET', status_class: '2xx' })).toBe(1);
      expect(sample(text, 'apiome_http_server_errors_total', { route: '/api', method: 'GET' })).toBe(1);
      expect(sample(text, 'apiome_http_request_duration_seconds_count', { route: '/api', method: 'GET', status_class: '2xx' })).toBe(1);
      expect(sample(text, 'apiome_http_requests_in_flight')).toBe(0);
      expect(text).not.toContain('acme-corp');
      expect(text).not.toContain('/metrics');
    } finally {
      stop();
      await close(app);
      if (metricsServer) await close(metricsServer);
    }
  });
});

describe('the metrics server', () => {
  it('serves nothing without a port', () => {
    expect(startMetricsServer(null, new HttpMetrics())).toBeNull();
  });

  it('refuses anything but GET and HEAD', async () => {
    const server = startMetricsServer(0, new HttpMetrics(), '127.0.0.1') as Server;
    await new Promise((resolve) => server.once('listening', resolve));
    const port = (server.address() as AddressInfo).port;
    try {
      expect((await fetch(`http://127.0.0.1:${port}/metrics`, { method: 'POST' })).status).toBe(405);
      expect((await fetch(`http://127.0.0.1:${port}/metrics`, { method: 'HEAD' })).status).toBe(200);
    } finally {
      await close(server);
    }
  });

  it('logs a port it cannot open, and the app runs on', async () => {
    const taken = createServer();
    const port = await listen(taken);
    const warn = jest.spyOn(console, 'warn').mockImplementation(() => undefined);
    try {
      const server = startMetricsServer(port, new HttpMetrics(), '127.0.0.1') as Server;
      await waitFor(() => warn.mock.calls.length > 0);
      expect(String(warn.mock.calls[0][0])).toContain(`port ${port}`);
      expect(server.listening).toBe(false);
    } finally {
      warn.mockRestore();
      await close(taken);
    }
  });

  it('says which release the server runs, when it gives one', () => {
    const metrics = new HttpMetrics();
    expect(metrics.render()).not.toContain('apiome_build_info');
    metrics.version = '0.1.2';
    expect(metrics.render()).toContain('apiome_build_info{version="0.1.2"} 1.0\n');
  });

  it('reads APIOME_METRICS_PORT', () => {
    expect(metricsPort('9464')).toBe(9464);
    expect(metricsPort(' 9464 ')).toBe(9464);
    expect(metricsPort('')).toBeNull();
    expect(metricsPort(undefined)).toBeNull();
    expect(metricsPort('0')).toBeNull();
    expect(metricsPort('70000')).toBeNull();
    expect(metricsPort('94a')).toBeNull();
  });
});
