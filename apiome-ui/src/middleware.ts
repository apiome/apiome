/**
 * apiome-ui middleware
 *
 * Single chokepoint that disables git-like API routes when
 * `FEATURE_GITLIKE` is off. The corresponding UI is already gated, so this
 * layer exists to ensure that direct fetches (or any straggling caller we
 * missed) cannot trigger commit / publish / branch / merge / rollback /
 * tag / change-report flows.
 *
 * - When `FEATURE_GITLIKE === true`: pass-through.
 * - When `FEATURE_GITLIKE === false`: respond `404 Not Found` for any
 *   git-like API path. Read-only and non-git-like routes (auth, classes,
 *   properties, paths, primitives, snapshot, sso, projects, migrations,
 *   `GET|POST /api/versions`, `GET|PUT /api/versions/[id]`, sunset-timeline,
 *   etc.) are passed through unchanged.
 *
 * To re-enable git-like APIs, flip `FEATURE_GITLIKE` in `lib/feature-flags.ts`.
 *
 * It also answers `404 Not Found` for the API proxies of a feature the release gate holds back
 * (`lib/feature-release.ts`, `lib/unreleased-api-guard.ts`) — Contract Agreements for 1.0
 * (SCP-7, #8042) — whatever `FEATURE_GITLIKE` says. `NEXT_PUBLIC_APIOME_PREVIEW_FEATURES`
 * re-opens them, as it re-opens their pages.
 *
 * And it refuses every state-changing `/api/*` request that this app's own pages did not send, or
 * whose body is not declared as JSON (`lib/auth/state-change-guard.ts`, RCU-23, #7827). Routes need
 * no origin check of their own; a route that takes a file is listed in that module.
 *
 * And it keeps the monitor site read-only (`lib/auth/monitor-read-only.ts`, OPS-1.26, #8383): a write
 * other than signing in to or out of the monitor site is refused with `405` when it goes under
 * `/api/monitor` or carries a `monitor_session` cookie, on any path (server actions included).
 *
 * And it tells each page what share of page views report their timings (`lib/browser-timings/report.ts`,
 * OPS-1.15, #8188), in a `Server-Timing` header: a page rendered when the app was built cannot know the setting.
 */
import { NextResponse, type NextRequest } from 'next/server';
import { MONITOR_SESSION_COOKIE_NAME, refuseMonitorWrite } from '@lib/auth/monitor-read-only';
import { refuseStateChange } from '@lib/auth/state-change-guard';
import { sampleRate, serverTimingHeader } from '@lib/browser-timings/report';
import { FEATURE_GITLIKE } from '@lib/feature-flags';
import { isApiRouteDisabled } from '@lib/gitlike-route-guard';
import { unreleasedApiFeature } from '@lib/unreleased-api-guard';

export async function middleware(request: NextRequest): Promise<NextResponse> {
  const response = NextResponse.next();

  const { pathname } = request.nextUrl;

  const monitorRefusal = refuseMonitorWrite(
    request.method,
    pathname,
    request.cookies.has(MONITOR_SESSION_COOKIE_NAME)
  );
  if (monitorRefusal) {
    return NextResponse.json(monitorRefusal.body, {
      status: monitorRefusal.status,
      headers: { Allow: 'GET, HEAD, OPTIONS' },
    });
  }

  if (!pathname.startsWith('/api/')) {
    const timings = serverTimingHeader(sampleRate(process.env));
    if (timings) response.headers.set('Server-Timing', timings);
    return response;
  }

  if (unreleasedApiFeature(pathname)) {
    return NextResponse.json(
      {
        success: false,
        error: 'Not found',
        detail: 'This feature is not available in this release.',
      },
      { status: 404 }
    );
  }

  const refusal = refuseStateChange(request.method, pathname, request.headers);
  if (refusal) {
    return NextResponse.json(refusal.body, { status: refusal.status });
  }

  if (FEATURE_GITLIKE) {
    return response;
  }

  if (isApiRouteDisabled(pathname, request.method.toUpperCase())) {
    return NextResponse.json(
      {
        success: false,
        error: 'Not found',
        detail: 'Git-like features are disabled in this build.',
      },
      { status: 404 }
    );
  }

  return response;
}

/**
 * Run on pages and API routes so the git-like route guard covers direct API
 * fetches. Static assets are excluded. (Next.js requires `matcher` to be
 * statically analyzable.)
 */
export const config = {
  matcher: ['/((?!_next/static|_next/image|favicon.ico).*)'],
};
