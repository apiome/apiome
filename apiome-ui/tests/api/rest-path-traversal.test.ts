/**
 * @jest-environment node
 *
 * Proxy routes never let a request value choose the apiome-rest path (RCU-37, #7841).
 *
 * Before the fix, `GET /api/catalog/x%2F..%2F..%2Ftenants%2Facme%2Frepositories` reached the
 * handler as `itemId = "x/../../tenants/acme/repositories"`, was written into the REST URL as it
 * was, and URL parsing collapsed it to `/v1/tenants/acme/repositories`: any REST path, under the
 * caller's own token. The same held for ids read from the query string or the JSON body, and the
 * catch-all proxies forwarded every sub-path, query string and method.
 *
 * These drive the real handlers with the session, the tenant lookup and the upstream `fetch`
 * mocked. Each family has the attack (refused, with no call to apiome-rest), the ordinary request
 * (still forwarded, to the session's own workspace) and the guards (signed out, a workspace that
 * is gone, a role apiome-rest refuses).
 */

import { beforeEach, describe, expect, jest, test } from '@jest/globals';

jest.mock('@lib/auth/server-session', () => ({
  getAuthSession: jest.fn(),
}));

jest.mock('@lib/db/helper', () => ({
  getTenantById: jest.fn(),
}));

jest.mock('@lib/rest-auth', () => ({
  createRestAuthHeaders: jest.fn(() => ({
    'Content-Type': 'application/json',
    Authorization: 'Bearer test-token',
  })),
  getJwtSigningSecret: jest.fn(() => 'test-secret'),
  getRestApiBaseUrl: jest.fn(() => 'http://rest.test/v1'),
  REST_API_BASE_URL: 'http://rest.test/v1',
}));

import { NextRequest } from 'next/server';
import { getAuthSession } from '@lib/auth/server-session';
import { getTenantById } from '@lib/db/helper';
import { GET as getCatalogItem } from '@/app/api/catalog/[itemId]/route';
import { GET as getCatalogSource } from '@/app/api/catalog/[itemId]/source/route';
import { DELETE as deleteProject, GET as getProject } from '@/app/api/projects/[projectId]/route';
import { GET as listVersions, POST as createVersion } from '@/app/api/versions/route';
import { DELETE as deleteVersion } from '@/app/api/versions/[versionId]/route';
import { DELETE as deleteClass } from '@/app/api/classes/[classId]/route';
import { GET as getProperty } from '@/app/api/properties/[projectId]/[propertyId]/route';
import { DELETE as deletePrimitive } from '@/app/api/primitives/[primitiveId]/route';
import { GET as listPaths } from '@/app/api/paths/[versionId]/route';
import {
  DELETE as deleteNested,
  GET as getNested,
  POST as postNested,
} from '@/app/api/paths/[versionId]/[pathId]/[...slug]/route';
import {
  DELETE as deleteStyleGuide,
  GET as getStyleGuides,
  PUT as putStyleGuide,
} from '@/app/api/style-guides/[[...path]]/route';
import { GET as getQualityPolicy, POST as postQualityPolicy } from '@/app/api/quality-policy/[[...path]]/route';
import { GET as getVerificationPolicy } from '@/app/api/verification-policy/[[...path]]/route';
import { GET as getVerificationTargets } from '@/app/api/verification-targets/[[...path]]/route';
import { DELETE as deleteConsumer, GET as getConsumers } from '@/app/api/consumers/[[...path]]/route';
import { GET as getSdkSettings } from '@/app/api/sdk-settings/[[...path]]/route';
import { GET as getSlate, POST as postSlate } from '@/app/api/slate/[[...path]]/route';
import { normalizeSchemaRef } from '@lib/schema-bench-proxy';

const mockSession = getAuthSession as unknown as jest.Mock;
const mockTenant = getTenantById as unknown as jest.Mock;

