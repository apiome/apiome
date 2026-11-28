/**
 * **Discard** a pact held for review — PFX-9.6 (#7324).
 *
 * `POST { note? }` proxies `POST /v1/tenants/{slug}/pact-recording/held/{id}/discard`: the pact is
 * kept, marked discarded, with the note. An id that is not a UUID is a 404, and an unknown field or
 * an oversized note a 400 naming it, without calling REST. Permissions (`pacts:edit`), tenant
 * scoping and the audit entry are REST's.
 */

import { NextRequest } from 'next/server';
import { HELD_PROXY_PATH, isHeldId, pickDiscardBody } from '@lib/pact-recording';
import { forwardPactWrite, pactError } from '@lib/pact-proxy';

export const dynamic = 'force-dynamic';

export async function POST(
  request: NextRequest,
  { params }: { params: Promise<{ heldId: string }> },
) {
  const { heldId } = await params;
  if (!isHeldId(heldId)) return pactError(404, 'No such held pact.');
  const text = await request.text().catch(() => '');
  let raw: unknown = null;
  if (text.trim()) {
    try {
      raw = JSON.parse(text);
    } catch {
      return pactError(400, 'The body must be JSON.');
    }
  }
  const picked = pickDiscardBody(raw);
  if (!picked.ok) return pactError(400, picked.error);
  return forwardPactWrite(`${HELD_PROXY_PATH}/${heldId}/discard`, 'POST', picked.value);
}
