/**
 * GET /api/projects/[projectId]/versions/[versionId]/contract-tests-publish-gate
 * Proxies to REST GET /v1/versions/{tenantSlug}/{projectId}/{versionId}/contract-tests-publish-gate
 *
 * Preflights the SCT-7.1 (#7412) Contracts gate for the publish dialog: which saved contracts this
 * version would break, and whether the workspace's policy warns or blocks. REST queues a run of each
 * bound contract that has none for the draft (idempotent). The `versions:view` and `contracts:view`
 * permissions are REST's.
 */
import { NextRequest, NextResponse } from 'next/server';
import { REST_API_BASE_URL } from '@lib/rest-auth';
import { forwardConnectorRequest, resolveConnectorTenant } from '@lib/connectors-proxy';

export const dynamic = 'force-dynamic';

/** A project or revision id: a UUID, as every catalog row uses. */
const ID = /^[0-9a-fA-F-]{36}$/;

export async function GET(
  _request: NextRequest,
  { params }: { params: Promise<{ projectId: string; versionId: string }> }
) {
  const { projectId, versionId } = await params;
  if (!ID.test(projectId) || !ID.test(versionId)) {
    return NextResponse.json({ success: false, error: 'Invalid project or version id' }, { status: 400 });
  }
  const resolved = await resolveConnectorTenant();
  if ('error' in resolved) return resolved.error;
  return forwardConnectorRequest(
    `${REST_API_BASE_URL}/versions/${encodeURIComponent(resolved.slug)}/${projectId}/${versionId}/contract-tests-publish-gate`,
    { method: 'GET', user: resolved.user }
  );
}
