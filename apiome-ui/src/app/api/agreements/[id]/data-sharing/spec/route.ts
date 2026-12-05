/**
 * Download an agreement's data-sharing spec — CAG-2.1 (#6981).
 *
 * `GET` passes REST's machine-readable spec (`format: apiome.agreement-data-sharing/v1`) through
 * as a JSON download with REST's `Content-Disposition` (`agreement-<id>-data-sharing.json`). An id
 * that is not one is a 400 without calling REST. Runs as the signed-in user: tenancy and
 * `agreements:view` are REST's.
 */

import { isAgreementId } from '@lib/agreements';
import { contractsError, forwardFileDownload } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function GET(_request: Request, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  return forwardFileDownload(`agreements/${encodeURIComponent(id)}/data-sharing/spec`, {
    filename: 'agreement-data-sharing.json',
    accept: 'application/json',
  });
}
