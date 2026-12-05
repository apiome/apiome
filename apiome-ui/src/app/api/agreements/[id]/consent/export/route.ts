/**
 * Download an agreement's consent audit trail — CAG-2.2 (#6982).
 *
 * `GET ?format=csv|json` (CSV when left out) passes REST's export through as a download with REST's
 * `Content-Disposition` (`agreement-<id>-consent.csv` / `.json`). An id or format that is not one is
 * a 400 without calling REST. Runs as the signed-in user: tenancy and `agreements:view` are REST's.
 */

import { NextRequest } from 'next/server';
import { isAgreementId } from '@lib/agreements';
import { contractsError, forwardFileDownload } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function GET(request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  const format = request.nextUrl.searchParams.get('format') ?? 'csv';
  if (format !== 'csv' && format !== 'json') return contractsError(400, 'format is csv or json.');
  return forwardFileDownload(
    `agreements/${encodeURIComponent(id)}/consent/export?format=${format}`,
    {
      filename: `agreement-consent.${format}`,
      accept: format === 'csv' ? 'text/csv' : 'application/json',
    },
  );
}