const TENANT_ID = '550e8400-e29b-41d4-a716-446655440000';
const PROJECT_ID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const VERSION_ID = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
const OTHER_ID = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc';
const USER = {
  user_id: '660e8400-e29b-41d4-a716-446655440001',
  email: 'ada@example.com',
  name: 'Ada',
  current_tenant_id: TENANT_ID,
};

/** The value the issue's example sends as an id. */
const TRAVERSAL = 'x/../../tenants/acme/repositories';

let fetchMock: jest.Mock;

/**
 * Answer every upstream call with one reply.
 *
 * @param body - The JSON body.
 * @param status - The HTTP status.
 */
function upstream(body: unknown, status = 200): void {
  fetchMock = jest.fn(
    async () =>
      new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
  ) as unknown as jest.Mock;
  global.fetch = fetchMock as unknown as typeof fetch;
}

/** The path and query the handler asked apiome-rest for. */
function calledPath(call = 0): string {
  const url = new URL(String((fetchMock.mock.calls[call] as unknown[])[0]));
  return `${url.pathname}${url.search}`;
}

/** The method the handler used upstream. */
function calledMethod(call = 0): string {
  return String(((fetchMock.mock.calls[call] as unknown[])[1] as RequestInit).method);
}

/**
 * A request to a proxy route.
 *
 * @param path - The path and query below the app's origin.
 * @param init - The method and JSON body.
 * @returns The request.
 */
function request(path: string, init: { method?: string; body?: unknown } = {}): NextRequest {
  return new NextRequest(`http://ui.test${path}`, {
    method: init.method ?? 'GET',
    ...(init.body === undefined
      ? {}
      : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(init.body) }),
  });
}

/** Route params, as Next hands them over. */
function params<T>(value: T): { params: Promise<T> } {
  return { params: Promise.resolve(value) };
}

beforeEach(() => {
  jest.clearAllMocks();
  jest.spyOn(console, 'error').mockImplementation(() => undefined);
  mockSession.mockResolvedValue({ user: USER });
  mockTenant.mockResolvedValue({ id: TENANT_ID, slug: 'acme' });
  upstream({ id: PROJECT_ID });
});

