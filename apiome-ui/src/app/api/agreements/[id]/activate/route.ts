/**
 * Activate an agreement in review — CAG-1.4 (#6978).
 *
 * `POST` (optionally `{ reason }`) moves the agreement in review → active. REST refuses with 409 `approvals_incomplete` and the `missing` parties
 * until every provider and consumer has approved the current version.
 * An id or body that is not one is a 400 without calling REST. Runs as the signed-in user: tenancy
 * and `agreements:edit` are REST's.
 */

import { NextRequest } from 'next/server';
import { pickTransitionBody } from '@lib/agreement-negotiation';
import { isAgreementId } from '@lib/agreements';
import { moveAgreement } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function POST(request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  const text = await request.text();
  let raw: unknown = null;
  if (text.trim()) {
    try {
      raw = JSON.parse(text);
    } catch {
      return contractsError(400, 'Send a JSON object.');
    }
  }
  const picked = pickTransitionBody(raw);
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => moveAgreement(call, id, 'activate', picked.body));
}
