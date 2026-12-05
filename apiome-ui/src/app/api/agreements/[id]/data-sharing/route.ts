/**
 * An agreement's data sharing — CAG-2.1 (#6981), Schema-Based Data Sharing.
 *
 * - `GET` reads the definition: the shared schema classes, each with its included properties,
 *   access level, handling requirements and every property its schema declares.
 * - `PUT` saves it: `{ elements, version }` — the whole definition in order, and the version the
 *   tab read (sent to REST as `If-Match`, so a save over someone else's edit is a 412, not an
 *   overwrite). An empty list removes the definition. Every change writes the agreement's next
 *   version.
 *
 * A body or id that is not one is a 400 without calling REST. Runs as the signed-in user: tenancy,
 * `agreements:view` and `agreements:edit` are REST's, as is the check that each class schema is a
 * captured schema of the workspace and each property one it declares.
 */

import { NextRequest } from 'next/server';
import { pickDataSharingSave } from '@lib/agreement-data-sharing';
import { isAgreementId } from '@lib/agreements';
import { readDataSharing, saveDataSharing } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function GET(_request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  return answerWithContractsCall((call) => readDataSharing(call, id));
}

export async function PUT(request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  const picked = pickDataSharingSave(await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) =>
    saveDataSharing(
      call,
      id,
      picked.elements as unknown as Record<string, unknown>[],
      picked.version,
    ),
  );
}
