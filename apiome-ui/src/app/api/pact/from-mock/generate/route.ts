/**
 * Generate a pact from a capture session — PFX-9.3 (#7321) — or from past traffic or mock
 * scenarios — PFX-9.5 (#7323).
 *
 * `POST { session | traffic | scenarios, provider?, matching?, fields?, overrides?, leave_out? }` proxies
 * `POST /v1/tenants/{slug}/pact-broker/pacts/generate` (PFX-9.2) as the signed-in user. It writes
 * nothing: the answer is the Pact v4 document and the report of how it was derived. An unknown or
 * mistyped field is a 400 naming it, without calling REST.
 *
 * A refusal keeps REST's status and message, and its `code` — the page tells an expired session
 * (`capture-session-not-found`) from a provider it must be told (`pact-generate-provider-unknown`).
 * Permissions (`pacts:view`, `versions:view`), tenant scoping and the per-workspace budget are REST's.
 */

import { NextRequest } from 'next/server';
import { GENERATE_PROXY_PATH, pickGenerateBody } from '@lib/pact-from-mock';
import { PACT_UNAVAILABLE, answerWithRestCall, pactError } from '@lib/pact-proxy';
import { restErrorCode, restErrorMessage } from '@lib/rest-error-message';

export const dynamic = 'force-dynamic';

export async function POST(request: NextRequest) {
  const picked = pickGenerateBody(await request.json().catch(() => null));
  if (!picked.ok) return pactError(400, picked.error);
  return answerWithRestCall(async (call) => {
    const answer = await call('POST', GENERATE_PROXY_PATH, picked.value);
    if (!answer) return { status: 503, body: { success: false, error: PACT_UNAVAILABLE } };
    if (answer.status < 400)
      return { status: 200, body: (answer.body ?? {}) as Record<string, unknown> };
    const detail = (answer.body as { detail?: unknown } | null)?.detail;
    return {
      status: answer.status,
      body: { success: false, error: restErrorMessage(answer.body), code: restErrorCode(detail) },
    };
  });
}
