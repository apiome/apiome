/**
 * @jest-environment node
 *
 * The shared REST call helper and the catch-all allowlist (RCU-37, #7841).
 *
 * A proxy route used to write request values straight into a REST URL, so a value such as
 * `x/../../tenants/acme/repositories` chose the REST path. These pin what the helper refuses and
 * what it sends, without a route around it.
 */

import { afterEach, beforeEach, describe, expect, jest, test } from '@jest/globals';

jest.mock('@lib/rest-auth', () => ({
  getRestApiBaseUrl: () => 'http://rest.test/v1',
}));

import {
  encodeRestSegment,
  hasDotSegment,
  isSafeRestSegment,
  isUuid,
  restCall,
  restPath,
  restQueryString,
  restUrl,
  safeRestUrl,
  UnsafeRestPathError,
  uuid,
} from '@lib/rest-call';
import { matchRestRoute, type RestRouteRule } from '@lib/rest-allowlist';

const ID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';

let fetchMock: jest.Mock;

beforeEach(() => {
  fetchMock = jest.fn(async () => new Response('{}', { status: 200 })) as unknown as jest.Mock;
  global.fetch = fetchMock as unknown as typeof fetch;
});

afterEach(() => {
  jest.restoreAllMocks();
});

describe('one path segment', () => {
  test.each(['.', '..', '', 'a/b', 'a\\b', 'x/../../tenants/acme/repositories', 'a\nb', 'a\u0000b'])(
    'refuses %p',
    (value) => {
      expect(isSafeRestSegment(value)).toBe(false);
      expect(() => encodeRestSegment(value)).toThrow(UnsafeRestPathError);
    }
  );

  test.each([undefined, null, 7, ['a']])('refuses a value that is not a string: %p', (value) => {
    expect(isSafeRestSegment(value)).toBe(false);
  });

  test('encodes what would start a query or a fragment', () => {
    expect(encodeRestSegment('a?b=c#d')).toBe('a%3Fb%3Dc%23d');
  });

  test('encodes an already encoded dot segment again, so it stays a name', () => {
    expect(encodeRestSegment('%2e%2e')).toBe('%252e%252e');
  });

  test('keeps a name with dots that is not a dot segment', () => {
    expect(encodeRestSegment('1.0.0')).toBe('1.0.0');
    expect(encodeRestSegment('...')).toBe('...');
  });
});

describe('an id that must be a UUID', () => {
  test('accepts a UUID in either case', () => {
    expect(isUuid(ID)).toBe(true);
    expect(encodeRestSegment(uuid(ID.toUpperCase()))).toBe(ID);
  });

  test.each(['..', 'orders-api', `${ID}/source`, `${ID}?x=1`, '', undefined, 12])(
    'refuses %p',
    (value) => {
      expect(isUuid(value)).toBe(false);
      expect(() => encodeRestSegment(uuid(value))).toThrow(UnsafeRestPathError);
    }
  );
});

describe('restUrl', () => {
  test('joins encoded segments below the base URL', () => {
    expect(restUrl(['catalog', 'acme corp', uuid(ID)])).toBe(
      `http://rest.test/v1/catalog/acme%20corp/${ID}`
    );
  });

  test('takes another base URL, without its trailing slash', () => {
    expect(restUrl(['projects', 'acme'], null, 'http://other.test/v1/')).toBe(
      'http://other.test/v1/projects/acme'
    );
  });

  test('adds a query, leaving out the entries with no value', () => {
    expect(restUrl(['versions', 'acme'], { limit: 5, q: undefined, team: null, on: true })).toBe(
      'http://rest.test/v1/versions/acme?limit=5&on=true'
    );
    expect(restQueryString(new URLSearchParams({ a: 'b c' }))).toBe('?a=b+c');
    expect(restQueryString(new URLSearchParams())).toBe('');
  });

  test('throws for a dot segment, and for no path at all', () => {
    expect(() => restUrl(['catalog', 'acme', '..'])).toThrow(UnsafeRestPathError);
    expect(() => restUrl([])).toThrow(UnsafeRestPathError);
    expect(safeRestUrl(['catalog', 'acme', '..'])).toBeNull();
    expect(safeRestUrl(['catalog', 'acme'])).toBe('http://rest.test/v1/catalog/acme');
  });

  test('the URL it builds never leaves the path it was given', () => {
    const url = new URL(restUrl(['catalog', 'acme', 'x%2F..%2F..%2Ftenants']));
    expect(url.pathname).toBe('/v1/catalog/acme/x%252F..%252F..%252Ftenants');
  });

  test('restPath gives the same path without the base', () => {
    expect(restPath(['slate', 'sites', 's1', 'releases'], { limit: 5 })).toBe(
      '/slate/sites/s1/releases?limit=5'
    );
  });
});

