/**
 * An agreement's negotiation comments — CAG-1.4 (#6978).
 *
 * - `GET` lists them, oldest first: `?term_id=` for one clause, `?limit=` and `?cursor=` to page.
 * - `POST { body, term_id?, parent_id? }` comments on a clause (`term_id`) or the agreement, or
 *   answers the comment that opened a thread (`parent_id`).
 *
 * An id, query or body that is not one is a 400 without calling REST. Runs as the signed-in user:
 * tenancy, `agreements:view` / `agreements:edit` and "only an agreement in review" are REST's.
 */

import { NextRequest } from 'next/server';
import { pickCommentBody, pickCommentsQuery } from '@lib/agreement-negotiation';
import { isAgreementId } from '@lib/agreements';
import { createComment, listComments } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function GET(request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  const picked = pickCommentsQuery(request.nextUrl.searchParams);
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => listComments(call, id, picked.query));
}

export async function POST(request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  const picked = pickCommentBody(await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => createComment(call, id, picked.body));
}
