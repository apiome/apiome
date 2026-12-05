/**
 * An agreement's data recall notices — CAG-2.5 (#6985), Consent Revocation & Data Recall.
 *
 * `GET` lists the notices consent revocations sent, newest first (`state` — `open` by default,
 * `overdue`, `completed` or `all` — `limit` and `cursor` pass through, checked). A query or id that
 * is not one is a 400 without calling REST. Runs as the signed-in user: tenancy and
 * `agreements:view` are REST's.
 */

import { NextRequest } from 'next/server';
import { pickRecallListQuery } from '@lib/agreement-recall';
import { isAgreementId } from '@lib/agreements';
import { listRecallNotices } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function GET(request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  const picked = pickRecallListQuery(request.nextUrl.searchParams);
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => listRecallNotices(call, id, picked.query));
}
