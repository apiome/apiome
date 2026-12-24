/**
 * Catch-all API Proxy for nested Path operations
 *
 * Handles all remaining path operations like:
 * - /request-bodies, /request-bodies/[id]/content-types
 * - /responses, /responses/[id]/content-types
 * - /parameters
 * - /operations/[id]/description
 * - /operations/[id]/parameters/[parameterId]/link
 * - /operations/[id]/request-body/[requestBodyId]/link
 * - /operations/[id]/responses/[responseId]/link
 */

import { NextRequest, NextResponse } from 'next/server';
import { getAuthSession } from '@lib/auth/server-session';
import jwt from 'jsonwebtoken';
import { getTenantById } from '@lib/db/helper';
import { getJwtSigningSecret } from '@lib/rest-auth';
import { matchRestRoute, type RestRouteRule } from '@lib/rest-allowlist';
import { restCall, uuid } from '@lib/rest-call';

/**
 * The nested REST routes this catch-all serves (RCU-37, #7841), below
 * `/v1/paths/{slug}/{versionId}/{pathId}`. Every id is a UUID; `{media}` is a media type's
 * name. Anything else is refused before a call.
 */
const ROUTES: readonly RestRouteRule[] = [
  { method: 'GET', path: 'operations/{operation:uuid}/description' },
  { method: 'PUT', path: 'operations/{operation:uuid}/description' },
  { method: 'GET', path: 'parameters' },
  { method: 'POST', path: 'parameters' },
  { method: 'DELETE', path: 'parameters/{parameter:uuid}' },
  { method: 'POST', path: 'operations/{operation:uuid}/parameters/{parameter:uuid}/link' },
  { method: 'DELETE', path: 'operations/{operation:uuid}/parameters/{parameter:uuid}/link' },
  { method: 'GET', path: 'request-bodies' },
  { method: 'POST', path: 'request-bodies' },
  { method: 'DELETE', path: 'request-bodies/{body:uuid}' },
  { method: 'POST', path: 'request-bodies/{body:uuid}/content-types' },
  { method: 'POST', path: 'request-bodies/{body:uuid}/content-types/{media}/copy-from-class' },
  { method: 'POST', path: 'operations/{operation:uuid}/request-body/{body:uuid}/link' },
  { method: 'DELETE', path: 'operations/{operation:uuid}/request-body/link' },
  { method: 'GET', path: 'responses' },
  { method: 'POST', path: 'responses' },
  { method: 'DELETE', path: 'responses/{response:uuid}' },
  { method: 'POST', path: 'responses/{response:uuid}/content-types' },
  { method: 'POST', path: 'responses/{response:uuid}/content-types/{media}/copy-from-class' },
  { method: 'POST', path: 'operations/{operation:uuid}/responses/{response:uuid}/link' },
  { method: 'DELETE', path: 'operations/{operation:uuid}/responses/{response:uuid}/link' },
];

const REST_API_BASE_URL = process.env.NEXT_PUBLIC_REST_API_BASE_URL || 'http://localhost:8000/v1';

interface SessionUser {
  user_id?: string;
  email?: string | null;
  name?: string | null;
  current_tenant_id?: string;
}

function createAuthHeaders(user: SessionUser): Record<string, string> {
  if (!user.user_id) {
    return { 'Content-Type': 'application/json' };
  }

  const secret = getJwtSigningSecret();
  if (!secret) {
    return { 'Content-Type': 'application/json' };
  }

  const encodedToken = jwt.sign(
    {
      user_id: user.user_id,
      sub: user.user_id,
      email: user.email,
      name: user.name,
      current_tenant_id: user.current_tenant_id,
    },
    secret,
    { algorithm: 'HS256', expiresIn: '1h' }
  );

  return {
    'Content-Type': 'application/json',
    'Authorization': `Bearer ${encodedToken}`,
  };
}

async function handleRestResponse(response: Response, defaultError: string): Promise<{ data: unknown; error: string | null; status: number }> {
  const contentType = response.headers.get('content-type');

  if (!contentType || !contentType.includes('application/json')) {
    const text = await response.text();
    return { data: null, error: text || defaultError, status: response.status || 500 };
  }

  const data = await response.json();

  if (!response.ok) {
    return { data: null, error: data.detail || defaultError, status: response.status };
  }

  return { data, error: null, status: response.status };
}

async function getAuthContext(session: any) {
  const user = session.user as { current_tenant_id?: string; user_id?: string };
  const tenantId = user.current_tenant_id;

  if (!tenantId) {
    return { error: 'No tenant selected', status: 400 };
  }

  const tenant = await getTenantById(tenantId);
  if (!tenant || !tenant.slug) {
    return { error: 'Tenant not found', status: 404 };
  }

  const headers = createAuthHeaders({
    user_id: user.user_id,
    email: session.user.email,
    name: session.user.name,
    current_tenant_id: tenantId,
  });

  return { tenant, headers, error: null };
}

