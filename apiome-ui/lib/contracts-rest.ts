/**
 * Calls from the Contracts BFF routes to apiome-rest, as the signed-in user — SCT-3.6 (#7390).
 *
 * The server half of {@link import('./contracts-proxy')}: it resolves the caller's tenant, signs the
 * call, and passes REST's answer through. {@link forwardSeedRequest} hands the request body to REST
 * as a stream, so a HAR file of tens of megabytes is never held whole in this process.
 */

import { NextResponse } from 'next/server';
import { resolveConnectorTenant, tenantUrl } from '@lib/connectors-proxy';
import { createRestAuthHeaders } from '@lib/rest-auth';
import { CONTRACTS_UNAVAILABLE, refusal, type ProxyAnswer, type RestCall } from '@lib/contracts-proxy';

/**
 * An error answer of a Contracts BFF route.
 *
 * @param status - The HTTP status.
 * @param error - The message.
 * @returns `{ success: false, error }`.
 */
export function contractsError(status: number, error: string): NextResponse {
  return NextResponse.json({ success: false, error }, { status });
}

/**
 * Run a handler with a {@link RestCall} bound to the signed-in user's tenant.
 *
 * @param handler - Uses the call and answers the status and body to send back.
 * @returns The handler's answer, or the response saying why the caller has no tenant.
 */
export async function answerWithContractsCall(handler: (call: RestCall) => Promise<ProxyAnswer>): Promise<NextResponse> {
  const resolved = await resolveConnectorTenant();
  if ('error' in resolved) return resolved.error;
  const call: RestCall = async (method, path, body, headers) => {
    try {
      const rest = await fetch(tenantUrl(resolved.slug, path), {
        method,
        headers: { ...createRestAuthHeaders(resolved.user), 'Content-Type': 'application/json', ...(headers ?? {}) },
        body: body === undefined ? undefined : JSON.stringify(body),
        cache: 'no-store',
      });
      return { status: rest.status, body: (await rest.json().catch(() => ({}))) as unknown };
    } catch {
      return null;
    }
  };
  const answer = await handler(call);
  return NextResponse.json(answer.body, { status: answer.status });
}

/**
 * Forward a **cases from a source** request, streaming its body to REST.
 *
 * @param path - The REST path below `/v1/tenants/{slug}/`, with its query.
 * @param body - The request's body stream (a HAR file, exchange JSON, or nothing).
 * @returns REST's review, or its refusal as `{ success: false, error, code? }`.
 */
export async function forwardSeedRequest(path: string, body: ReadableStream<Uint8Array> | null): Promise<NextResponse> {
  const resolved = await resolveConnectorTenant();
  if ('error' in resolved) return resolved.error;
  try {
    const rest = await fetch(tenantUrl(resolved.slug, path), {
      method: 'POST',
      headers: { ...createRestAuthHeaders(resolved.user), 'Content-Type': 'application/json' },
      ...(body ? { body, duplex: 'half' } : {}),
      cache: 'no-store',
    } as RequestInit);
    const parsed = (await rest.json().catch(() => ({}))) as unknown;
    if (rest.ok) return NextResponse.json(parsed);
    const refused = refusal(rest.status, parsed);
    return NextResponse.json(refused.body, { status: refused.status });
  } catch {
    return contractsError(503, CONTRACTS_UNAVAILABLE);
  }
}

/** The media types a contract file upload is sent with; anything else goes as YAML (REST sniffs zips). */
const UPLOAD_TYPES = ['application/yaml', 'application/json', 'application/zip'];

/**
 * Forward a contract file import (`PUT …/contracts/{slug}/file`) — SCT-6.3 (#7405) — streaming the
 * file to REST, so a zip of tens of megabytes is never held whole in this process.
 *
 * @param path - The REST path below `/v1/tenants/{slug}/`, with its checked query (`dry_run`, `message`).
 * @param body - The file's bytes, as the browser sent them.
 * @param contentType - The browser's content type (one of {@link UPLOAD_TYPES}, else YAML).
 * @param ifMatch - The revision hash the dry run read, sent as `If-Match`, or `null`.
 * @returns REST's plan or write answer, or its refusal as `{ success: false, error, code?, pointer? }`.
 */
export async function forwardFileUpload(
  path: string,
  body: ReadableStream<Uint8Array> | null,
  contentType: string | null,
  ifMatch: string | null,
): Promise<NextResponse> {
  const resolved = await resolveConnectorTenant();
  if ('error' in resolved) return resolved.error;
  const type = UPLOAD_TYPES.find((candidate) => (contentType ?? '').startsWith(candidate)) ?? 'application/yaml';
  try {
    const rest = await fetch(tenantUrl(resolved.slug, path), {
      method: 'PUT',
      headers: {
        ...createRestAuthHeaders(resolved.user),
        'Content-Type': type,
        ...(ifMatch ? { 'If-Match': `"${ifMatch}"` } : {}),
      },
      ...(body ? { body, duplex: 'half' } : {}),
      cache: 'no-store',
    } as RequestInit);
    const parsed = (await rest.json().catch(() => ({}))) as unknown;
    if (rest.ok) return NextResponse.json({ success: true, ...(parsed as Record<string, unknown>) });
    const refused = refusal(rest.status, parsed);
    return NextResponse.json(refused.body, { status: refused.status });
  } catch {
    return contractsError(503, CONTRACTS_UNAVAILABLE);
  }
}

/** How {@link forwardFileDownload} asks REST and names the file. */
export interface DownloadOptions {
  /** The `Accept` header (a run's report format, SCT-6.5); REST's default when left out. */
  accept?: string;
  /** The file name when REST sends no `Content-Disposition` (a JSON answer). */
  filename?: string;
}

/**
 * Download a contract as a file (`GET …/contracts/{slug}/file`) — SCT-6.3 (#7405) — or a run's report
 * (`GET …/runs/{n}` with `Accept`) — SCT-6.5 (#7407). The bytes and REST's `Content-Type` /
 * `Content-Disposition` pass through, so the browser saves `<slug>.contract.yaml` or
 * `<slug>-run-<n>.xml`; an answer without a disposition is saved under `options.filename`.
 *
 * @param path - The REST path below `/v1/tenants/{slug}/`, with its query.
 * @param options - The `Accept` header and the fallback file name.
 * @returns The file, or REST's refusal.
 */
export async function forwardFileDownload(path: string, options: DownloadOptions = {}): Promise<NextResponse> {
  const resolved = await resolveConnectorTenant();
  if ('error' in resolved) return resolved.error;
  try {
    const rest = await fetch(tenantUrl(resolved.slug, path), {
      method: 'GET',
      headers: { ...createRestAuthHeaders(resolved.user), ...(options.accept ? { Accept: options.accept } : {}) },
      cache: 'no-store',
    });
    if (!rest.ok) {
      const refused = refusal(rest.status, (await rest.json().catch(() => ({}))) as unknown);
      return NextResponse.json(refused.body, { status: refused.status });
    }
    const headers: Record<string, string> = { 'Content-Type': rest.headers.get('content-type') ?? 'application/yaml' };
    const disposition = rest.headers.get('content-disposition');
    if (disposition) headers['Content-Disposition'] = disposition;
    else if (options.filename) headers['Content-Disposition'] = `attachment; filename="${options.filename}"`;
    return new NextResponse(rest.body, { status: 200, headers });
  } catch {
    return contractsError(503, CONTRACTS_UNAVAILABLE);
  }
}
