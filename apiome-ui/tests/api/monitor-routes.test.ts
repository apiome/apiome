/**
 * @jest-environment node
 *
 * The monitor site is read-only (OPS-1.26, #8383; owner, 2026-12-30).
 *
 * 1. Every route file under `src/app/api/monitor` is listed, with the HTTP methods it exports. The
 *    test fails when one accepts a write other than signing in or out (`MONITOR_WRITE_ROUTES`).
 * 2. The middleware's guard (`lib/auth/monitor-read-only.ts`) refuses a write under `/api/monitor`,
 *    and any write, anywhere in the app, that carries a `monitor_session` cookie.
 * 3. The server refuses to start with one password for both sites (`src/instrumentation.ts`).
 */
import fs from 'node:fs';
import path from 'node:path';
import { MONITOR_WRITE_ROUTES, refuseMonitorWrite } from '@lib/auth/monitor-read-only';

const API_ROOT = path.join(__dirname, '..', '..', 'src', 'app', 'api', 'monitor');
const HTTP_METHODS = ['GET', 'HEAD', 'OPTIONS', 'POST', 'PUT', 'PATCH', 'DELETE'];
const SAFE = new Set(['GET', 'HEAD', 'OPTIONS']);

/** Every `route.ts` under `dir`, recursively. */
function routeFiles(dir: string): string[] {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) return routeFiles(full);
    return /^route\.(ts|tsx|js)$/.test(entry.name) ? [full] : [];
  });
}

/** The URL path of a route file, e.g. `/api/monitor/auth`. */
function urlPathOf(file: string): string {
  const relative = path.relative(API_ROOT, path.dirname(file)).split(path.sep).join('/');
  return relative ? `/api/monitor/${relative}` : '/api/monitor';
}

/** The HTTP methods a route file exports. */
function exportedMethods(file: string): string[] {
  const source = fs.readFileSync(file, 'utf8');
  return HTTP_METHODS.filter((method) =>
    new RegExp(`export\\s+(async\\s+)?(function|const|let)\\s+${method}\\b`).test(source)
  );
}

describe('the monitor routes accept no write but signing in and out', () => {
  const files = routeFiles(API_ROOT);

  test('the sign-in route is listed', () => {
    expect(files.map(urlPathOf)).toContain('/api/monitor/auth');
  });

  test.each(files.map((file) => [urlPathOf(file), file]))('%s', (urlPath, file) => {
    const writes = exportedMethods(file).filter((method) => !SAFE.has(method));
    const allowed = MONITOR_WRITE_ROUTES.filter((route) => route.path === urlPath).map(
      (route) => route.method
    );
    expect(writes.filter((method) => !allowed.includes(method))).toEqual([]);
  });
});

describe('refuseMonitorWrite', () => {
  test('signing in and out pass', () => {
    expect(refuseMonitorWrite('POST', '/api/monitor/auth')).toBeNull();
    expect(refuseMonitorWrite('DELETE', '/api/monitor/auth')).toBeNull();
  });

  test('reads pass', () => {
    expect(refuseMonitorWrite('GET', '/api/monitor/panels')).toBeNull();
    expect(refuseMonitorWrite('HEAD', '/api/monitor')).toBeNull();
  });

  test.each(['POST', 'PUT', 'PATCH', 'DELETE'])('%s elsewhere under /api/monitor is a 405', (method) => {
    expect(refuseMonitorWrite(method, '/api/monitor/notes')?.status).toBe(405);
    expect(refuseMonitorWrite(method, '/api/monitor')?.status).toBe(405);
  });

  test('PUT to the sign-in route is a 405', () => {
    expect(refuseMonitorWrite('PUT', '/api/monitor/auth/')?.status).toBe(405);
  });

  test('without a monitor session, other paths are not its business', () => {
    expect(refuseMonitorWrite('POST', '/api/admin/auth')).toBeNull();
    expect(refuseMonitorWrite('POST', '/api/monitoring')).toBeNull();
    expect(refuseMonitorWrite('POST', '/api/projects', false)).toBeNull();
  });

  test.each(['POST', 'PUT', 'PATCH', 'DELETE'])(
    '%s with a monitor session is a 405 anywhere',
    (method) => {
      for (const path of ['/api/projects', '/api/admin/auth', '/api/admin/users/1', '/projects/1']) {
        const refusal = refuseMonitorWrite(method, path, true);
        expect(refusal?.status).toBe(405);
        expect(refusal?.body.error).toMatch(/Sign out of the monitor site/);
      }
    }
  );

  test('with a monitor session, reads and signing in and out pass', () => {
    expect(refuseMonitorWrite('GET', '/api/projects', true)).toBeNull();
    expect(refuseMonitorWrite('HEAD', '/admin', true)).toBeNull();
    expect(refuseMonitorWrite('OPTIONS', '/api/projects', true)).toBeNull();
    expect(refuseMonitorWrite('POST', '/api/monitor/auth', true)).toBeNull();
    expect(refuseMonitorWrite('DELETE', '/api/monitor/auth/', true)).toBeNull();
  });
});

describe('the middleware keeps a monitor session read-only', () => {
  /** A request to the middleware, with the app's own origin so the state-change guard passes. */
  function request(method: string, path: string, cookie?: string) {
    const { NextRequest } = jest.requireActual('next/server');
    const headers: Record<string, string> = {
      origin: 'http://localhost',
      'sec-fetch-site': 'same-origin',
      'content-type': 'application/json',
    };
    if (cookie) headers.cookie = cookie;
    return new NextRequest(`http://localhost${path}`, { method, headers });
  }

  test('a write carrying the monitor_session cookie is a 405, on an API route and a page', async () => {
    const { middleware } = await import('../../src/middleware');
    for (const path of ['/api/projects', '/admin']) {
      const response = await middleware(request('POST', path, 'monitor_session=anything'));
      expect(response.status).toBe(405);
      expect(response.headers.get('Allow')).toBe('GET, HEAD, OPTIONS');
    }
  });

  test('a read carrying the cookie, and a write without it, are not refused for the monitor', async () => {
    const { middleware } = await import('../../src/middleware');
    expect((await middleware(request('GET', '/api/projects', 'monitor_session=anything'))).status).not.toBe(405);
    expect((await middleware(request('POST', '/admin'))).status).not.toBe(405);
  });
});

describe('start-up', () => {
  const saved = { ...process.env };
  afterEach(() => {
    process.env = { ...saved };
    jest.resetModules();
  });

  test('the same password for both sites stops the server', async () => {
    process.env.NEXT_RUNTIME = 'nodejs';
    process.env.ADMIN_PASSWORD = 'route-test-shared-value';
    process.env.MONITOR_PASSWORD = 'route-test-shared-value';
    const { register } = await import('../../src/instrumentation');
    await expect(register()).rejects.toThrow(/MONITOR_PASSWORD is the same as ADMIN_PASSWORD/);
  });
});
