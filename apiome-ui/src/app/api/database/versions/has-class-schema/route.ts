import { NextRequest, NextResponse } from 'next/server';
import { getAuthSession } from '@lib/auth/server-session';
import { getVersionHasClassSchemaMap } from '@lib/db/helper-database';
import { isUuid } from '@lib/comment-discussion';

export const dynamic = 'force-dynamic';

/**
 * Resolve the caller's tenant from the session.
 *
 * @returns The tenant id, or the refusal to send: 401 when signed out, 400 with no tenant selected.
 */
async function sessionTenant(): Promise<{ tenantId: string } | { refusal: NextResponse }> {
  const session = await getAuthSession();
  if (!session?.user) {
    return { refusal: NextResponse.json({ success: false, error: 'Unauthorized' }, { status: 401 }) };
  }
  const tenantId = (session.user as { current_tenant_id?: string }).current_tenant_id;
  if (!tenantId) {
    return { refusal: NextResponse.json({ success: false, error: 'No tenant selected' }, { status: 400 }) };
  }
  return { tenantId };
}

/**
 * Read the map for a list of ids, within one tenant.
 *
 * @param versionIds The revision ids asked about.
 * @param tenantId The session's tenant: a revision of another tenant reads as `false`.
 * @returns `{ success: true, map }`, or a 500 with the error when the read throws.
 */
async function answer(versionIds: string[], tenantId: string): Promise<NextResponse> {
  try {
    const map = await getVersionHasClassSchemaMap(versionIds, tenantId);
    return NextResponse.json({ success: true, map });
  } catch (error) {
    console.error('Error fetching has-class-schema:', error);
    const message = error instanceof Error ? error.message : 'Internal server error';
    return NextResponse.json({ success: false, error: message }, { status: 500 });
  }
}

/**
 * GET /api/database/versions/has-class-schema?versionIds=id1,id2,id3
 * Returns { success: true, map: { [versionId]: boolean } } for each version (true if has class_schema rows).
 *
 * Kept for short lists. A project's whole revision list goes through POST: a few hundred ids
 * in one query string exceed the header limits (#7859).
 */
export async function GET(request: NextRequest) {
  try {
    const tenant = await sessionTenant();
    if ('refusal' in tenant) return tenant.refusal;
    const { searchParams } = new URL(request.url);
    const versionIdsParam = searchParams.get('versionIds');
    const versionIds = versionIdsParam ? versionIdsParam.split(',').map((s) => s.trim()).filter(Boolean) : [];
    return await answer(versionIds, tenant.tenantId);
  } catch (error) {
    console.error('Error fetching has-class-schema:', error);
    const message = error instanceof Error ? error.message : 'Internal server error';
    return NextResponse.json({ success: false, error: message }, { status: 500 });
  }
}

/**
 * POST /api/database/versions/has-class-schema with `{ "versionIds": ["id1", "id2"] }`.
 *
 * The same read as GET, with the ids in the body so their number is not bounded by the URL
 * (#7859). The tenant comes from the session, never from the body. An id that is not a UUID
 * cannot name a revision, so it answers `false` without reaching the `::uuid[]` cast.
 *
 * @returns `{ success: true, map: { [versionId]: boolean } }`; 400 when `versionIds` is not an
 *   array of strings; 401 signed out; 500 when the read throws.
 */
export async function POST(request: NextRequest) {
  try {
    const tenant = await sessionTenant();
    if ('refusal' in tenant) return tenant.refusal;
    const body = (await request.json().catch(() => null)) as { versionIds?: unknown } | null;
    const raw = body?.versionIds;
    if (!Array.isArray(raw) || raw.some((id) => typeof id !== 'string')) {
      return NextResponse.json(
        { success: false, error: 'versionIds must be an array of revision ids' },
        { status: 400 }
      );
    }
    const asked = [...new Set((raw as string[]).map((id) => id.trim()).filter(Boolean))];
    const response = await answer(asked.filter(isUuid), tenant.tenantId);
    if (response.status !== 200) return response;
    const { map } = (await response.json()) as { map: Record<string, boolean> };
    for (const id of asked) if (!(id in map)) map[id] = false;
    return NextResponse.json({ success: true, map });
  } catch (error) {
    console.error('Error fetching has-class-schema:', error);
    const message = error instanceof Error ? error.message : 'Internal server error';
    return NextResponse.json({ success: false, error: message }, { status: 500 });
  }
}
