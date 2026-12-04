/**
 * The workspace's agreements — CAG-1.2 (#6976).
 *
 * `GET` lists them (`status`, `cursor`, `limit`); anything else in the query is a 400 naming it,
 * without calling REST. Runs as the signed-in user: tenancy and `agreements:view` are REST's.
 */

import { NextRequest } from 'next/server';
import { listAgreements, pickListQuery } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  const picked = pickListQuery(request.nextUrl.searchParams);
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => listAgreements(call, picked.query));
}
