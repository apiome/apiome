/**
 * Confirm the deletion of recalled data — CAG-2.5 (#6985).
 *
 * `POST { party, note?, evidence_url? }` records that a consumer party deleted or returned the data a
 * revoked consent grant covered (and acknowledges the recall if nobody had). A body or id that is
 * not one is a 400 without calling REST. Runs as the signed-in user: tenancy, `agreements:edit`, the
 * party being a consumer of the agreement (`422 unknown_consumer_party`) and the step being open
 * (`409 recall_already_completed`) are REST's.
 */

import { NextRequest } from 'next/server';
import { isConsentGrantId } from '@lib/agreement-consent';
import { pickRecallStep } from '@lib/agreement-recall';
import { isAgreementId } from '@lib/agreements';
import { confirmRecallDeletion } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string; grantId: string }> };

export async function POST(request: NextRequest, context: Context) {
  const { id, grantId } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  if (!isConsentGrantId(grantId)) return contractsError(400, 'That is not a consent grant id.');
  const picked = pickRecallStep('confirm', await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => confirmRecallDeletion(call, id, grantId, picked.body));
}
