/**
 * GET /api/catalog/[itemId]/lint
 * Proxies to REST GET /v1/catalog/{tenantSlug}/{itemId}/lint
 *
 * The catalog analog of the per-version lint proxy (MFI-23.10): returns the server-computed
 * quality score + itemized lint findings for a catalog item's latest revision, so the Catalog
 * card/detail lint orbs can open the same authoritative report the Projects screens use — no
 * client-side scoring. A catalog item's id is a project id; the REST endpoint resolves the latest
 * revision and enforces the non-publishable slice (a Project's id, or an unknown id, yields 404).
 * When REST answers 202 (a worker is linting the revision, JOB-1.15) the lint run is followed to
 * its end, so callers always get the finished report.
 */
import { NextRequest, NextResponse } from 'next/server';
import { getAuthSession } from '@lib/auth/server-session';
import jwt from 'jsonwebtoken';
import { getTenantById } from '@lib/db/helper';
import { getJwtSigningSecret } from '@lib/rest-auth';
import { fetchLintReport } from '@lib/lint-run';
import { safeRestUrl, UNSAFE_REST_PATH_MESSAGE } from '@lib/rest-call';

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
    Authorization: `Bearer ${encodedToken}`,
  };
}

export async function GET(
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
    const url = safeRestUrl(['catalog', tenant.slug, itemId, 'lint'], null, REST_API_BASE_URL);
    if (!url) {
      return NextResponse.json({ success: false, error: UNSAFE_REST_PATH_MESSAGE }, { status: 400 });
    }
    // JOB-1.15: a report that is not stored yet is linted by a worker; follow the run to its end.
    const response = await fetchLintReport(url, {
      headers: createAuthHeaders(user),
      restBaseUrl: REST_API_BASE_URL,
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
