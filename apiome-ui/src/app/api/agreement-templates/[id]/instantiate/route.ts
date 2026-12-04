/**
 * Create a draft agreement from a template — CAG-1.3 (#6977).
 *
 * `POST { variables?, title?, effective_start?, effective_end? }` answers the new draft. A
 * template with placeholders left unfilled is REST's 422, with their `names`. An id or body that is
 * not one is a 400 without calling REST. Runs as the signed-in user: tenancy and
 * `agreements:create` are REST's.
 */

import { NextRequest } from 'next/server';
import { isTemplateId, pickInstantiateBody } from '@lib/agreement-templates';
import { instantiateTemplate } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function POST(request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isTemplateId(id)) return contractsError(400, 'That is not a template id.');
  const picked = pickInstantiateBody(await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => instantiateTemplate(call, id, picked.body));
}
