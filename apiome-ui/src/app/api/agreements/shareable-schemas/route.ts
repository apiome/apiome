/**
 * The schemas an agreement can share — CAG-2.1 (#6981), the data-sharing schema picker.
 *
 * `GET` lists the frozen class schemas of the workspace's published or frozen project versions with
 * their properties, by project, version and class: `q` (text in the class name, project slug or
 * project name), `project` (a project slug), `cursor` and `limit`. Any other parameter is a 400
 * without calling REST. Runs as the signed-in user: tenancy and `agreements:view` are REST's.
 */

import { NextRequest } from 'next/server';
import { pickShareableQuery } from '@lib/agreement-data-sharing';
import { listShareableSchemas } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  const picked = pickShareableQuery(request.nextUrl.searchParams);
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => listShareableSchemas(call, picked.query));
}
