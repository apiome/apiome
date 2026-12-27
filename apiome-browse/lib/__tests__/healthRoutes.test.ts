/**
 * The probe routes `/livez` and `/readyz` (RCB-44, #7623).
 *
 * A liveness probe on a page got the load shedder's `503` during a database blip, so a healthy
 * container could be restarted. These routes are outside `src/proxy.ts`, and never run a statement.
 */

import { unstable_doesMiddlewareMatch as proxyMatches } from 'next/experimental/testing/server';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { query } = vi.hoisted(() => ({ query: vi.fn() }));
vi.mock('../db/db', () => ({ default: { query } }));

import { GET as livez } from '../../src/app/livez/route';
import { GET as readyz } from '../../src/app/readyz/route';
import { config } from '../../src/proxy';
import { BREAKER_MS, noteConnectionFailure, registerPool, resetAvailability } from '../db/availability';
import { RETRY_AFTER_SECONDS } from '../db/errors';

beforeEach(() => {
  resetAvailability();
  query.mockReset();
});

/** Fill the pool and its queue, so that the proxy refuses pages. */
function saturate(): void {
  registerPool({ totalCount: 10, idleCount: 0, waitingCount: 10, options: { max: 10 } });
}

describe('the load shedder', () => {
  it.each(['/livez', '/readyz'])('does not run before %s', (url) => {
    expect(proxyMatches({ config, url })).toBe(false);
    expect(proxyMatches({ config, url: `/browse${url}`, nextConfig: { basePath: '/browse' } })).toBe(false);
  });

  it.each(['/', '/search', '/tenant/acme', '/tenant/livez', '/livez/other', '/livezilla', '/readyz-notes', '/api/try-it'])(
    'still runs before %s',
    (url) => {
      expect(proxyMatches({ config, url })).toBe(true);
    }
  );
});

describe('GET /livez', () => {
  it('answers 200 while the database is unreachable and the pool is full', async () => {
    saturate();
    noteConnectionFailure();
    const response = livez();
    expect(response.status).toBe(200);
    expect(response.headers.get('cache-control')).toBe('no-store');
    expect(await response.json()).toEqual({ status: 'alive' });
    expect(query).not.toHaveBeenCalled();
  });
});

describe('GET /readyz', () => {
  it('answers 200 when pages would be rendered', async () => {
    const response = readyz();
    expect(response.status).toBe(200);
    expect(response.headers.get('cache-control')).toBe('no-store');
    expect(await response.json()).toEqual({ status: 'ready' });
    expect(query).not.toHaveBeenCalled();
  });

  it.each([
    ['saturated', saturate],
    ['unavailable', () => noteConnectionFailure()],
  ])('answers 503 and says why when pages are refused: %s', async (reason, refuse) => {
    refuse();
    const response = readyz();
    expect(response.status).toBe(503);
    expect(response.headers.get('retry-after')).toBe(String(RETRY_AFTER_SECONDS));
    expect(response.headers.get('cache-control')).toBe('no-store');
    expect(await response.json()).toEqual({ status: 'not_ready', reason });
    expect(query).not.toHaveBeenCalled();
  });

  it('recovers by itself after a connection failure', () => {
    noteConnectionFailure(Date.now() - BREAKER_MS);
    expect(readyz().status).toBe(200);
  });
});
