/**
 * Browse's pages, as Next.js writes their routes (OPS-1.15, #8188).
 *
 * A page view is reported under one of these and nothing else, so the organization, API or search a visitor
 * opened never is. `__tests__/browserTimings.test.ts` compares the list with `src/app`: add a page here when you
 * add one there. `/` and `/mcp` are served from `src/app/shared/` by a rewrite (`lib/cached-routes.ts`); the
 * visitor's address stays `/` and `/mcp`.
 */
export const BROWSE_PAGES: readonly string[] = [
  '/',
  '/mcp',
  '/mcp/[tenantSlug]/[endpointSlug]',
  '/mcp/[tenantSlug]/collections/[collectionSlug]',
  '/mcp/analytics',
  '/mcp/search',
  '/portal/auth/error',
  '/portal/auth/exchange',
  '/portal/sign-in',
  '/search',
  '/tenant/[tenantSlug]',
  '/tenant/[tenantSlug]/[projectSlug]',
  '/tenant/[tenantSlug]/[projectSlug]/[versionSlug]',
  '/tenant/[tenantSlug]/[projectSlug]/changelog',
  '/tenant/[tenantSlug]/[projectSlug]/compare',
  '/tenant/[tenantSlug]/products',
  '/tenant/[tenantSlug]/products/[productSlug]',
];
