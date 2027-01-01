/**
 * The monitor site's way to the monitor API (OPS-1.8, #8179): `lib/monitor/monitor-api-proxy.ts`
 * and `GET /api/monitor/batch`.
 *
 * The route is a read for the monitor session only, and passes on nothing but panel names, a time
 * range and whether to compare.
 *
 * @jest-environment node
 */
import { jest } from '@jest/globals';

const mockCookie = { value: undefined as string | undefined };
jest.mock('next/headers', () => ({
  cookies: jest.fn(async () => ({
    get: (name: string) => (name === 'monitor_session' && mockCookie.value ? { name, value: mockCookie.value } : undefined),
  })),
}));
jest.mock('../lib/auth/monitor-session-revocations', () => ({
  isMonitorSessionRevoked: jest.fn(async () => false),
  revokeMonitorSession: jest.fn(async () => ({ database: true })),
}));

import { NextRequest } from 'next/server';
import { GET } from '../src/app/api/monitor/batch/route';
import { createMonitorSessionToken } from '../lib/auth/monitor-session';
import { createAdminSessionToken } from '../lib/auth/admin-session';
import { MAX_BATCH_PANELS, forwardMonitorBatch, monitorBatchQuery } from '../lib/monitor/monitor-api-proxy';
import { REST_API_BASE_URL } from '../lib/rest-auth';

const ORIGINAL_ENV = { ...process.env };
const originalFetch = global.fetch;
let mockFetch: jest.Mock<typeof fetch>;

/** A fetch answer with `status` and a JSON `body`. */
function answer(status: number, body: unknown): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response;
}

const ask = (search: string) => GET(new NextRequest(`http://localhost:3000/api/monitor/batch${search}`));

beforeEach(() => {
  process.env = {
    ...ORIGINAL_ENV,
    MONITOR_PASSWORD: 'route-test-monitor-value',
    ADMIN_PASSWORD: 'route-test-admin-value',
  };
  mockCookie.value = undefined;
  mockFetch = jest.fn<typeof fetch>(async () => answer(200, { panels: [{ panel: 'error_rate', status: 'ok' }] }));
  global.fetch = mockFetch as unknown as typeof fetch;
});

afterEach(() => {
  process.env = { ...ORIGINAL_ENV };
  global.fetch = originalFetch;
});

describe('what is passed on', () => {
  const query = (search: string) => monitorBatchQuery(new URLSearchParams(search))?.toString() ?? null;

  it('is panel names, a range or a start and an end, and compare', () => {
    expect(query('panel=error_rate&panel=key_figures&range=24h&compare=true')).toBe(
      'panel=error_rate&panel=key_figures&range=24h&compare=true',
    );
    expect(query('panel=error_rate&start=2026-12-24T11:00:00.000Z&end=2026-12-24T12:00:00Z')).toBe(
      'panel=error_rate&start=2026-12-24T11%3A00%3A00.000Z&end=2026-12-24T12%3A00%3A00Z',
    );
    // No range: the monitor API's own default. A repeated name is asked for once.
    expect(query('panel=error_rate&panel=error_rate')).toBe('panel=error_rate');
    expect(query('panel=error_rate&compare=1&query=up&expr=up')).toBe('panel=error_rate');
  });

  it('is nothing at all for a request that names no panel, a query, or a time that is not one', () => {
    expect(query('range=6h')).toBeNull();
    expect(query('panel=sum(up)')).toBeNull();
    expect(query('panel=error_rate&panel=up%7Bjob%3D%22rest%22%7D')).toBeNull();
    expect(query('panel=error_rate&range=6h;drop')).toBeNull();
    expect(query('panel=error_rate&range=6h&start=2026-12-24T11:00:00Z&end=2026-12-24T12:00:00Z')).toBeNull();
    expect(query('panel=error_rate&start=2026-12-24T11:00:00Z')).toBeNull();
    expect(query('panel=error_rate&start=yesterday&end=now')).toBeNull();
    const many = Array.from({ length: MAX_BATCH_PANELS + 1 }, (_, i) => `panel=p${i}`).join('&');
    expect(query(many)).toBeNull();
  });
});

describe('the forwarder', () => {
  it('asks apiome-rest with the session in the header, and answers with its status and body', async () => {
    const result = await forwardMonitorBatch(new URLSearchParams('panel=error_rate&range=1h'), 'token-1', mockFetch);
    expect(result).toEqual({ status: 200, body: { panels: [{ panel: 'error_rate', status: 'ok' }] } });
    const [url, init] = mockFetch.mock.calls[0];
    expect(url).toBe(`${REST_API_BASE_URL}/monitor/batch?panel=error_rate&range=1h`);
    expect(init).toMatchObject({ method: 'GET', cache: 'no-store', headers: { 'X-Monitor-Session': 'token-1' } });
  });

  it('passes a refusal on as it is', async () => {
    mockFetch.mockResolvedValue(answer(422, { detail: 'The range must be 30 days at most.' }));
    const result = await forwardMonitorBatch(new URLSearchParams('panel=error_rate&range=1h'), 't', mockFetch);
    expect(result).toEqual({ status: 422, body: { detail: 'The range must be 30 days at most.' } });
  });

  it('is a 400 that asks nothing for a request not worth sending', async () => {
    const result = await forwardMonitorBatch(new URLSearchParams('panel=sum(up)'), 't', mockFetch);
    expect(result.status).toBe(400);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('is a 502 when apiome-rest cannot be reached, or answers something that is not JSON', async () => {
    mockFetch.mockRejectedValue(new TypeError('fetch failed'));
    expect(await forwardMonitorBatch(new URLSearchParams('panel=error_rate'), 't', mockFetch)).toEqual({
      status: 502,
      body: { error: 'rest_unreachable', message: 'apiome-rest did not answer.' },
    });
    mockFetch.mockResolvedValue({
      ok: false,
      status: 504,
      json: async () => {
        throw new SyntaxError('Unexpected token <');
      },
    } as unknown as Response);
    expect((await forwardMonitorBatch(new URLSearchParams('panel=error_rate'), 't', mockFetch)).status).toBe(502);
  });
});

describe('GET /api/monitor/batch', () => {
  it('is a 404 with MONITOR_PASSWORD unset', async () => {
    delete process.env.MONITOR_PASSWORD;
    expect((await ask('?panel=error_rate')).status).toBe(404);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('is a 401 without a monitor session, and with a forged one', async () => {
    expect((await ask('?panel=error_rate')).status).toBe(401);
    mockCookie.value = 'not.a-session';
    expect((await ask('?panel=error_rate')).status).toBe(401);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('is not opened by an admin session', async () => {
    mockCookie.value = createAdminSessionToken();
    expect((await ask('?panel=error_rate')).status).toBe(401);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('answers the panels for a monitor session, and is never cached', async () => {
    mockCookie.value = createMonitorSessionToken();
    const response = await ask('?panel=error_rate&range=6h');
    expect(response.status).toBe(200);
    expect(response.headers.get('Cache-Control')).toBe('no-store');
    expect(await response.json()).toEqual({ panels: [{ panel: 'error_rate', status: 'ok' }] });
    expect(mockFetch.mock.calls[0][1]).toMatchObject({ headers: { 'X-Monitor-Session': mockCookie.value } });
  });
});
