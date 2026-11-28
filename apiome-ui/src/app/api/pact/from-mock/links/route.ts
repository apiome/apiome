/**
 * A private capture URL, for a consumer that cannot add a header — PFX-9.3 (#7321).
 *
 * `POST { project, version, consumer, consumer_version }` proxies
 * `POST /v1/tenants/{slug}/pact-captures/links`. The token in the answer's `url` is shown once; only
 * its digest is stored. The URL's host is rewritten to the mock address this deployment's pages
 * show (`APIOME_MOCK_PUBLIC_BASE_URL`), as every other mock URL in the Control Panel is. An unknown
 * or mistyped field is a 400 naming it, without calling REST. Permissions (`pacts:create`), tenant
 * scoping and the audit entry are REST's.
 */

import { NextRequest } from 'next/server';
import { rewriteMockUrlHost } from '@lib/mock/mockUrl';
import { CAPTURE_LINKS_PROXY_PATH, pickLinkBody } from '@lib/pact-from-mock';
import { PACT_UNAVAILABLE, answerWithRestCall, pactError } from '@lib/pact-proxy';
import { restErrorMessage } from '@lib/rest-error-message';

export const dynamic = 'force-dynamic';

export async function POST(request: NextRequest) {
  const picked = pickLinkBody(await request.json().catch(() => null));
  if (!picked.ok) return pactError(400, picked.error);
  return answerWithRestCall(async (call) => {
    const answer = await call('POST', CAPTURE_LINKS_PROXY_PATH, picked.value);
    if (!answer) return { status: 503, body: { success: false, error: PACT_UNAVAILABLE } };
    if (answer.status >= 400)
      return {
        status: answer.status,
        body: { success: false, error: restErrorMessage(answer.body) },
      };
    const body = (answer.body ?? {}) as Record<string, unknown>;
    const url = typeof body.url === 'string' ? rewriteMockUrlHost(body.url) : null;
    return { status: 201, body: { ...body, url } };
  });
}
