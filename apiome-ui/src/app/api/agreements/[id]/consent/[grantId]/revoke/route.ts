/**
 * Revoke a consent grant — CAG-2.2 (#6982), with the recall cascade of CAG-2.5 (#6985).
 *
 * `POST { reason, recall_deadline_days? }` appends a `revoked` entry to the grant's log and sends a
 * data recall notice to the consumer parties (deadline 30 days unless the body says otherwise). A
 * body or id that is not one is a 400 without calling REST. Runs as the signed-in user: tenancy,
 * `agreements:edit` and the check that the grant is still active (`409 consent_not_active`) are
 * REST's.
 */

import { NextRequest } from 'next/server';
import { isConsentGrantId } from '@lib/agreement-consent';
import { pickRevocation } from '@lib/agreement-recall';
import { isAgreementId } from '@lib/agreements';
import { revokeConsent } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string; grantId: string }> };

export async function POST(request: NextRequest, context: Context) {
  const { id, grantId } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  if (!isConsentGrantId(grantId)) return contractsError(400, 'That is not a consent grant id.');
  const picked = pickRevocation(await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => revokeConsent(call, id, grantId, picked.body));
}
