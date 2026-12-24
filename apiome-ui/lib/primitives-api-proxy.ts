/**
 * Shared helpers for /api/primitives/* and /api/types/* proxy routes.
 */

import { getAuthSession } from '@lib/auth/server-session';
import { getTenantById } from '@lib/db/helper';
import { createRestAuthHeaders, REST_API_BASE_URL } from '@lib/rest-auth';
import { hasDotSegment, UNSAFE_REST_PATH_MESSAGE } from './rest-call';
import { restErrorMessage } from './rest-error-message';

// Re-exported so proxy callers keep one import site for the error-rendering contract.
export { restErrorMessage };

/** The refusal for a session past a workspace's two-factor deadline (RCU-21, #7825). */
export const TWO_FACTOR_REQUIRED_ERROR =
  'Two-factor authentication is required. Turn it on to keep using this workspace.';

export interface SessionUser {
  user_id?: string;
  email?: string | null;
  name?: string | null;
  current_tenant_id?: string;
}

/**
 * Resolve the signed-in caller and the slug of the workspace selected in their session — the
 * opening check of every `/api/*` proxy route.
 *
 * A workspace disabled in the admin console is refused like a missing one (#7806), so "Disable
 * tenant" stops the proxy routes as well as the server actions.
 *
 * A member past a workspace's two-factor deadline (`session.twoFactorOverdue`, RCU-21 #7825) is
 * refused with 403 until they turn two-factor on.
 *
 * @returns `{ ok: true, user, tenantSlug }`, or `{ ok: false, status, error }`: 401 when signed out,
 *   403 when two-factor is overdue, 400 when no workspace is selected, 404 for a missing, deleted
 *   or disabled workspace.
 */
export async function getAuthenticatedTenantContext(): Promise<
  | { ok: true; user: SessionUser; tenantSlug: string }
  | { ok: false; status: number; error: string }
> {
  const session = await getAuthSession();
  const user = session?.user as SessionUser | undefined;

  if (!user?.user_id) {
    return { ok: false, status: 401, error: 'Unauthorized' };
  }
  if (session?.twoFactorOverdue === true) {
    return { ok: false, status: 403, error: TWO_FACTOR_REQUIRED_ERROR };
  }
  if (!user.current_tenant_id) {
    return { ok: false, status: 400, error: 'No tenant selected' };
  }

  const tenant = await getTenantById(user.current_tenant_id);
  // `getTenantById` already hides a soft-deleted workspace; a disabled one is refused here.
  if (!tenant?.slug || tenant.enabled === false) {
    return { ok: false, status: 404, error: 'Tenant not found' };
  }

  return { ok: true, user, tenantSlug: tenant.slug };
}

export async function proxyRestGet(
  user: SessionUser,
  path: string
): Promise<{ data: unknown; error: string | null; status: number; detail?: unknown }> {
  if (hasDotSegment(path)) {
    return { data: null, error: UNSAFE_REST_PATH_MESSAGE, status: 400 };
  }
  const response = await fetch(`${REST_API_BASE_URL}${path}`, {
    method: 'GET',
    headers: createRestAuthHeaders(user),
    cache: 'no-store',
  });

  const contentType = response.headers.get('content-type');
  if (!contentType?.includes('application/json')) {
    const text = await response.text();
    return { data: null, error: text || 'Request failed', status: response.status || 500 };
  }

  const data = await response.json();
  if (!response.ok) {
    // A typed refusal's whole `detail` rides along (as the write verbs do), so a route can pass
    // its `code` on — e.g. an export source with nothing captured (E1-6).
    return { data: null, error: restErrorMessage(data), status: response.status, detail: data?.detail };
  }

  return { data, error: null, status: response.status };
}


/**
 * Issue a body-carrying request (POST/PUT) to the REST API and normalize the result.
 *
 * Shared by {@link proxyRestPost} and {@link proxyRestPut} so the two write verbs handle
 * non-JSON responses and FastAPI ``detail`` error payloads identically.
 */
async function proxyRestWrite(
  method: 'POST' | 'PUT' | 'PATCH',
  user: SessionUser,
  path: string,
  body?: unknown
): Promise<{ data: unknown; error: string | null; status: number; detail?: unknown }> {
  if (hasDotSegment(path)) {
    return { data: null, error: UNSAFE_REST_PATH_MESSAGE, status: 400 };
  }
  const response = await fetch(`${REST_API_BASE_URL}${path}`, {
    method,
    headers: createRestAuthHeaders(user),
    cache: 'no-store',
    body: body === undefined ? undefined : JSON.stringify(body),
  });

  const contentType = response.headers.get('content-type');
  if (!contentType?.includes('application/json')) {
    const text = await response.text();
    return { data: null, error: text || 'Request failed', status: response.status || 500 };
  }

  const data = await response.json();
  if (!response.ok) {
    // A typed REST refusal (`detail: {code, message, …}`) is more than its message — the
    // bulk submit's stale-plan refusal carries a per-item drift list (BLK-1.3). The message
    // is still the `error`; the whole `detail` rides along for a route that wants it.
    return {
      data: null,
      error: restErrorMessage(data),
      status: response.status,
      detail: data?.detail,
    };
  }

  return { data, error: null, status: response.status };
}

export async function proxyRestPost(
  user: SessionUser,
  path: string,
  body?: unknown
): Promise<{ data: unknown; error: string | null; status: number; detail?: unknown }> {
  return proxyRestWrite('POST', user, path, body);
}

export async function proxyRestPut(
  user: SessionUser,
  path: string,
  body?: unknown
): Promise<{ data: unknown; error: string | null; status: number; detail?: unknown }> {
  return proxyRestWrite('PUT', user, path, body);
}

export async function proxyRestPatch(
  user: SessionUser,
  path: string,
  body?: unknown
): Promise<{ data: unknown; error: string | null; status: number; detail?: unknown }> {
  return proxyRestWrite('PATCH', user, path, body);
}

export async function proxyRestDelete(
  user: SessionUser,
  path: string
): Promise<{ data: unknown; error: string | null; status: number; detail?: unknown }> {
  if (hasDotSegment(path)) {
    return { data: null, error: UNSAFE_REST_PATH_MESSAGE, status: 400 };
  }
  const response = await fetch(`${REST_API_BASE_URL}${path}`, {
    method: 'DELETE',
    headers: createRestAuthHeaders(user),
    cache: 'no-store',
  });

  const contentType = response.headers.get('content-type');
  if (!contentType?.includes('application/json')) {
    const text = await response.text();
    if (!response.ok) {
      return { data: null, error: text || 'Request failed', status: response.status || 500 };
    }
    return { data: null, error: null, status: response.status };
  }

  const data = await response.json();
  if (!response.ok) {
    const detail = typeof data?.detail === 'string' ? data.detail : 'Request failed';
    // The whole `detail` rides along (as the other verbs do), so a route can pass a typed
    // refusal's `code` on — e.g. `overlay-version-published` (GVM-4.3).
    return { data: null, error: detail, status: response.status, detail: data?.detail };
  }

  return { data, error: null, status: response.status };
}
