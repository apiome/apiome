/**
 * Quality history proxy paths — QOT-1.1 (#7923).
 *
 * The browser reads the quality history the server records each time an API is scored, and asks
 * the server to score a version when an import finishes. The tenant comes from the session, never
 * from the browser; apiome-rest enforces the permissions.
 *
 * ```
 * GET  /api/quality-history?since=…                          → /v1/tenants/{t}/quality/history
 * GET  /api/quality-history/as-of?at=…                       → /v1/tenants/{t}/quality/as-of
 * GET  /api/quality-history/projects/{p}?since=…             → /v1/tenants/{t}/projects/{p}/quality/history
 * POST /api/quality-history/projects/{p}/versions/{v}/snapshots
 *                                                            → /v1/tenants/{t}/projects/{p}/versions/{v}/quality/snapshots
 * ```
 */

/** Query parameters the REST history routes accept; anything else is dropped. */
const FORWARDED_PARAMS = ['limit', 'cursor', 'since', 'until', 'at', 'project'] as const;

/**
 * Keep only the query parameters the history routes take.
 *
 * @param search The incoming query (`URLSearchParams`).
 * @returns `?a=b&…`, or an empty string when nothing is kept.
 */
export function forwardedQuery(search: URLSearchParams): string {
  const out = new URLSearchParams();
  for (const name of FORWARDED_PARAMS) {
    const value = search.get(name);
    if (value !== null && value !== '') out.set(name, value);
  }
  const text = out.toString();
  return text ? `?${text}` : '';
}

/**
 * The REST path (after `/v1`) for a browser-facing quality history request.
 *
 * @param method `GET` or `POST`.
 * @param segments The path segments after `/api/quality-history`.
 * @param tenantSlug The session's tenant.
 * @param search The incoming query.
 * @returns The REST path with its query, or `null` when the request names no route.
 */
export function qualityHistoryRestPath(
  method: 'GET' | 'POST',
  segments: readonly string[] | undefined,
  tenantSlug: string,
  search: URLSearchParams
): string | null {
  const parts = segments ?? [];
  const tenant = `/tenants/${encodeURIComponent(tenantSlug)}`;
  if (method === 'GET') {
    if (parts.length === 0) return `${tenant}/quality/history${forwardedQuery(search)}`;
    if (parts.length === 1 && parts[0] === 'as-of') return `${tenant}/quality/as-of${forwardedQuery(search)}`;
    if (parts.length === 2 && parts[0] === 'projects' && parts[1]) {
      return `${tenant}/projects/${encodeURIComponent(parts[1])}/quality/history${forwardedQuery(search)}`;
    }
    return null;
  }
  if (
    parts.length === 5 &&
    parts[0] === 'projects' &&
    parts[1] &&
    parts[2] === 'versions' &&
    parts[3] &&
    parts[4] === 'snapshots'
  ) {
    return `${tenant}/projects/${encodeURIComponent(parts[1])}/versions/${encodeURIComponent(parts[3])}/quality/snapshots`;
  }
  return null;
}
