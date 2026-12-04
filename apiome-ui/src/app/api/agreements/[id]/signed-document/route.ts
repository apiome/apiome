/**
 * Download an agreement's signed PDF — CAG-1.5 (#6979).
 *
 * `GET` passes the stored PDF through with REST's `Content-Disposition`
 * (`<title>-v<n>-signed.pdf`). An agreement that signatures have not activated has none: REST's 404
 * comes back as `{ success: false, error, code: 'signed_document_not_found' }`. An id that is not
 * one is a 400 without calling REST. Runs as the signed-in user: tenancy and `agreements:view` are
 * REST's.
 */

import { isAgreementId } from '@lib/agreements';
import { contractsError, forwardFileDownload } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function GET(_request: Request, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  return forwardFileDownload(`agreements/${encodeURIComponent(id)}/signed-document`, {
    filename: 'agreement-signed.pdf',
  });
}
