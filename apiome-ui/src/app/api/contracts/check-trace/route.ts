/**
 * Check a workflow trace — SCT-6.6 (#7408).
 *
 * `POST /api/contracts/check-trace` proxies `POST /v1/tenants/{slug}/contracts/check-trace` (SCT-4.3):
 * the version that stores the workflow, its id, the trace (a document, or text as `input`) and,
 * when needed, the API version. apiome-rest answers the report (`apiome.contract.trace-report/v1`) and
 * stores nothing.
 *
 * As in `/api/contracts/check`, the body is streamed and not read here: REST refuses an unknown
 * field, an unreadable trace, a body over its limit (`413`) and a spent check budget (`429`), and each
 * refusal comes back as `{ success: false, error, code? }`. Tenancy and `versions:view` are REST's.
 */

import { NextRequest } from 'next/server';
import { contractsError, forwardSeedRequest } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

export async function POST(request: NextRequest) {
  const contentType = request.headers.get('content-type') ?? '';
  if (!/^application\/json\b/i.test(contentType)) return contractsError(415, 'Send the trace check as application/json.');
  if (!request.body) return contractsError(400, 'The trace check has no body.');
  return forwardSeedRequest('contracts/check-trace', request.body);
}