describe('hasDotSegment', () => {
  test.each(['/slate/../tenants/acme', '/slate/./x', '/a/%2e%2e/b', '/a/%2E./b', '/a/..', '/a\\..\\b'])(
    'finds one in %p',
    (path) => {
      expect(hasDotSegment(path)).toBe(true);
    }
  );

  test.each(['/slate/sites/s1/releases', '/versions/acme/1.0.0', '/a/b?next=../c', '/a/...'])(
    'finds none in %p',
    (path) => {
      expect(hasDotSegment(path)).toBe(false);
    }
  );
});

describe('restCall', () => {
  test('refuses a path that must not be sent with a 400, without calling apiome-rest', async () => {
    const response = await restCall({ path: ['catalog', 'acme', 'x/../../tenants/acme/repositories'] });
    expect(response.status).toBe(400);
    await expect(response.json()).resolves.toEqual({ detail: 'Invalid request path' });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  test('refuses an id that is not a UUID the same way', async () => {
    const response = await restCall({ path: ['projects', 'acme', uuid('..')], method: 'DELETE' });
    expect(response.status).toBe(400);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  test('sends the method, headers, query and signal', async () => {
    const controller = new AbortController();
    await restCall({
      method: 'PUT',
      path: ['projects', 'acme', uuid(ID)],
      query: { dryRun: 'true' },
      headers: { Authorization: 'Bearer t' },
      signal: controller.signal,
      cache: 'no-store',
      body: '{"name":"x"}',
    });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe(`http://rest.test/v1/projects/acme/${ID}?dryRun=true`);
    expect(init).toEqual({
      method: 'PUT',
      headers: { Authorization: 'Bearer t' },
      signal: controller.signal,
      cache: 'no-store',
      body: '{"name":"x"}',
    });
  });

  test('is a GET with no body by default', async () => {
    await restCall({ path: ['projects', 'acme'] });
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(init).toEqual({ method: 'GET' });
  });

  test('sends a plain object or an array as JSON, and a string as it is', async () => {
    await restCall({ method: 'POST', path: ['a'], body: { b: 1 } });
    await restCall({ method: 'POST', path: ['a'], body: [1, 2] });
    await restCall({ method: 'POST', path: ['a'], body: 'raw' });
    const bodies = fetchMock.mock.calls.map((call) => ((call as unknown[])[1] as RequestInit).body);
    expect(bodies).toEqual(['{"b":1}', '[1,2]', 'raw']);
  });
});

describe('matchRestRoute', () => {
  const RULES: readonly RestRouteRule[] = [
    { method: 'GET', path: '', query: ['limit', 'cursor'] },
    { method: 'POST', path: '' },
    { method: 'GET', path: 'audit', to: 'things-audit', query: ['limit'] },
    { method: 'PUT', path: '{thing}/default' },
    { method: 'GET', path: '{thing}/parts/{part:uuid}', to: 'things/{thing}/parts/{part}' },
  ];
  const none = new URLSearchParams();

  test('allows a route the rules name, and gives the REST path', () => {
    expect(matchRestRoute(RULES, 'GET', [], none)).toMatchObject({ ok: true, path: [] });
    expect(matchRestRoute(RULES, 'put', ['g1', 'default'], none)).toMatchObject({
      ok: true,
      path: ['g1', 'default'],
    });
    expect(matchRestRoute(RULES, 'GET', ['audit'], none)).toMatchObject({ ok: true, path: ['things-audit'] });
    expect(matchRestRoute(RULES, 'GET', ['g1', 'parts', ID], none)).toMatchObject({
      ok: true,
      path: ['things', 'g1', 'parts', ID],
    });
  });

  test('a path no rule names is a 404', () => {
    expect(matchRestRoute(RULES, 'GET', ['g1', 'secrets'], none)).toEqual({
      ok: false,
      status: 404,
      error: 'Not found',
    });
  });

  test('a known path with another method is a 405', () => {
    expect(matchRestRoute(RULES, 'DELETE', ['g1', 'default'], none)).toEqual({
      ok: false,
      status: 405,
      error: 'Method not allowed',
    });
  });

  test.each([['..'], ['.'], ['a/b'], ['']])('a placeholder never takes %p', (value) => {
    expect(matchRestRoute(RULES, 'PUT', [value, 'default'], none)).toMatchObject({ ok: false, status: 404 });
  });

  test('a uuid placeholder takes only a UUID', () => {
    expect(matchRestRoute(RULES, 'GET', ['g1', 'parts', 'p1'], none)).toMatchObject({ ok: false, status: 404 });
  });

  test('forwards only the query parameters the rule lists', () => {
    const match = matchRestRoute(RULES, 'GET', [], new URLSearchParams('limit=5&cursor=abc'));
    expect(match.ok && match.query.toString()).toBe('limit=5&cursor=abc');
  });

  test('a query parameter the rule does not list is a 400 that names it', () => {
    expect(matchRestRoute(RULES, 'GET', [], new URLSearchParams('limit=5&tenantSlug=other'))).toEqual({
      ok: false,
      status: 400,
      error: 'Unknown query parameter: tenantSlug',
    });
    expect(matchRestRoute(RULES, 'POST', [], new URLSearchParams('limit=5'))).toMatchObject({
      ok: false,
      status: 400,
    });
  });
});
