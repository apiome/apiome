/**
 * @jest-environment node
 *
 * Who may make a change — RCU-23 (#7827).
 *
 * A request from the app's own page passes the origin check, which says nothing about the person who
 * sent it. Each write here goes through the real middleware and then the real handler, with only the
 * session, the tenant lookup and apiome-rest replaced. The stand-in for apiome-rest reads the bearer
 * the route signed and the workspace it named, and refuses as REST does: no membership or no edit role
 * is a `403`. So these tests cover what the web app owes: no session, no call; the workspace comes from
 * the session; the bearer names the signed-in person; and REST's refusal reaches the browser.
 */

import { beforeEach, describe, expect, jest, test } from '@jest/globals';
import jwt from 'jsonwebtoken';

const mockSession = jest.fn<() => Promise<unknown>>();
const mockTenant = jest.fn<(id: string) => Promise<unknown>>();

jest.mock('@lib/auth/server-session', () => ({ getAuthSession: () => mockSession() }));
jest.mock('@lib/db/helper', () => ({ getTenantById: (id: string) => mockTenant(id) }));

import { NextRequest } from 'next/server';
import { PUT as putCategories } from '@/app/api/catalog/[itemId]/categories/route';
import { POST as convert } from '@/app/api/catalog/[itemId]/convert/route';
import { PUT as putTwoFactorPolicy } from '@/app/api/two-factor-policy/route';
import { POST as createSsoProvider } from '@/app/api/workspace-sso/[[...path]]/route';
import { middleware } from '../../src/middleware';

const SECRET = 'state-change-access-test-secret-0123456789';
const HOST = 'app.apiome.dev';

/** The live workspaces, by id. */
const TENANTS: Record<string, { id: string; slug: string; enabled: boolean }> = {
  't-acme': { id: 't-acme', slug: 'acme', enabled: true },
  't-globex': { id: 't-globex', slug: 'globex', enabled: true },
};

/** Who holds which role where, as apiome-rest knows it. Nobody here belongs to `globex`. */
const ROLES: Record<string, Record<string, 'owner' | 'viewer'>> = { acme: { ada: 'owner', vic: 'viewer' } };

/** The writes apiome-rest accepted, by workspace slug. */
let written: string[] = [];

/** apiome-rest: checks the bearer, then the caller's role in the workspace the URL names. */
const rest = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const answer = (status: number, body: unknown) =>
    new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
  const bearer = new Headers(init?.headers).get('authorization')?.replace('Bearer ', '');
  if (!bearer) return answer(401, { detail: 'Not authenticated' });
  const { user_id: userId } = jwt.verify(bearer, SECRET) as { user_id: string };
  const slug = /\/v1\/(?:tenants|catalog)\/([^/]+)\//.exec(String(input))?.[1] ?? '';
  const role = ROLES[slug]?.[userId];
  if (!role) return answer(403, { detail: 'Not a member of this workspace' });
  if (role === 'viewer') return answer(403, { detail: 'Permission denied' });
  written.push(slug);
  return answer(200, {});
});

/** Sign a person in with a workspace selected. */
const signIn = (userId: string, tenantId: string) =>
  mockSession.mockResolvedValue({
    user: { user_id: userId, email: `${userId}@example.com`, current_tenant_id: tenantId },
  });

beforeEach(() => {
  process.env.BETTER_AUTH_SECRET = SECRET;
  written = [];
  rest.mockClear();
  global.fetch = rest as unknown as typeof fetch;
  mockSession.mockReset();
  mockTenant.mockReset();
  mockTenant.mockImplementation(async (id) => TENANTS[id] ?? null);
});

const item = { params: Promise.resolve({ itemId: 'item-1' }) };

/** A name, the method and path, a valid body, and the handler. */
const WRITES: Array<[string, string, string, Record<string, unknown>, (request: NextRequest) => Promise<Response>]> = [
  ['two-factor policy', 'PUT', '/api/two-factor-policy', { require_two_factor: false }, (r) => putTwoFactorPolicy(r)],
  [
    'SSO provider',
    'POST',
    '/api/workspace-sso',
    { protocol: 'oidc', slug: 'okta' },
    (r) => createSsoProvider(r, { params: Promise.resolve({ path: [] }) }),
  ],
  ['catalog categories', 'PUT', '/api/catalog/item-1/categories', { domain: null, tags: [] }, (r) => putCategories(r, item)],
  ['catalog conversion', 'POST', '/api/catalog/item-1/convert', { dryRun: false }, (r) => convert(r, item)],
];

describe.each(WRITES)('%s', (_name, method, path, body, handler) => {
  /**
   * Send the write as the app's own page does: through the middleware, then to its route.
   *
   * @param extra - Fields to add to the body.
   * @returns The route's answer.
   */
  async function send(extra: Record<string, unknown> = {}): Promise<Response> {
    const request = new NextRequest(`https://${HOST}${path}`, {
      method,
      headers: { host: HOST, origin: `https://${HOST}`, 'content-type': 'application/json' },
      body: JSON.stringify({ ...body, ...extra }),
    });
    expect((await middleware(request)).headers.get('x-middleware-next')).toBe('1');
    return handler(request);
  }

  test('an owner of the workspace may make it', async () => {
    signIn('ada', 't-acme');
    expect((await send()).status).toBe(200);
    expect(written).toEqual(['acme']);
  });

  test('signed out: 401, and REST is never called', async () => {
    mockSession.mockResolvedValue(null);
    expect((await send()).status).toBe(401);
    expect(rest).not.toHaveBeenCalled();
  });

  test('wrong role: a viewer gets REST’s 403', async () => {
    signIn('vic', 't-acme');
    expect((await send()).status).toBe(403);
    expect(written).toEqual([]);
  });

  test('wrong tenant: a workspace the person does not belong to is a 403', async () => {
    signIn('ada', 't-globex');
    expect((await send()).status).toBe(403);
    expect(written).toEqual([]);
  });

  test('wrong tenant: a workspace that is gone is a 404, and REST is never called', async () => {
    signIn('ada', 't-deleted');
    expect((await send()).status).toBe(404);
    expect(rest).not.toHaveBeenCalled();
  });

  test('wrong tenant: a body that names another workspace does not move the write there', async () => {
    signIn('ada', 't-acme');
    await send({ tenant_id: 't-globex', tenant_slug: 'globex', current_tenant_id: 't-globex' });
    expect(written).toEqual(['acme']);
  });
});
