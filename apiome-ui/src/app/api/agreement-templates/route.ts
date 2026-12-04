/**
 * The workspace's agreement templates — CAG-1.3 (#6977), the Contract Template Library.
 *
 * - `GET` lists them: the built-ins first, then the workspace's own.
 * - `POST` saves an agreement as a custom template (**Save as template**):
 *   `{ name, category?, summary?, source_agreement_id, replace_party_names? }`.
 *
 * A body that is not one is a 400 without calling REST. Runs as the signed-in user: tenancy,
 * `agreements:view` and `agreements:create` are REST's, as are the name and limit checks.
 */

import { NextRequest } from 'next/server';
import { pickTemplateCreateBody } from '@lib/agreement-templates';
import { createTemplate, listTemplates } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

export async function GET() {
  return answerWithContractsCall((call) => listTemplates(call));
}

export async function POST(request: NextRequest) {
  const picked = pickTemplateCreateBody(await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => createTemplate(call, picked.body));
}
