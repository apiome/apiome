/**
 * A contract's cases — SCT-3.6 (#7390), SCT-6.4 (#7406).
 *
 * `GET` lists every case in order (at most 500) with the latest revision, whose `content_hash` a
 * case write sends back as `ifMatch`. Tenancy and `contracts:view` are REST's.
 *
 * `POST` takes `{ cases, message?, ifMatch?, mode? }`: the explicit save after a review of candidate
 * cases. `ifMatch` is the revision hash the review was made against, sent to REST as `If-Match`, so
 * a contract someone else changed in between answers 412 instead of being overwritten. `mode:
 * "consumer"` first sets the contract's reading to consumer (cases trimmed to the fields a consumer
 * read only hold under that reading). Any other field is a 400 naming it without calling REST.
 * Everything runs as the signed-in user: tenancy and `contracts:edit` are REST's.
 */

import { NextRequest } from 'next/server';
import { readContractPart } from '@lib/contracts-detail-proxy';
import { isContractSlug, pickSaveRequest, saveCases } from '@lib/contracts-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

export async function GET(_request: NextRequest, context: { params: Promise<{ slug: string }> }) {
  const { slug } = await context.params;
  if (!isContractSlug(slug)) return contractsError(400, 'That is not a contract handle.');
  return answerWithContractsCall((call) => readContractPart(call, slug, '/cases'));
}

export async function POST(request: NextRequest, context: { params: Promise<{ slug: string }> }) {
  const { slug } = await context.params;
  if (!isContractSlug(slug)) return contractsError(400, 'That is not a contract handle.');
  const picked = pickSaveRequest(await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => saveCases(call, slug, picked.request));
}
