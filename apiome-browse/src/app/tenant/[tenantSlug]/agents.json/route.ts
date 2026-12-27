/**
 * `GET /tenant/{tenantSlug}/agents.json` — the tenant's agents.json over its published, public artifacts
 * (MFX-32.3, #4297). Built by the REST API; see `lib/agentic/siteManifest.ts`.
 */

import { serveSiteManifest } from '../../../../../lib/agentic/siteManifest';
import { siteRoot } from '../../../../../lib/publicUrl';
import { serverRestBase } from '../../../../../lib/rest/restFetch';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function GET(
  request: Request,
  { params }: { params: Promise<{ tenantSlug: string }> }
): Promise<Response> {
  const { tenantSlug } = await params;
  return serveSiteManifest('agents.json', tenantSlug, siteRoot(request), {
    restApiBaseUrl: serverRestBase(),
  });
}
