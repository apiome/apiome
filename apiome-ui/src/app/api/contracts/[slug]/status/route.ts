/**
 * A contract's latest verdict per version its policy covers — SCT-6.4 (#7406).
 *
 * `GET` proxies `GET /v1/tenants/{slug}/contracts/{contract}/status`: the tiles under the contract's
 * header. Takes no parameters. Runs as the signed-in user: tenancy and `contracts:view` are REST's.
 */

import { NextRequest } from 'next/server';
import { readContractPart } from '@lib/contracts-detail-proxy';
import { isContractSlug } from '@lib/contracts-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest, context: { params: Promise<{ slug: string }> }) {
  const { slug } = await context.params;
  if (!isContractSlug(slug)) return contractsError(400, 'That is not a contract handle.');
  const extra = [...request.nextUrl.searchParams.keys()][0];
  if (extra) return contractsError(400, `${extra} is not a parameter of this request.`);
  return answerWithContractsCall((call) => readContractPart(call, slug, '/status'));
}