/**
 * Forward one allowed nested path request to apiome-rest.
 *
 * @param method The HTTP method.
 * @param target The tenant slug, the version and path ids, and the sub-path segments.
 * @param headers The REST auth headers.
 * @param body The JSON body for a write, or none.
 * @returns REST's answer in the `{ success, data }` envelope; a 404, 405 or 400 when no allowed
 *   route matches or an id is not a UUID, without a call to apiome-rest.
 */
async function proxyRequest(
  method: string,
  target: { tenantSlug: string; versionId: string; pathId: string; slug: string[] },
  headers: Record<string, string>,
  body?: any
): Promise<NextResponse> {
  const match = matchRestRoute(ROUTES, method, target.slug, new URLSearchParams());
  if (!match.ok) {
    return NextResponse.json({ success: false, error: match.error }, { status: match.status });
  }

  const response = await restCall({
    baseUrl: REST_API_BASE_URL,
    path: ['paths', target.tenantSlug, uuid(target.versionId), uuid(target.pathId), ...match.path],
    method,
    headers,
    body: body && ['POST', 'PUT', 'PATCH'].includes(method) ? JSON.stringify(body) : undefined,
  });
  const { data, error, status } = await handleRestResponse(response, `Failed ${method} request`);

  if (error) {
    return NextResponse.json({ success: false, error }, { status });
  }

  return NextResponse.json({ success: true, data });
}

/**
 * GET handler for catch-all route
 */
export async function GET(
  request: NextRequest,
  { params }: { params: Promise<{ versionId: string; pathId: string; slug: string[] }> }
) {
  try {
    const { versionId, pathId, slug } = await params;
    const session = await getAuthSession();

    if (!session?.user) {
      return NextResponse.json({ success: false, error: 'Unauthorized' }, { status: 401 });
    }

    const context = await getAuthContext(session);
    if (context.error) {
      return NextResponse.json({ success: false, error: context.error }, { status: context.status! });
    }

    const target = { tenantSlug: context.tenant!.slug, versionId, pathId, slug };

    return proxyRequest('GET', target, context.headers!);
  } catch (error) {
    console.error('Error in catch-all GET:', error);
    const errorMessage = error instanceof Error ? error.message : 'Internal server error';
    return NextResponse.json({ success: false, error: errorMessage }, { status: 500 });
  }
}

/**
 * POST handler for catch-all route
 */
export async function POST(
  request: NextRequest,
  { params }: { params: Promise<{ versionId: string; pathId: string; slug: string[] }> }
) {
  try {
    const { versionId, pathId, slug } = await params;
    const session = await getAuthSession();

    if (!session?.user) {
      return NextResponse.json({ success: false, error: 'Unauthorized' }, { status: 401 });
    }

    const context = await getAuthContext(session);
    if (context.error) {
      return NextResponse.json({ success: false, error: context.error }, { status: context.status! });
    }

    let body = null;
    try {
      body = await request.json();
    } catch {
      // Empty body is okay for some POST requests (like link operations)
    }

    const target = { tenantSlug: context.tenant!.slug, versionId, pathId, slug };

    return proxyRequest('POST', target, context.headers!, body);
  } catch (error) {
    console.error('Error in catch-all POST:', error);
    const errorMessage = error instanceof Error ? error.message : 'Internal server error';
    return NextResponse.json({ success: false, error: errorMessage }, { status: 500 });
  }
}

/**
 * PUT handler for catch-all route
 */
export async function PUT(
  request: NextRequest,
  { params }: { params: Promise<{ versionId: string; pathId: string; slug: string[] }> }
) {
  try {
    const { versionId, pathId, slug } = await params;
    const session = await getAuthSession();

    if (!session?.user) {
      return NextResponse.json({ success: false, error: 'Unauthorized' }, { status: 401 });
    }

    const context = await getAuthContext(session);
    if (context.error) {
      return NextResponse.json({ success: false, error: context.error }, { status: context.status! });
    }

    const body = await request.json();
    const target = { tenantSlug: context.tenant!.slug, versionId, pathId, slug };

    return proxyRequest('PUT', target, context.headers!, body);
  } catch (error) {
    console.error('Error in catch-all PUT:', error);
    const errorMessage = error instanceof Error ? error.message : 'Internal server error';
    return NextResponse.json({ success: false, error: errorMessage }, { status: 500 });
  }
}

/**
 * DELETE handler for catch-all route
 */
export async function DELETE(
  request: NextRequest,
  { params }: { params: Promise<{ versionId: string; pathId: string; slug: string[] }> }
) {
  try {
    const { versionId, pathId, slug } = await params;
    const session = await getAuthSession();

    if (!session?.user) {
      return NextResponse.json({ success: false, error: 'Unauthorized' }, { status: 401 });
    }

    const context = await getAuthContext(session);
    if (context.error) {
      return NextResponse.json({ success: false, error: context.error }, { status: context.status! });
    }

    const target = { tenantSlug: context.tenant!.slug, versionId, pathId, slug };

    return proxyRequest('DELETE', target, context.headers!);
  } catch (error) {
    console.error('Error in catch-all DELETE:', error);
    const errorMessage = error instanceof Error ? error.message : 'Internal server error';
    return NextResponse.json({ success: false, error: errorMessage }, { status: 500 });
  }
}
