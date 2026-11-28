/**
 * Save a pact stub — **Serve pacts as a mock** (PFX-9.7, #7325).
 *
 * `PUT { sources, fallback, fallback_mock? }` proxies `PUT /v1/tenants/{slug}/pact-stubs/{provider}/{name}`:
 * the hosted mock then answers `…/~pacts/{provider}/{name}/…` with what the chosen pacts promise. A
 * bad provider or name, an unknown field, or an unknown source or fallback is a 400 naming it,
 * without calling REST. Permissions (`pacts:create`), tenant scoping and the audit entry are REST's.
 */

import { NextRequest } from 'next/server';
import { pickStubBody, stubRestPath } from '@lib/pact-stub';
import { forwardPactWrite, pactError } from '@lib/pact-proxy';

export const dynamic = 'force-dynamic';

export async function PUT(
  request: NextRequest,
  { params }: { params: Promise<{ provider: string; name: string }> },
) {
  const { provider, name } = await params;
  const path = stubRestPath(provider, name);
  if (!path.ok) return pactError(400, path.error);
  const picked = pickStubBody(await request.json().catch(() => null));
  if (!picked.ok) return pactError(400, picked.error);
  return forwardPactWrite(path.value, 'PUT', picked.value);
}
