/**
 * How long public pages are cached, and the routes the query-dependent ones are served from
 * (RCB-30, #7609). `next.config.ts` reads this module, and `next start` loads that again in the
 * Docker image: it imports nothing, and the Dockerfile copies it.
 *
 * A page that reads `searchParams` is rendered for every request. The home page (`?projects=`) and the
 * MCP index (`?page=`) take one short, known parameter each, so a rewrite turns it into a path segment
 * and Next caches one page per value. The visitor's URL does not change.
 */

/** Seconds a page is served before it is rendered again; `revalidate` in `src/app/layout.tsx`. */
export const PAGE_REVALIDATE_SECONDS = 60;

/** Seconds after which a cached page is never served, only rendered again (Next's `expireTime`). */
export const PAGE_EXPIRE_SECONDS = 360;

/** One rewrite, in the shape Next's `rewrites()` takes. */
export interface CachedRouteRewrite {
  source: string;
  has?: { type: 'query'; key: string; value: string }[];
  destination: string;
}

/**
 * The rewrites, most specific first. A value that is not listed shows the default page, as the pages
 * themselves do.
 */
export const CACHED_ROUTE_REWRITES: CachedRouteRewrite[] = [
  {
    source: '/',
    has: [{ type: 'query', key: 'projects', value: '(?<rail>operations|grade)' }],
    destination: '/shared/home/:rail',
  },
  { source: '/', destination: '/shared/home/versions' },
  {
    source: '/mcp',
    has: [{ type: 'query', key: 'page', value: '(?<page>[1-9]\\d{0,4})' }],
    destination: '/shared/mcp/:page',
  },
  { source: '/mcp', destination: '/shared/mcp/1' },
];
