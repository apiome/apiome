/**
 * API proxy for the consumer contract registry — CTG-4.1 (#4479)
 *
 * Forwards `/api/consumers/<projectRef>/...` to the REST service's tenant-scoped
 * `/v1/tenants/{tenantSlug}/projects/{projectRef}/...` endpoints, minting a short-lived JWT from
 * the authenticated session exactly like the other UI proxies. The tenant slug is resolved
 * server-side from the session, so the browser never needs it — and never gets to choose it.
 *
 * The browser talks to this route, not to REST: the RBAC decision
 * (`consumer_contracts:view|create|edit|delete`) belongs to the REST service holding the
 * session's identity, not to client code.
 *
 * ### Two sibling resources, one route, no reserved slugs
 *
 * REST keeps the picker's catalogue and the Pact import on sibling paths
 * (`consumer-surface`, `consumer-pact-imports`) so neither word is carved out of the consumer
 * slug space. This route preserves that: the two are addressed with a **colon-prefixed marker**
 * segment, and a colon is a character `consumer_slug_shape_check` forbids — so a consumer really
 * can be called `surface` and still be reachable.
 *
 * Examples:
 *   GET    /api/consumers/pets                        -> GET    …/projects/pets/consumers
 *   POST   /api/consumers/pets                        -> POST   …/projects/pets/consumers
 *   GET    /api/consumers/pets/:surface?version=1.0.0 -> GET    …/projects/pets/consumer-surface
 *   POST   /api/consumers/pets/:pact-imports          -> POST   …/projects/pets/consumer-pact-imports
 *   GET    /api/consumers/pets/:suggestions           -> GET    …/projects/pets/consumer-suggestions
 *   POST   /api/consumers/pets/:suggestions/ua:x/register -> POST …/consumer-suggestions/ua:x/register
 *   GET    /api/consumers/pets/billing                -> GET    …/projects/pets/consumers/billing
 *   PUT    /api/consumers/pets/billing/contract       -> PUT    …/consumers/billing/contract
 *   DELETE /api/consumers/pets/billing                -> DELETE …/projects/pets/consumers/billing
 */

import { NextRequest, NextResponse } from 'next/server';

import { getAuthenticatedTenantContext, type SessionUser } from '@lib/primitives-api-proxy';
import { restErrorMessage } from '@lib/rest-error-message';
import { createRestAuthHeaders, REST_API_BASE_URL } from '@lib/rest-auth';
import { matchRestRoute, type RestRouteRule } from '@lib/rest-allowlist';
import { restCall } from '@lib/rest-call';

/**
 * The REST routes this proxy serves (RCU-37, #7841), below `/v1/tenants/{slug}/projects`.
 *
 * The colon-prefixed markers (`:surface`, `:pact-imports`, `:suggestions`) come first: they
 * address the sibling resources instead of a consumer, and a colon is a character a consumer
 * slug cannot hold.
 */
const ROUTES: readonly RestRouteRule[] = [
  { method: 'GET', path: '{project}/:surface', to: '{project}/consumer-surface', query: ['version'] },
  { method: 'POST', path: '{project}/:pact-imports', to: '{project}/consumer-pact-imports' },
  { method: 'GET', path: '{project}/:suggestions', to: '{project}/consumer-suggestions', query: ['days', 'limit'] },
  {
    method: 'POST',
    path: '{project}/:suggestions/{suggestion}/register',
    to: '{project}/consumer-suggestions/{suggestion}/register',
  },
  {
    method: 'GET',
    path: '{project}',
    to: '{project}/consumers',
    query: ['team', 'runtime_days', 'limit', 'cursor'],
  },
  { method: 'POST', path: '{project}', to: '{project}/consumers' },
  { method: 'GET', path: '{project}/{consumer}', to: '{project}/consumers/{consumer}' },
  { method: 'PATCH', path: '{project}/{consumer}', to: '{project}/consumers/{consumer}' },
  { method: 'DELETE', path: '{project}/{consumer}', to: '{project}/consumers/{consumer}' },
  {
    method: 'GET',
    path: '{project}/{consumer}/contract',
    to: '{project}/consumers/{consumer}/contract',
    query: ['revision'],
  },
  {
    method: 'PUT',
    path: '{project}/{consumer}/contract',
    to: '{project}/consumers/{consumer}/contract',
    query: ['version'],
  },
  {
    method: 'GET',
    path: '{project}/{consumer}/contract-revisions',
    to: '{project}/consumers/{consumer}/contract-revisions',
    query: ['limit'],
  },
  {
    method: 'GET',
    path: '{project}/{consumer}/bindings',
    to: '{project}/consumers/{consumer}/bindings',
    query: ['include_deleted', 'limit', 'cursor'],
  },
  { method: 'POST', path: '{project}/{consumer}/bindings', to: '{project}/consumers/{consumer}/bindings' },
  {
    method: 'DELETE',
    path: '{project}/{consumer}/bindings',
    to: '{project}/consumers/{consumer}/bindings',
    query: ['erase'],
  },
  {
    method: 'DELETE',
    path: '{project}/{consumer}/bindings/{binding}',
    to: '{project}/consumers/{consumer}/bindings/{binding}',
  },
  {
    method: 'GET',
    path: '{project}/{consumer}/runtime',
    to: '{project}/consumers/{consumer}/runtime',
    query: ['days'],
  },
  {
    method: 'GET',
    path: '{project}/{consumer}/pact',
    to: '{project}/consumers/{consumer}/pact',
    query: ['revision', 'provider'],
  },
  {
    method: 'POST',
    path: '{project}/{consumer}/pact/publish',
    to: '{project}/consumers/{consumer}/pact/publish',
  },
];

