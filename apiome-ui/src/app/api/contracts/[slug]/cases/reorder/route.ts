/**
 * Reorder a contract's cases — SCT-6.4 (#7406).
 *
 * `POST` takes `{ order, message?, ifMatch? }`: every case id of the contract, once each, in the new
 * order, and the revision hash the cases were read at (REST's `If-Match`; 412 when they changed in
 * between). Anything else is a 400 naming it. Runs as the signed-in user: tenancy and
 * `contracts:edit` are REST's.
 */

import { NextRequest } from 'next/server';
import { pickReorderBody } from '@lib/contracts-detail';
import { reorderCases } from '@lib/contracts-detail-proxy';
import { isContractSlug } from '@lib/contracts-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

export async function POST(request: NextRequest, context: { params: Promise<{ slug: string }> }) {
  const { slug } = await context.params;
  if (!isContractSlug(slug)) return contractsError(400, 'That is not a contract handle.');
  const picked = pickReorderBody(await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => reorderCases(call, slug, picked.value));
}
