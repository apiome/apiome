/**
 * One pact held for review, with the document approving it publishes — PFX-9.6 (#7324).
 *
 * `GET` proxies `GET /v1/tenants/{slug}/pact-recording/held/{id}`. An id that is not a UUID is a 404
 * without calling REST. Permissions (`pacts:view`) and tenant scoping are REST's.
 */

import { NextRequest } from 'next/server';
import { HELD_PROXY_PATH, isHeldId } from '@lib/pact-recording';
import { forwardPactRead, pactError } from '@lib/pact-proxy';

export const dynamic = 'force-dynamic';

export async function GET(
  _request: NextRequest,
  { params }: { params: Promise<{ heldId: string }> },
) {
  const { heldId } = await params;
  if (!isHeldId(heldId)) return pactError(404, 'No such held pact.');
  return forwardPactRead(`${HELD_PROXY_PATH}/${heldId}`);
}
