/**
 * Download one run's report — SCT-6.5 (#7407): the run page's **Download** menu.
 *
 * `GET ?format=junit|json|markdown` asks `GET /v1/tenants/{slug}/contracts/{contract}/runs/{number}`
 * with the format's `Accept` header and streams the answer back as a file
 * (`<contract>-run-<number>.<ext>`). A run still checking is REST's 409. Runs as the signed-in user:
 * tenancy and `contracts:view` are REST's.
 */

import { NextRequest } from 'next/server';
import { isSequenceNumber } from '@lib/contracts-detail';
import { contractPath, isContractSlug } from '@lib/contracts-proxy';
import { contractsError, forwardFileDownload } from '@lib/contracts-rest';
import { pickDownloadFormat } from '@lib/contracts-runs';

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest, context: { params: Promise<{ slug: string; number: string }> }) {
  const { slug, number } = await context.params;
  if (!isContractSlug(slug)) return contractsError(400, 'That is not a contract handle.');
  if (!isSequenceNumber(number)) return contractsError(400, 'That is not a run number.');
  const picked = pickDownloadFormat(request.nextUrl.searchParams);
  if (!picked.ok) return contractsError(400, picked.error);
  return forwardFileDownload(contractPath(slug, `/runs/${number}`), {
    accept: picked.value.accept,
    filename: `${slug}-run-${number}.${picked.value.extension}`,
  });
}
