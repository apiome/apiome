/**
 * Mock-server URL helpers — SIM-2.3 (#4444).
 *
 * Framework-free logic behind the "Mock available" surfacing on public version pages: the mock
 * base URL, a ready-to-copy curl one-liner, and a sample-path picker that derives a representative
 * operation path from a parsed OpenAPI document. Kept free of React/DOM so it is unit-testable
 * under the browse Vitest setup (which only runs `lib/**` tests).
 *
 * The base-URL shape mirrors the canonical REST builder `_mock_base_url` (apiome-rest
 * `versions_routes.py`, #4422) and the Control Panel's `getMockUrl` (#4443):
 * `{mockHost}/{tenant}/{project}/{version}` — where `mockHost` is
 * `APIOME_MOCK_PUBLIC_BASE_URL` and apiome-mock serves `/{tenant}/{project}/{version}/{path}`.
 */

import { shellQuote } from '../tryit/snippet';

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** The mock server a development site uses when `APIOME_MOCK_PUBLIC_BASE_URL` is unset. */
const DEVELOPMENT_MOCK_PUBLIC_BASE_URL = 'http://localhost:8775';

/**
 * The site's public mock server URL. Server-side only: reads the environment at call time.
 *
 * In production an unset variable means the site has no mock server. Falling back to loopback there
 * would let the Try It relay reach whatever listens on that port of the Browse host (RCB-6, #7585).
 *
 * @param env - The environment to read (`process.env` by default).
 * @returns `APIOME_MOCK_PUBLIC_BASE_URL`; when unset, the local mock outside production and an empty
 *   string (which {@link buildMockBaseUrl} turns into `null`) in production.
 */
export function mockPublicBaseUrl(env: Record<string, string | undefined> = process.env): string {
  const configured = env.APIOME_MOCK_PUBLIC_BASE_URL?.trim();
  if (configured) return configured;
  return env.NODE_ENV === 'production' ? '' : DEVELOPMENT_MOCK_PUBLIC_BASE_URL;
}

/**
 * Build the public mock base URL for a published version. The slugs and the version label are
 * percent-encoded, so none of them can add a path segment, a query or a fragment.
 *
 * @param mockHost - The browser-reachable mock host (`APIOME_MOCK_PUBLIC_BASE_URL`), with or
 *   without a trailing slash.
 * @param tenantSlug - The owning tenant's slug.
 * @param projectSlug - The owning project's slug.
 * @param versionId - The version label (e.g. `1.0.0`).
 * @returns `{mockHost}/{tenant}/{project}/{version}` with no trailing slash, or `null` when any
 *   part is missing (the caller must additionally gate on the version's `mock_enabled` flag).
 */
export function buildMockBaseUrl(
  mockHost: string,
  tenantSlug: string,
  projectSlug: string,
  versionId: string
): string | null {
  const host = (mockHost || '').replace(/\/+$/, '');
  if (!host || !tenantSlug || !projectSlug || !versionId) return null;
  const segments = [tenantSlug, projectSlug, versionId].map(encodeURIComponent);
  return `${host}/${segments.join('/')}`;
}

/**
 * Build the copyable curl one-liner that hits the mock.
 *
 * RCB-11 (#7590): the path is the publisher's text and the command is pasted into a visitor's
 * shell, so the URL is single-quoted, and whitespace and control characters (which no URL carries,
 * and a terminal may act on) are percent-encoded. `-g` stops curl from globbing `{id}` and `[…]`.
 *
 * @param mockBaseUrl - The version's mock base URL (from {@link buildMockBaseUrl}).
 * @param samplePath - An operation path to request (default `/`); a missing leading slash is added.
 * @returns A `curl -g '<url>'` command string.
 */
export function mockCurlCommand(mockBaseUrl: string, samplePath: string = '/'): string {
  const base = mockBaseUrl.replace(/\/+$/, '');
  const path = samplePath.startsWith('/') ? samplePath : `/${samplePath}`;
  const url = `${base}${path}`.replace(/[\s\p{Cc}]/gu, encodeURIComponent);
  return `curl -g ${shellQuote(url)}`;
}

const HTTP_METHODS = ['get', 'post', 'put', 'patch', 'delete', 'options', 'head', 'trace'];

/**
 * Pick a representative operation path from a parsed OpenAPI document for the curl one-liner.
 *
 * Preference order: the first path (in document order) with a GET operation and no `{parameters}`,
 * then the first path with a GET operation, then the first path with any HTTP operation, and
 * finally `/` when the document has no usable paths (or is not an OpenAPI object at all).
 *
 * @param spec - The parsed spec document (`unknown`; safely inspected).
 * @returns An operation path starting with `/`.
 */
export function sampleMockPath(spec: unknown): string {
  if (!isObject(spec) || !isObject(spec.paths)) return '/';

  let firstGetPath: string | undefined;
  let firstOpPath: string | undefined;
  for (const [path, item] of Object.entries(spec.paths)) {
    if (!isObject(item)) continue;
    if (isObject(item.get)) {
      if (!path.includes('{')) return path.startsWith('/') ? path : `/${path}`;
      firstGetPath ??= path;
    } else if (HTTP_METHODS.some((m) => isObject(item[m]))) {
      firstOpPath ??= path;
    }
  }
  const chosen = firstGetPath ?? firstOpPath;
  if (!chosen) return '/';
  return chosen.startsWith('/') ? chosen : `/${chosen}`;
}
