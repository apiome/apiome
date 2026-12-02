/**
 * Check a payload — SCT-6.2 (#7404).
 *
 * `POST /api/contracts/check` proxies `POST /v1/tenants/{slug}/contracts/check` (SCT-2.5): a spec
 * reference, the exchanges (a document, or raw text with its source), the strictness, the reading
 * and this check's ignore rules. apiome-rest answers the report (`apiome.contract.check-report/v1`)
 * and stores nothing.
 *
 * The body is handed to REST as a stream, so a HAR capture of megabytes is never held whole in this
 * process — which also means the body is not read here: REST refuses an unknown field (its model
 * forbids extras), an unreadable input, a body over its limit (`413`) and a workspace over its check
 * budget (`429`), and each refusal comes back as `{ success: false, error, code? }` with REST's
 * status. Everything runs as the signed-in user: tenancy and `versions:view` are REST's.
 */

import { NextRequest } from 'next/server';
import { contractsError, forwardSeedRequest } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

export async function POST(request: NextRequest) {
  const contentType = request.headers.get('content-type') ?? '';
  if (!/^application\/json\b/i.test(contentType)) return contractsError(415, 'Send the check as application/json.');
  if (!request.body) return contractsError(400, 'The check has no body.');
  return forwardSeedRequest('contracts/check', request.body);
}
