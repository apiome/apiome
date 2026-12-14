import { NextResponse } from 'next/server';
import { getAuthenticatedTenantContext, proxyRestGet } from '@lib/primitives-api-proxy';
import { slimFormatMaturityRows } from '@/app/utils/format-maturity';

export const dynamic = 'force-dynamic';

/**
 * GET /api/formats/maturity — every format's maturity (FMT-2, #8018).
 *
 * Proxies REST `GET /v1/formats/matrix` (FMT-1.5; `maturity` added by FMT-1, #8017) and returns
 * only the fields the Beta badge needs — `key`, `maturity`, `version_coverage` and
 * `export_support.target_key` — so the app shell's one load per page stays small. The matrix is
 * tenant-independent reference data.
 *
 * @returns `{ success: true, formats: FormatMaturityRow[] }`, or `{ success: false, error }` with the
 *   upstream status.
 */
export async function GET() {
  try {
    const ctx = await getAuthenticatedTenantContext();
    if (!ctx.ok) {
      return NextResponse.json({ success: false, error: ctx.error }, { status: ctx.status });
    }

    const { data, error, status } = await proxyRestGet(ctx.user, `/formats/matrix`);
    if (error) {
      return NextResponse.json({ success: false, error }, { status });
    }

    const rows = (data as { formats?: unknown } | null)?.formats;
    return NextResponse.json({ success: true, formats: slimFormatMaturityRows(rows) });
  } catch (error) {
    console.error('Error fetching format maturity:', error);
    const message = error instanceof Error ? error.message : 'Internal server error';
    return NextResponse.json({ success: false, error: message }, { status: 500 });
  }
}
