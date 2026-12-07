/**
 * Naming the tenant an `/api/access/*` call acts in — #7807.
 *
 * The access proxy (`src/app/api/access/[...path]/route.ts`) normally acts in the session's
 * current tenant. The Tenants page manages every workspace the viewer administers, so its
 * calls name the tenant in {@link ACCESS_TENANT_HEADER} instead. The proxy only turns the id
 * into a slug; apiome-rest decides whether the viewer may act there.
 *
 * Kept outside the route file because a Next.js route module may export only its handlers.
 */

/** The request header carrying the tenant id (lower case: `Headers` lower-cases names). */
export const ACCESS_TENANT_HEADER = 'x-apiome-tenant-id';

/** A tenant id is a UUID; anything else in the header is refused before any lookup. */
const TENANT_ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * Whether a header value is shaped like a tenant id.
 *
 * @param value The header's value.
 * @returns `true` for a UUID.
 */
export function isTenantId(value: string): boolean {
  return TENANT_ID_PATTERN.test(value);
}
