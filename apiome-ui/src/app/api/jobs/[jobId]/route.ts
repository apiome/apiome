import { NextResponse } from 'next/server';
import { getAuthenticatedTenantContext, restErrorMessage } from '@lib/primitives-api-proxy';
import { createRestAuthHeaders, REST_API_BASE_URL } from '@lib/rest-auth';

export const dynamic = 'force-dynamic';

/**
 * GET /api/jobs/{jobId} — read any background job (JOB-1.7, #7905).
 *
 * Proxies REST `GET /v1/jobs/{id}`: state, progress, attempts, result reference and error. The
 * server's `Retry-After` is passed on so the shared poller (`@lib/job-poller`) waits as long as the
 * server asks.
 *
 * DELETE /api/jobs/{jobId} — cancel it (REST `POST /v1/jobs/{id}/cancel`): a queued job at once, a
 * running one at its next safe point. Answers the job as it is now.
 */

type Params = { params: Promise<{ jobId: string }> };

async function forward(method: 'GET' | 'POST', jobId: string, suffix = ''): Promise<NextResponse> {
  const ctx = await getAuthenticatedTenantContext();
  if (!ctx.ok) {
    return NextResponse.json({ success: false, error: ctx.error }, { status: ctx.status });
  }
  const response = await fetch(`${REST_API_BASE_URL}/jobs/${encodeURIComponent(jobId)}${suffix}`, {
    method,
    headers: createRestAuthHeaders(ctx.user),
    cache: 'no-store',
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const error = data ? restErrorMessage(data) : 'Request failed';
    return NextResponse.json({ success: false, error }, { status: response.status || 500 });
  }
  const headers: Record<string, string> = { 'Cache-Control': 'no-store' };
  const retryAfter = response.headers.get('retry-after');
  if (retryAfter) headers['Retry-After'] = retryAfter;
  return NextResponse.json({ success: true, ...(data as Record<string, unknown>) }, { status: 200, headers });
}

export async function GET(_request: Request, { params }: Params) {
  try {
    const { jobId } = await params;
    return await forward('GET', jobId);
  } catch (error) {
    console.error('Error reading job:', error);
    const message = error instanceof Error ? error.message : 'Internal server error';
    return NextResponse.json({ success: false, error: message }, { status: 500 });
  }
}

export async function DELETE(_request: Request, { params }: Params) {
  try {
    const { jobId } = await params;
    return await forward('POST', jobId, '/cancel');
  } catch (error) {
    console.error('Error cancelling job:', error);
    const message = error instanceof Error ? error.message : 'Internal server error';
    return NextResponse.json({ success: false, error: message }, { status: 500 });
  }
}