describe('the catalog item route (the confirmed case)', () => {
  test('refuses an item id that would walk out of the catalog path', async () => {
    const response = await getCatalogItem(request('/api/catalog/x'), params({ itemId: TRAVERSAL }));
    expect(response.status).toBe(400);
    await expect(response.json()).resolves.toEqual({ success: false, error: 'Invalid request path' });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  test.each(['..', `${PROJECT_ID}/source`, `${PROJECT_ID}?include_deleted=true`, 'orders-api'])(
    'refuses the item id %p',
    async (itemId) => {
      const response = await getCatalogItem(request('/api/catalog/x'), params({ itemId }));
      expect(response.status).toBe(400);
      expect(fetchMock).not.toHaveBeenCalled();
    }
  );

  test('forwards a real item id to the catalog of the session workspace', async () => {
    const response = await getCatalogItem(request(`/api/catalog/${PROJECT_ID}`), params({ itemId: PROJECT_ID }));
    expect(response.status).toBe(200);
    expect(calledPath()).toBe(`/v1/catalog/acme/${PROJECT_ID}`);
  });

  test('the source route refuses the same value', async () => {
    const response = await getCatalogSource(request('/api/catalog/x/source'), params({ itemId: TRAVERSAL }));
    expect(response.status).toBe(400);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('who is allowed to ask', () => {
  test('a signed-out request is a 401, with no call to apiome-rest', async () => {
    mockSession.mockResolvedValue(null);
    const responses = await Promise.all([
      getCatalogItem(request(`/api/catalog/${PROJECT_ID}`), params({ itemId: PROJECT_ID })),
      getProject(request(`/api/projects/${PROJECT_ID}`), params({ projectId: PROJECT_ID })),
      getStyleGuides(request('/api/style-guides'), params({})),
      getConsumers(request('/api/consumers/pets'), params({ path: ['pets'] })),
      getSlate(request('/api/slate/sites'), params({ path: ['sites'] })),
      getNested(
        request(`/api/paths/${VERSION_ID}/${OTHER_ID}/parameters`),
        params({ versionId: VERSION_ID, pathId: OTHER_ID, slug: ['parameters'] })
      ),
    ]);
    expect(responses.map((response) => response.status)).toEqual([401, 401, 401, 401, 401, 401]);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  test('a workspace that is gone is a 404, with no call to apiome-rest', async () => {
    mockTenant.mockResolvedValue(null);
    const responses = await Promise.all([
      getCatalogItem(request(`/api/catalog/${PROJECT_ID}`), params({ itemId: PROJECT_ID })),
      getStyleGuides(request('/api/style-guides'), params({})),
      getSlate(request('/api/slate/sites'), params({ path: ['sites'] })),
    ]);
    expect(responses.map((response) => response.status)).toEqual([404, 404, 404]);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  test('the workspace in the REST path is the session one, whatever the request names', async () => {
    await getProject(
      request(`/api/projects/${PROJECT_ID}?tenant=globex&tenantSlug=globex`),
      params({ projectId: PROJECT_ID })
    );
    expect(calledPath()).toBe(`/v1/projects/acme/${PROJECT_ID}`);
  });

  test('a role apiome-rest refuses keeps its 403', async () => {
    upstream({ detail: 'Viewers cannot delete a project' }, 403);
    const response = await deleteProject(
      request(`/api/projects/${PROJECT_ID}`, { method: 'DELETE' }),
      params({ projectId: PROJECT_ID })
    );
    expect(response.status).toBe(403);
    await expect(response.json()).resolves.toMatchObject({ success: false, error: 'Viewers cannot delete a project' });
  });
});

describe('ids from the path, the query string and the body', () => {
  test('a project id that is not a UUID never retargets a write', async () => {
    const response = await deleteProject(
      request('/api/projects/x', { method: 'DELETE' }),
      params({ projectId: '../../access/acme/members' })
    );
    expect(response.status).toBe(400);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  test('a project id in the query string is checked', async () => {
    const response = await listVersions(request(`/api/versions?projectId=${encodeURIComponent('../../projects/acme')}`));
    expect(response.status).toBe(400);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  test('a real project id in the query string is forwarded', async () => {
    upstream([]);
    const response = await listVersions(request(`/api/versions?projectId=${PROJECT_ID}`));
    expect(response.status).toBe(200);
    expect(calledPath()).toBe(`/v1/versions/acme/${PROJECT_ID}`);
  });

  test('a project id in the JSON body is checked', async () => {
    const response = await createVersion(
      request('/api/versions', {
        method: 'POST',
        body: { projectId: '../../primitives/acme', version_tag: '1.0.0', description: 'x' },
      })
    );
    expect(response.status).toBe(400);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  test('a version delete checks both ids', async () => {
    const response = await deleteVersion(
      request(`/api/versions/${VERSION_ID}?projectId=..`, { method: 'DELETE' }),
      params({ versionId: VERSION_ID })
    );
    expect(response.status).toBe(400);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  test('class, property, primitive and path ids are checked', async () => {
    const responses = await Promise.all([
      deleteClass(request('/api/classes/x', { method: 'DELETE' }), params({ classId: '../version/x' })),
      getProperty(request('/api/properties/x/y'), params({ projectId: PROJECT_ID, propertyId: '..' })),
      deletePrimitive(request('/api/primitives/x', { method: 'DELETE' }), params({ primitiveId: 'import/review' })),
      listPaths(request('/api/paths/x'), params({ versionId: `${VERSION_ID}/${OTHER_ID}/full` })),
    ]);
    expect(responses.map((response) => response.status)).toEqual([400, 400, 400, 400]);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('the nested paths catch-all', () => {
  const nested = (slug: string[]) => params({ versionId: VERSION_ID, pathId: OTHER_ID, slug });

  test('forwards a route the allowlist names', async () => {
    await getNested(request('/api/paths/v/p/parameters'), nested(['parameters']));
    expect(calledPath()).toBe(`/v1/paths/acme/${VERSION_ID}/${OTHER_ID}/parameters`);
    await postNested(
      request('/api/paths/v/p/x', { method: 'POST' }),
      nested(['operations', PROJECT_ID, 'responses', OTHER_ID, 'link'])
    );
    expect(calledPath(1)).toBe(
      `/v1/paths/acme/${VERSION_ID}/${OTHER_ID}/operations/${PROJECT_ID}/responses/${OTHER_ID}/link`
    );
    expect(calledMethod(1)).toBe('POST');
  });

  test.each([
    [['..', '..', '..', 'projects', 'acme']],
    [['parameters', '..', '..', OTHER_ID]],
    [['secrets']],
    [['parameters', 'not-a-uuid']],
  ])('refuses the sub-path %p', async (slug) => {
    const response = await deleteNested(request('/api/paths/v/p/x', { method: 'DELETE' }), nested(slug));
    expect([404, 405]).toContain(response.status);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  test('refuses a version or path id that is not a UUID', async () => {
    const response = await getNested(
      request('/api/paths/v/p/parameters'),
      params({ versionId: '..', pathId: OTHER_ID, slug: ['parameters'] })
    );
    expect(response.status).toBe(400);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('the catch-all proxies', () => {
  test('style guides: an allowed route is forwarded with its allowed query', async () => {
    await getStyleGuides(request('/api/style-guides?limit=20'), params({}));
    expect(calledPath()).toBe('/v1/style-guides/acme?limit=20');
    await putStyleGuide(
      request('/api/style-guides/g1/assignments/projects/p1', { method: 'PUT', body: {} }),
      params({ path: ['g1', 'assignments', 'projects', 'p1'] })
    );
    expect(calledPath(1)).toBe('/v1/style-guides/acme/g1/assignments/projects/p1');
    expect(calledMethod(1)).toBe('PUT');
  });

  test.each([
    ['a dot segment', ['..', '..', 'tenants', 'acme', 'repositories'], '', 404],
    ['a sub-path REST does not have', ['g1', 'secrets'], '', 404],
    ['a query parameter the route does not take', [], '?tenantSlug=globex', 400],
  ])('style guides: %s is refused', async (_label, path, query, status) => {
    const response = await getStyleGuides(request(`/api/style-guides${query}`), params({ path }));
    expect(response.status).toBe(status);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  test('style guides: a method the route does not have is a 405', async () => {
    const response = await deleteStyleGuide(
      request('/api/style-guides/g1/rules', { method: 'DELETE' }),
      params({ path: ['g1', 'rules'] })
    );
    expect(response.status).toBe(405);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  test('quality policy: waivers map onto the sibling governance resource, and nothing below it', async () => {
    await getQualityPolicy(request('/api/quality-policy/waivers?activeOnly=true'), params({ path: ['waivers'] }));
    expect(calledPath()).toBe('/v1/tenants/acme/governance/quality-waivers?activeOnly=true');
    const below = await postQualityPolicy(
      request('/api/quality-policy/waivers/x', { method: 'POST', body: {} }),
      params({ path: ['waivers', '..', '..', 'members'] })
    );
    expect(below.status).toBe(404);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  test('verification policy: only its own routes', async () => {
    await getVerificationPolicy(request('/api/verification-policy/versions?limit=5'), params({ path: ['versions'] }));
    expect(calledPath()).toBe('/v1/tenants/acme/governance/verification-policy/versions?limit=5');
    const other = await getVerificationPolicy(request('/api/verification-policy/x'), params({ path: ['..', 'quality-policy'] }));
    expect(other.status).toBe(404);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  test('verification targets: the audit rewrite stays, a raw query string does not', async () => {
    await getVerificationTargets(request('/api/verification-targets/audit?limit=5'), params({ path: ['audit'] }));
    expect(calledPath()).toBe('/v1/tenants/acme/verification-targets-audit?limit=5');
    await getVerificationTargets(request('/api/verification-targets/staging'), params({ path: ['staging'] }));
    expect(calledPath(1)).toBe('/v1/tenants/acme/verification-targets/staging');
    const refused = await getVerificationTargets(
      request('/api/verification-targets?tenantSlug=globex'),
      params({})
    );
    expect(refused.status).toBe(400);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  test('consumers: the markers and the consumer routes are forwarded', async () => {
    await getConsumers(request('/api/consumers/pets/:surface?version=1.0.0'), params({ path: ['pets', ':surface'] }));
    expect(calledPath()).toBe('/v1/tenants/acme/projects/pets/consumer-surface?version=1.0.0');
    await getConsumers(request('/api/consumers/pets?team=payments'), params({ path: ['pets'] }));
    expect(calledPath(1)).toBe('/v1/tenants/acme/projects/pets/consumers?team=payments');
    await deleteConsumer(
      request('/api/consumers/pets/billing/bindings?erase=true', { method: 'DELETE' }),
      params({ path: ['pets', 'billing', 'bindings'] })
    );
    expect(calledPath(2)).toBe('/v1/tenants/acme/projects/pets/consumers/billing/bindings?erase=true');
  });

  test.each([
    [['..', 'repositories']],
    [['pets', '..', '..', 'repositories']],
    [['pets', 'billing', 'bindings', 'b1', 'extra']],
  ])('consumers: the sub-path %p is refused', async (path) => {
    const response = await getConsumers(request('/api/consumers/x'), params({ path }));
    expect([404, 405]).toContain(response.status);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  test('sdk settings: a project reference is one safe segment, and no query is taken', async () => {
    await getSdkSettings(request('/api/sdk-settings/pets'), params({ path: ['pets'] }));
    expect(calledPath()).toBe('/v1/projects/acme/pets/sdk-settings');
    const dots = await getSdkSettings(request('/api/sdk-settings/x'), params({ path: ['..'] }));
    expect(dots.status).toBe(400);
    const query = await getSdkSettings(request('/api/sdk-settings?tenantSlug=globex'), params({}));
    expect(query.status).toBe(400);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  test('slate: the release routes are forwarded, without a tenant in the path or the query', async () => {
    await getSlate(
      request('/api/slate/sites/s1/releases?environmentId=e1&limit=5'),
      params({ path: ['sites', 's1', 'releases'] })
    );
    expect(calledPath()).toBe('/v1/slate/sites/s1/releases?environmentId=e1&limit=5');
    await postSlate(
      request('/api/slate/environments/e1/promote', { method: 'POST', body: { releaseId: 'r1' } }),
      params({ path: ['environments', 'e1', 'promote'] })
    );
    expect(calledPath(1)).toBe('/v1/slate/environments/e1/promote');
  });

  test.each([
    ['a dot segment', 'GET', ['sites', '..', '..', 'tenants', 'acme'], '', 404],
    ['an id that holds a path', 'GET', ['sites', 'site/../evil', 'releases'], '', 404],
    ['a family with no screen here', 'GET', ['environments', 'e1', 'functions'], '', 404],
    ['a method the route does not have', 'POST', ['releases', 'r1'], '', 405],
    ['the tenant override', 'GET', ['sites'], '?tenantSlug=globex', 400],
  ])('slate: %s is refused', async (_label, method, path, query, status) => {
    const handler = method === 'GET' ? getSlate : postSlate;
    const response = await handler(request(`/api/slate/x${query}`, { method }), params({ path }));
    expect(response.status).toBe(status);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('a schema reference', () => {
  test.each(['project/shop/../../tenants', '../x', 'project/./shop', 'project//shop', 'project\\shop'])(
    'refuses %p',
    (ref) => {
      expect(normalizeSchemaRef(ref)).toEqual({ error: 'The schema reference is not valid.' });
    }
  );

  test('keeps a path-shaped reference', () => {
    expect(normalizeSchemaRef('/project/shop/2.0.0/Order/')).toEqual({ ref: 'project/shop/2.0.0/Order' });
  });
});
