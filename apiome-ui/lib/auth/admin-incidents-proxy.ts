/**
 * Server-side forwarders for the admin console's Incidents page (OPS-1.17, #8190).
 *
 * Like the document store proxy, each forwarder presents the verified `admin_session` upstream,
 * where apiome-rest verifies it again, relays the upstream status and body verbatim, and never
 * throws.
 *
 * Server-only: import from API routes / server code, never from a client component.
 */
import { forwardToAdminRest, type AdminProviderProxyResult } from './admin-provider-config-proxy';

/**
 * Read the latest incidents (forwards `GET /v1/admin/incidents`).
 *
 * @param adminSessionToken The verified signed admin-session token.
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The upstream status and body (an `IncidentList` on 200).
 */
export async function proxyListIncidents(
  adminSessionToken: string,
  fetchImpl: typeof fetch = fetch,
): Promise<AdminProviderProxyResult> {
  return forwardToAdminRest('/incidents', { method: 'GET' }, adminSessionToken, fetchImpl);
}

/**
 * Write an incident's three lines (forwards `PUT /v1/admin/incidents/{id}/lines`).
 *
 * @param adminSessionToken The verified signed admin-session token.
 * @param incidentId The incident.
 * @param lines The request's body, passed on as it is: apiome-rest checks it.
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The upstream status and body (the `Incident` on 200).
 */
export async function proxyWriteIncidentLines(
  adminSessionToken: string,
  incidentId: string,
  lines: unknown,
  fetchImpl: typeof fetch = fetch,
): Promise<AdminProviderProxyResult> {
  return forwardToAdminRest(
    `/incidents/${encodeURIComponent(incidentId)}/lines`,
    { method: 'PUT', body: JSON.stringify(lines) },
    adminSessionToken,
    fetchImpl,
  );
}
