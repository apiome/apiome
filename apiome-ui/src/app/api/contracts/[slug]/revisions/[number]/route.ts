/**
 * One revision of a contract, with its cases exactly as they were saved — SCT-6.4 (#7406).
 *
 * `GET` proxies `GET /v1/tenants/{slug}/contracts/{contract}/revisions/{number}`: the Revisions
 * tab reads two of them to show what changed. Runs as the signed-in user: tenancy and
 * `contracts:view` are REST's.
 */

import { NextRequest } from 'next/server';
import { isSequenceNumber } from '@lib/contracts-detail';
import { readContractPart } from '@lib/contracts-detail-proxy';
import { isContractSlug } from '@lib/contracts-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

export async function GET(_request: NextRequest, context: { params: Promise<{ slug: string; number: string }> }) {
  const { slug, number } = await context.params;
  if (!isContractSlug(slug)) return contractsError(400, 'That is not a contract handle.');
  if (!isSequenceNumber(number)) return contractsError(400, 'That is not a revision number.');
  return answerWithContractsCall((call) => readContractPart(call, slug, `/revisions/${number}`));
}
