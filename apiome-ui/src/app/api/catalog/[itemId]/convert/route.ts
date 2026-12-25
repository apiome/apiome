/**
 * POST /api/catalog/[itemId]/convert
 * Proxies to REST POST /v1/catalog/{tenantSlug}/{itemId}/convert
 *
 * The catalog → OpenAPI conversion endpoint (MFI-22.6), the source of the preview screen's live
 * dry-run (MFI-22.4). `?dryRun=true` returns the fidelity report + the would-be OpenAPI document
 * with **no side effects**; `?dryRun=false` (or omitted) runs the convert-to-project/version commit
 * job (MFI-22.5). A catalog item's id is a project id; the REST endpoint resolves its latest
 * revision and enforces the non-publishable slice (a Project's id, or an unknown id, yields 404).
 *
 * The request body carries the conversion target (`openapi` today) and optional user-supplied
 * defaults (info title/version, servers) that close cheap gaps before committing. The `dryRun` flag
 * is forwarded both as a query param (authoritative) and in the body, so the REST layer can honour
 * whichever it reads.
 *
 * The conversion runs in a worker (JOB-1.16): when it outlasts REST's short wait the answer is a
 * `202` with the job id, which this route follows to the job's result (`followJobResult`), so the
 * preview screen and the commit still receive the conversion's response.
 */
import { NextRequest, NextResponse } from 'next/server';
import { getAuthSession } from '@lib/auth/server-session';
import jwt from 'jsonwebtoken';
import { getTenantById } from '@lib/db/helper';
import { optionalJsonBodyOr400 } from '@lib/json-body';
import { getJwtSigningSecret } from '@lib/rest-auth';
import { proxyRestGet } from '@lib/primitives-api-proxy';
import { followJobResult } from '@lib/rest-job-result';
import { restCall } from '@lib/rest-call';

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

export async function POST(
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

    // The body carries { target, dryRun, defaults }, all optional: no body is a dry run. A malformed
    // one is refused, so `?dryRun=false` never commits a conversion from a body nobody could read.
    const body = await optionalJsonBodyOr400(request);
    if (body instanceof NextResponse) return body;
    // The query param is authoritative for the side-effect decision.
    const dryRunParam = request.nextUrl.searchParams.get('dryRun');
    const dryRun = dryRunParam !== null ? dryRunParam !== 'false' : body.dryRun !== false;

    const response = await restCall({
      baseUrl: REST_API_BASE_URL,
      path: ['catalog', tenant.slug, itemId, 'convert'],
      query: { dryRun: dryRun ? 'true' : 'false' },
      method: 'POST',
      headers: createAuthHeaders(user),
      body: JSON.stringify({
        target: body.target ?? 'openapi',
        dryRun,
        defaults: body.defaults,
      }),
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
    if (response.status === 202) {
      const result = await followJobResult({ data, error: null, status: 202 }, (resultPath) =>
        proxyRestGet(user, resultPath)
      );
      if (result.error) {
        return NextResponse.json(
          { success: false, error: result.error, detail: result.detail },
          { status: result.status }
        );
      }
      data = result.data;
      if (result.status === 202) {
        // Still running after the follow: hand back the accepted job so the caller can poll it.
        return NextResponse.json({ success: true, ...(data as object) }, { status: 202 });
      }
    } else if (!response.ok) {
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