/**
 * Forward the request to the REST API and translate the response back to the browser.
 *
 * @param request The incoming request.
 * @param segments The path segments after `/api/consumers`.
 * @param method The HTTP method to forward.
 * @param withBody Whether to forward the request body.
 * @returns The response to send to the browser.
 */
async function forward(
  request: NextRequest,
  segments: string[],
  method: string,
  withBody: boolean,
): Promise<NextResponse> {
  try {
    const context = await getAuthenticatedTenantContext();
    if (!context.ok) {
      return NextResponse.json(
        { success: false, error: context.error },
        { status: context.status },
      );
    }

    if (!segments[0]) {
      return NextResponse.json(
        { success: false, error: 'A project is required' },
        { status: 400 },
      );
    }
    const match = matchRestRoute(ROUTES, method, segments ?? [], request.nextUrl.searchParams);
    if (!match.ok) {
      return NextResponse.json({ success: false, error: match.error }, { status: match.status });
    }

    const body = withBody ? await request.text() : '';
    const response = await restCall({
      baseUrl: REST_API_BASE_URL,
      path: ['tenants', context.tenantSlug, 'projects', ...match.path],
      query: match.query,
      method,
      headers: createRestAuthHeaders(context.user as SessionUser),
      cache: 'no-store',
      body: body || undefined,
    });

    // 204 No Content (retiring a consumer) carries no body.
    if (response.status === 204) {
      return new NextResponse(null, { status: 204 });
    }

    const data = await response.json();
    if (!response.ok) {
      // Registry refusals arrive as `{detail: {code, message}}`, so the stable code survives to
      // the client rather than being flattened into prose.
      const detail = (data as { detail?: { code?: unknown } } | null)?.detail;
      const code =
        detail && typeof detail === 'object' && typeof detail.code === 'string'
          ? { code: detail.code }
          : {};
      return NextResponse.json(
        { success: false, error: restErrorMessage(data), ...code },
        { status: response.status },
      );
    }
    return NextResponse.json({ success: true, data });
  } catch (error) {
    const message = error instanceof Error ? error.message : 'Internal server error';
    return NextResponse.json({ success: false, error: message }, { status: 500 });
  }
}

type RouteCtx = { params: Promise<{ path?: string[] }> };

export async function GET(request: NextRequest, ctx: RouteCtx) {
  const { path } = await ctx.params;
  return forward(request, path ?? [], 'GET', false);
}

export async function POST(request: NextRequest, ctx: RouteCtx) {
  const { path } = await ctx.params;
  return forward(request, path ?? [], 'POST', true);
}

export async function PUT(request: NextRequest, ctx: RouteCtx) {
  const { path } = await ctx.params;
  return forward(request, path ?? [], 'PUT', true);
}

export async function PATCH(request: NextRequest, ctx: RouteCtx) {
  const { path } = await ctx.params;
  return forward(request, path ?? [], 'PATCH', true);
}

export async function DELETE(request: NextRequest, ctx: RouteCtx) {
  const { path } = await ctx.params;
  return forward(request, path ?? [], 'DELETE', false);
}
