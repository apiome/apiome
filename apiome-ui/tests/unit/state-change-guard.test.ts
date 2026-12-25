/**
 * @jest-environment node
 */
/**
 * The state-changing request guard — RCU-23 (#7827).
 *
 * The session cookie is scoped to the parent domain, so a page on a sibling subdomain is same-site
 * and its POST carries the cookie. The middleware refuses every `/api/*` write that did not come
 * from the app's own origin, and every body that is not declared as JSON, before any route runs.
 */

import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';

import { NextRequest } from 'next/server';

import { APP_AUTH_ROUTES, refuseStateChange } from '@lib/auth/state-change-guard';
import { middleware } from '../../src/middleware';

const HOST = 'app.apiome.dev';
const OWN = `https://${HOST}`;
const SIBLING = 'https://docs.apiome.dev';
const JSON_TYPE = { 'content-type': 'application/json' };

/**
 * A request as the server sees it.
 *
 * @param method - The HTTP method.
 * @param path - The path, e.g. `/api/connectors`.
 * @param headers - Headers besides `Host`.
 * @returns The request.
 */
const request = (method: string, path: string, headers: Record<string, string> = {}) =>
  new NextRequest(`${OWN}${path}`, { method, headers: { host: HOST, ...headers } });

/** Did the middleware hand the request on to its route? */
const passed = (response: Response) => response.headers.get('x-middleware-next') === '1';

describe('middleware: where a write comes from', () => {
  it.each(['POST', 'PUT', 'PATCH', 'DELETE'])('refuses a %s from a sibling subdomain', async (method) => {
    const response = await middleware(request(method, '/api/two-factor-policy', { origin: SIBLING, ...JSON_TYPE }));
    expect(response.status).toBe(403);
    expect(await response.json()).toMatchObject({ success: false, error: 'Forbidden', code: 'cross-site-request' });
  });

  it.each([
    ['no Origin', {}],
    ['Origin: null', { origin: 'null' }],
    ['another site', { origin: 'https://evil.example' }],
    ['another port of the same host', { origin: `${OWN}:8443` }],
  ])('refuses a write with %s', async (_label, headers) => {
    const response = await middleware(request('POST', '/api/connectors', { ...headers, ...JSON_TYPE }));
    expect(response.status).toBe(403);
  });

  it('refuses the text/plain form post that could create an SSO provider', async () => {
    const response = await middleware(
      request('POST', '/api/workspace-sso', { origin: SIBLING, 'content-type': 'text/plain' }),
    );
    expect(response.status).toBe(403);
  });

  it.each(['POST', 'PUT', 'PATCH', 'DELETE'])('passes a %s from the app itself', async (method) => {
    expect(passed(await middleware(request(method, '/api/connectors', { origin: OWN, ...JSON_TYPE })))).toBe(true);
  });

  it.each(['GET', 'HEAD', 'OPTIONS'])('leaves %s alone, whatever its origin', async (method) => {
    expect(passed(await middleware(request(method, '/api/connectors', { origin: SIBLING })))).toBe(true);
    expect(passed(await middleware(request(method, '/api/connectors')))).toBe(true);
  });

  it('leaves pages alone (server actions carry their own origin check)', async () => {
    expect(passed(await middleware(request('POST', '/ade/dashboard', { origin: SIBLING })))).toBe(true);
  });
});

describe('middleware: Better Auth', () => {
  it('leaves its routes to its own check, so provider form posts still arrive', async () => {
    for (const path of ['/api/auth/callback/apple', '/api/auth/sso/saml2/callback/acme', '/api/auth/sign-in/email']) {
      const response = await middleware(
        request('POST', path, { origin: 'https://idp.example', 'content-type': 'application/x-www-form-urlencoded' }),
      );
      expect(passed(response)).toBe(true);
    }
  });

  it('checks the app’s own routes under /api/auth, and look-alike paths', async () => {
    for (const path of ['/api/auth/signup-intent', '/api/auth/link/github', '/api/authx', '/api/auth-events']) {
      const response = await middleware(request('POST', path, { origin: SIBLING, ...JSON_TYPE }));
      expect(response.status).toBe(403);
    }
  });

  it('lists every app route beside the Better Auth catch-all', () => {
    const dir = join(__dirname, '..', '..', 'src', 'app', 'api', 'auth');
    const own = readdirSync(dir)
      .filter((name) => name !== '[...all]' && statSync(join(dir, name)).isDirectory())
      .map((name) => `/api/auth/${name}`);
    expect([...APP_AUTH_ROUTES].sort()).toEqual(own.sort());
  });
});

describe('middleware: what a body is declared as', () => {
  it.each(['text/plain', 'text/plain;charset=UTF-8', 'application/x-www-form-urlencoded', 'multipart/form-data; boundary=x', 'application/jsonp'])(
    'refuses %s with 415, even from the app',
    async (type) => {
      const response = await middleware(request('POST', '/api/workspace-sso', { origin: OWN, 'content-type': type }));
      expect(response.status).toBe(415);
      expect(await response.json()).toMatchObject({ success: false, code: 'json-required' });
    },
  );

  it('refuses a body that declares no type', () => {
    for (const headers of [{ 'content-length': '12' }, { 'transfer-encoding': 'chunked' }]) {
      const refusal = refuseStateChange('POST', '/api/connectors', new Headers({ host: HOST, origin: OWN, ...headers }));
      expect(refusal?.status).toBe(415);
    }
  });

  it('passes JSON with a charset, and a write without a body', () => {
    for (const headers of [{ 'content-type': 'Application/JSON; charset=utf-8' }, { 'content-length': '0' }, {}]) {
      expect(refuseStateChange('POST', '/api/connectors', new Headers({ host: HOST, origin: OWN, ...headers }))).toBeNull();
    }
  });

  it('passes the two uploads that are not JSON, but only from the app', () => {
    for (const [method, path, type] of [
      ['POST', '/api/access/members/import', 'multipart/form-data; boundary=x'],
      ['PUT', '/api/contracts/orders/file', 'application/yaml'],
    ]) {
      const from = (origin: string) => new Headers({ host: HOST, origin, 'content-type': type });
      expect(refuseStateChange(method, path, from(OWN))).toBeNull();
      expect(refuseStateChange(method, path, from(SIBLING))?.status).toBe(403);
    }
    const yaml = new Headers({ host: HOST, origin: OWN, 'content-type': 'application/yaml' });
    expect(refuseStateChange('POST', '/api/contracts/orders/file', yaml)?.status).toBe(415);
    expect(refuseStateChange('PUT', '/api/contracts/orders/cases/file', yaml)?.status).toBe(415);
  });
});

describe('proxies', () => {
  /**
   * Every TypeScript file under a directory.
   *
   * @param dir - The directory.
   * @returns The file paths.
   */
  function sources(dir: string): string[] {
    return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
      const full = join(dir, entry.name);
      if (entry.isDirectory()) return sources(full);
      return /\.tsx?$/.test(entry.name) ? [full] : [];
    });
  }

  it('never turn a malformed request body into an empty one', () => {
    const root = join(__dirname, '..', '..');
    const dirs = [join(root, 'src', 'app', 'api'), join(root, 'lib')];
    for (const dir of dirs) expect(existsSync(dir)).toBe(true);
    const swallowing = dirs
      .flatMap(sources)
      .filter((file) => /request\.json\(\)\.catch\(\(\) => (\(\{\}\)|null\)\) \?\? \{\})/.test(readFileSync(file, 'utf8')));
    expect(swallowing).toEqual([]);
  });
});
