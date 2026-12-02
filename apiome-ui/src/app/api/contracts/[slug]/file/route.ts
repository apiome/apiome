/**
 * A contract as a file — SCT-6.3 (#7405).
 *
 * - `GET ?format=yaml|json|zip` downloads the contract (`<slug>.contract.yaml` by default) — the
 *   list's **Download files**.
 * - `PUT` imports a contract file or a zip of one (the body as it is, streamed to REST).
 *   `?dry_run=1` saves nothing and answers what the import would do (REST's
 *   `ContractFilePlanOut`); `?message=` is the revision's message; `?ifMatch=` the revision hash the
 *   dry run read, so a contract changed in between is refused (412) rather than overwritten.
 *
 * Anything else is a 400 naming it. Runs as the signed-in user: tenancy, `contracts:view` and
 * `contracts:edit` are REST's.
 */

import { NextRequest } from 'next/server';
import { contractPath, isContractSlug } from '@lib/contracts-proxy';
import { pickImportQuery } from '@lib/contracts-list';
import { contractsError, forwardFileDownload, forwardFileUpload } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ slug: string }> };

/** The formats REST exports. */
const FORMATS = ['yaml', 'json', 'zip'];

export async function GET(request: NextRequest, context: Context) {
  const { slug } = await context.params;
  if (!isContractSlug(slug)) return contractsError(400, 'That is not a contract handle.');
  const search = request.nextUrl.searchParams;
  const extra = [...search.keys()].find((key) => key !== 'format');
  if (extra) return contractsError(400, `${extra} is not a parameter of a download.`);
  const format = search.get('format') ?? 'yaml';
  if (!FORMATS.includes(format)) return contractsError(400, `format must be one of ${FORMATS.join(', ')}.`);
  return forwardFileDownload(contractPath(slug, `/file?format=${format}`));
}

export async function PUT(request: NextRequest, context: Context) {
  const { slug } = await context.params;
  if (!isContractSlug(slug)) return contractsError(400, 'That is not a contract handle.');
  const picked = pickImportQuery(request.nextUrl.searchParams);
  if (!picked.ok) return contractsError(400, picked.error);
  const { query, ifMatch } = picked.value;
  return forwardFileUpload(
    contractPath(slug, `/file${query ? `?${query}` : ''}`),
    request.body,
    request.headers.get('content-type'),
    ifMatch,
  );
}
