/**
 * **Publish** a pact held for review — PFX-9.6 (#7324).
 *
 * `POST` (no body) proxies `POST /v1/tenants/{slug}/pact-recording/held/{id}/approve`: REST publishes
 * exactly the held document for the consumer version it was recorded for; a refused publish leaves
 * it held. An id that is not a UUID is a 404 without calling REST. Permissions (`pacts:create`),
 * tenant scoping and the audit entry are REST's.
 */

import { NextRequest } from 'next/server';
import { HELD_PROXY_PATH, isHeldId } from '@lib/pact-recording';
import { forwardPactWrite, pactError } from '@lib/pact-proxy';

export const dynamic = 'force-dynamic';

export async function POST(
  _request: NextRequest,
  { params }: { params: Promise<{ heldId: string }> },
) {
  const { heldId } = await params;
  if (!isHeldId(heldId)) return pactError(404, 'No such held pact.');
  return forwardPactWrite(`${HELD_PROXY_PATH}/${heldId}/approve`, 'POST');
}
