/**
 * The API half of the release gate (`lib/feature-release.ts`) — SCP-7 (#8042).
 *
 * `UnreleasedFeatureGate` closes a held-back feature's pages, but its BFF proxies under
 * `/api/…` are reachable by a direct fetch. `src/middleware.ts` asks {@link unreleasedApiFeature}
 * about every API request and answers `404` for a path whose feature is not released, so no
 * proxy of a held-back feature calls REST (which would refuse anyway once its switch is off).
 *
 * Pure: no request, no environment read beyond the preview override `isFeatureReleased` takes.
 */

import { isFeatureReleased, type UnreleasedFeatureId } from '@lib/feature-release';

/**
 * The BFF route prefixes of each held-back feature that has its own proxies. A prefix matches
 * itself and everything under it (`/api/agreements` and `/api/agreements/{id}/sign`), never a
 * longer sibling (`/api/agreements-archive`).
 */
export const UNRELEASED_API_PREFIXES: Readonly<Partial<Record<UnreleasedFeatureId, readonly string[]>>> = {
  agreements: ['/api/agreements', '/api/agreement-templates'],
};

/**
 * Does the path sit under the prefix: the prefix itself, or a segment below it?
 *
 * @param pathname - The request path, e.g. `/api/agreements/abc/sign`.
 * @param prefix - A route prefix without a trailing slash.
 * @returns True when the path is the prefix or under it.
 */
function underPrefix(pathname: string, prefix: string): boolean {
  return pathname === prefix || pathname.startsWith(`${prefix}/`);
}

/**
 * The held-back feature an API path belongs to, when that feature is not released.
 *
 * @param pathname - The request path.
 * @param previewFeatures - Override value; defaults to the build's
 *   `NEXT_PUBLIC_APIOME_PREVIEW_FEATURES` (see `isFeatureReleased`).
 * @returns The feature id, or `null` when the path is open.
 */
export function unreleasedApiFeature(
  pathname: string,
  previewFeatures: string | undefined | null = process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES
): UnreleasedFeatureId | null {
  const path = pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname;
  for (const [feature, prefixes] of Object.entries(UNRELEASED_API_PREFIXES) as Array<
    [UnreleasedFeatureId, readonly string[]]
  >) {
    if (!prefixes.some((prefix) => underPrefix(path, prefix))) continue;
    return isFeatureReleased(feature, previewFeatures) ? null : feature;
  }
  return null;
}
