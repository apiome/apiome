/**
 * API Proxy for a catalog item's categories (MFI-6.3, #3755)
 *
 * `PUT /api/catalog/[itemId]/categories` → `PUT /v1/catalog/{tenant}/{itemId}/categories`.
 * Sets the item's manual domain and tags (the paradigm is derived, not settable). The body is
 * `{ domain: string | null, tags: string[] }`; the REST API validates and normalizes both, and
 * its 404 / 403 / 422 come back as `{ success: false, detail }` with the same status.
 */

import { NextRequest, NextResponse } from 'next/server';
import { getAuthSession } from '@lib/auth/server-session';
import jwt from 'jsonwebtoken';
import { getTenantById } from '@lib/db/helper';
import { jsonBodyOr400 } from '@lib/json-body';
import { getJwtSigningSecret } from '@lib/rest-auth';
import { restCall } from '@lib/rest-call';

const REST_API_BASE_URL = process.env.NEXT_PUBLIC_REST_API_BASE_URL || 'http://localhost:8000/v1';

interface SessionUser {
  user_id?: string;
  email?: string | null;
  name?: string | null;
  current_tenant_id?: string;
}

/** Sign the session user into the REST API's bearer token (same recipe as the sibling proxies). */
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
    Authorization: `Bearer ${encodedToken}`,
  };
}

/**
 * PUT /api/catalog/[itemId]/categories
 *
 * @param request The request; its JSON body is `{ domain, tags }`.
 * @param params The route params (`itemId`).
 * @returns `{ success: true, paradigm, domain, tags }`, or `{ success: false, detail }`.
 */
export async function PUT(
  request: NextRequest,
  { params }: { params: Promise<{ itemId: string }> }
) {
  try {
    const session = await getAuthSession();
    if (!session?.user) {
      return NextResponse.json({ success: false, error: 'Unauthorized' }, { status: 401 });
    }
    const user = session.user as SessionUser;
    const tenantId = user.current_tenant_id;
    if (!tenantId) {
      return NextResponse.json({ success: false, error: 'No tenant selected' }, { status: 400 });
    }
    const tenant = await getTenantById(tenantId);
    if (!tenant?.slug) {
      return NextResponse.json({ success: false, error: 'Tenant not found' }, { status: 404 });
    }
    const { itemId } = await params;

    const body = await jsonBodyOr400(request);
    if (body instanceof NextResponse) return body;
    const domain = typeof body.domain === 'string' ? body.domain : null;
    const tags = Array.isArray(body.tags)
      ? body.tags.filter((tag): tag is string => typeof tag === 'string')
      : [];

    const url =
      ['catalog', tenant.slug, itemId, 'categories'];
    const response = await restCall({
      baseUrl: REST_API_BASE_URL,
      path: url,
      method: 'PUT',
      headers: createAuthHeaders(user),
      body: JSON.stringify({ domain, tags }),
    });
    const text = await response.text();
    let data: unknown = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      return NextResponse.json(
        { success: false, error: text || 'Invalid JSON from REST API' },
        { status: response.status || 500 }
      );
    }
    if (!response.ok) {
      return NextResponse.json(
        {
          success: false,
          ...(typeof data === 'object' && data !== null ? (data as object) : { detail: data }),
        },
        { status: response.status }
      );
    }
    return NextResponse.json({
      success: true,
      ...(typeof data === 'object' && data !== null ? (data as object) : {}),
    });
  } catch (e) {
    const msg = e instanceof Error ? e.message : 'Internal server error';
    return NextResponse.json({ success: false, error: msg }, { status: 500 });
  }
}
