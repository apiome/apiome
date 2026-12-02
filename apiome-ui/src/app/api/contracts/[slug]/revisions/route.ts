/**
 * A contract's revisions, newest first — SCT-6.4 (#7406).
 *
 * `GET ?limit=&before=` proxies `GET /v1/tenants/{slug}/contracts/{contract}/revisions` (pages of at
 * most 200; `before` is the previous page's `next_before`). Anything else is a 400 naming it. Runs
 * as the signed-in user: tenancy and `contracts:view` are REST's.
 */

import { NextRequest } from 'next/server';
import { pickPageQuery } from '@lib/contracts-detail';
import { readContractPart } from '@lib/contracts-detail-proxy';
import { isContractSlug } from '@lib/contracts-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

/** The largest page of revisions REST gives. */
const MAX_PAGE = 200;

export async function GET(request: NextRequest, context: { params: Promise<{ slug: string }> }) {
  const { slug } = await context.params;
  if (!isContractSlug(slug)) return contractsError(400, 'That is not a contract handle.');
  const picked = pickPageQuery(request.nextUrl.searchParams, MAX_PAGE);
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => readContractPart(call, slug, `/revisions${picked.value ? `?${picked.value}` : ''}`));
}
