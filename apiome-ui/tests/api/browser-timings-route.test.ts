/**
 * @jest-environment node
 */
/**
 * `POST /api/browser-timings` of the web app (OPS-1.15, #8188): what it accepts, its limit, and what it passes on
 * to REST.
 */

import { NextRequest } from 'next/server';

import { _resetLoginRateLimit } from '../../lib/auth/login-rate-limit';
import { MAX_REPORT_BYTES, REPORTS_PER_MINUTE } from '../../lib/browser-timings/endpoint';
import { POST } from '../../src/app/api/browser-timings/route';
import { middleware } from '../../src/middleware';

const report = { route: '/ade/dashboard/projects', page_load_ms: 1450, click_delay_ms: 112 };
const rest = jest.fn();
const environment = { ...process.env };

/** A browser's request, with what a real one has beside the report. */
function request(body: unknown = report, headers: Record<string, string> = {}): NextRequest {
  const text = typeof body === 'string' ? body : JSON.stringify(body);
  return new NextRequest('http://localhost:3000/api/browser-timings', {
    method: 'POST',
    body: text,
    headers: {
      'Content-Type': 'application/json',
      'Content-Length': String(text.length),
      'X-Forwarded-For': '203.0.113.7',
      'User-Agent': 'Firefox of Ada',
      Origin: 'http://localhost:3000',
      Host: 'localhost:3000',
      ...headers,
    },
  });
}

beforeEach(() => {
  _resetLoginRateLimit();
  process.env = { ...environment, REST_API_BASE_URL: 'http://rest:8000/v1/' };
  delete process.env.APIOME_BROWSER_TIMINGS_SAMPLE_RATE;
  rest.mockReset().mockImplementation(async () => new Response(null, { status: 204 }));
  globalThis.fetch = rest;
});
afterAll(() => {
  process.env = environment;
});

it('passes the report on to REST, and nothing about the visitor', async () => {
  expect((await POST(request())).status).toBe(204);
  expect(rest).toHaveBeenCalledTimes(1);
  const [url, init] = rest.mock.calls[0];
  expect(url).toBe('http://rest:8000/v1/internal/browser-timings');
  expect(JSON.parse(init.body)).toEqual({ app: 'ui', ...report });
  expect(init.headers).toEqual({ 'Content-Type': 'application/json' });
  expect(JSON.stringify(init)).not.toMatch(/203\.0\.113\.7|Ada/);
});

it.each([
  ['a field that names a person', { ...report, user: 'ada@example.com' }, 400],
  ['a path in place of a template', { ...report, route: '/ade/dashboard/projects/acme-corp' }, 400],
  ['what is not JSON', '{', 400],
  ['a long body', { ...report, route: 'a'.repeat(MAX_REPORT_BYTES) }, 413],
])('refuses %s', async (_, body, status) => {
  expect((await POST(request(body))).status).toBe(status);
  expect(rest).not.toHaveBeenCalled();
});

it('refuses a body of unknown length', async () => {
  const unknown = request();
  unknown.headers.delete('content-length');
  expect((await POST(unknown)).status).toBe(411);
});

it('limits each address, and no other', async () => {
  for (let i = 0; i < REPORTS_PER_MINUTE; i += 1) expect((await POST(request())).status).toBe(204);
  const refused = await POST(request());
  expect(refused.status).toBe(429);
  expect(Number(refused.headers.get('retry-after'))).toBeGreaterThan(0);
  expect(rest).toHaveBeenCalledTimes(REPORTS_PER_MINUTE);
  expect((await POST(request(report, { 'X-Forwarded-For': '203.0.113.8' }))).status).toBe(204);
});

it('accepts nothing with the setting at 0', async () => {
  process.env.APIOME_BROWSER_TIMINGS_SAMPLE_RATE = '0';
  expect((await POST(request())).status).toBe(404);
  expect(rest).not.toHaveBeenCalled();
});

it('says when REST did not count it', async () => {
  rest.mockResolvedValueOnce(new Response(null, { status: 429, headers: { 'Retry-After': '12' } }));
  const limited = await POST(request());
  expect([limited.status, limited.headers.get('retry-after')]).toEqual([429, '12']);
  rest.mockResolvedValueOnce(new Response(null, { status: 404 }));
  expect((await POST(request())).status).toBe(503);
  rest.mockRejectedValueOnce(new TypeError('fetch failed'));
  expect((await POST(request())).status).toBe(503);
});

it('is reached by the app’s own pages only', async () => {
  expect((await middleware(request())).status).toBe(200);
  expect((await middleware(request(report, { Origin: 'https://elsewhere.example' }))).status).toBe(403);
});
