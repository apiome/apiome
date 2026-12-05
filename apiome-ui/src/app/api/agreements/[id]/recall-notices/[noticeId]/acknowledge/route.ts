/**
 * Acknowledge a data recall notice — CAG-2.5 (#6985).
 *
 * `POST { party, note? }` records that a consumer party received the recall. A body or id that is
 * not one is a 400 without calling REST. Runs as the signed-in user: tenancy, `agreements:edit`, the
 * party being a consumer of the agreement (`422 unknown_consumer_party`) and the step being open
 * (`409 recall_already_acknowledged`) are REST's.
 */

import { NextRequest } from 'next/server';
import { isRecallNoticeId, pickRecallStep } from '@lib/agreement-recall';
import { isAgreementId } from '@lib/agreements';
import { acknowledgeRecall } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string; noticeId: string }> };

export async function POST(request: NextRequest, context: Context) {
  const { id, noticeId } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  if (!isRecallNoticeId(noticeId)) return contractsError(400, 'That is not a recall notice id.');
  const picked = pickRecallStep('acknowledge', await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => acknowledgeRecall(call, id, noticeId, picked.body));
}
