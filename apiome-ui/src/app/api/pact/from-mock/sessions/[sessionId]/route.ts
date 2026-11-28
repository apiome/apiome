/**
 * **Start clean** on Generate a pact from a mock — PFX-9.3 (#7321).
 *
 * `DELETE` proxies `DELETE /v1/tenants/{slug}/pact-captures/sessions/{id}`: the session and every
 * call in it go, so the next tagged call starts a new one. An id that is not a UUID is a 404 without
 * calling REST. Permissions (`pacts:delete`), tenant scoping and the audit entry are REST's.
 */

import { NextRequest } from 'next/server';
import { CAPTURE_SESSIONS_PROXY_PATH, isSessionId } from '@lib/pact-from-mock';
import { forwardPactWrite, pactError } from '@lib/pact-proxy';

export const dynamic = 'force-dynamic';

export async function DELETE(
  _request: NextRequest,
  { params }: { params: Promise<{ sessionId: string }> },
) {
  const { sessionId } = await params;
  if (!isSessionId(sessionId)) return pactError(404, 'No such capture session.');
  return forwardPactWrite(`${CAPTURE_SESSIONS_PROXY_PATH}/${sessionId}`, 'DELETE');
}
