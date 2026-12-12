import { NextRequest, NextResponse } from 'next/server';
import { getAuthenticatedTenantContext, proxyRestGet, proxyRestPost } from '@lib/primitives-api-proxy';
import { followJobResult } from '@lib/rest-job-result';

export const dynamic = 'force-dynamic';

/**
 * POST /api/export/roundtrip — on-demand round-trip comparison (IXH-4.4, #5112).
 *
 * Proxies REST `POST /v1/export/{tenant_slug}/roundtrip`, which emits the chosen target in a
 * temporary buffer, re-imports the emitted artifact through the matching import adapter, diffs
 * the re-imported canonical model against the source revision, and reconciles every difference
 * against the fidelity report — the same loop the IXH-1.7 conformance matrix runs in CI.
 * Differences the report explains come back `matched` (expected loss); `unexplained`
 * differences and `overclaims` flag a fidelity bug worth reporting. When no import adapter can
 * re-ingest the emit format the comparison is skipped with an explanation
 * (`status: unsupported`). The run is explicit and bounded — the Studio's action posts here;
 * nothing runs implicitly — and the server persists nothing.
 *
 * The comparison runs in a worker (JOB-1.16): when it outlasts REST's short wait the answer is a
 * `202`, which this route follows to the job's result (`followJobResult`), so the Studio still
 * receives the comparison.
 */
export async function POST(request: NextRequest) {
  try {
    const ctx = await getAuthenticatedTenantContext();
    if (!ctx.ok) {
      return NextResponse.json({ success: false, error: ctx.error }, { status: ctx.status });
    }

    const body = await request.json().catch(() => null);
    if (!body || typeof body !== 'object') {
      return NextResponse.json(
        { success: false, error: 'Missing request body' },
        { status: 400 },
      );
    }

    const submitted = await proxyRestPost(ctx.user, `/export/${ctx.tenantSlug}/roundtrip`, body);
    const { data, error, status } = await followJobResult(submitted, (resultPath) =>
      proxyRestGet(ctx.user, resultPath),
    );

    if (error) {
      return NextResponse.json({ success: false, error }, { status });
    }

    return NextResponse.json({ success: true, ...(data as Record<string, unknown>) }, { status });
  } catch (error) {
    console.error('Error running the export round-trip comparison:', error);
    const message = error instanceof Error ? error.message : 'Internal server error';
    return NextResponse.json({ success: false, error: message }, { status: 500 });
  }
}
