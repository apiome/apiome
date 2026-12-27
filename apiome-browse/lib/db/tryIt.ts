/**
 * The Try It relay's policy lookup (SIM-3.2, #4448), in one cached statement (DBP-1.27, #7210).
 *
 * `POST /api/try-it` runs on every relayed request. It needs three facts about the version the
 * browser names: that it is public, whether its mock is on, and which servers its spec declares.
 * It used to get them from the version page's helper — card facts, operation and schema counts
 * and an SDK probe — plus a second statement for the servers. This is one statement that reads
 * exactly those facts, and its answer is remembered for {@link TRY_IT_POLICY_TTL_MS}: a visitor
 * sending a series of requests from one page reads the database once.
 *
 * The cache is per Browse process. Its cost is a delay: after a version is unpublished, its mock
 * switched off, its servers changed or its workspace disabled (RCB-2, #7581), the relay can apply
 * the previous policy for up to the interval. A failed lookup is never cached, and an expired answer is never used in its place.
 *
 * Unknown versions (the lookup found no public row) are remembered in a second, smaller cache
 * (RCB-3, #7582): a caller naming random versions fills only that one, so it can never push the
 * policies of live versions out.
 */

import 'server-only';
import { LIVE_OWNER_GATES, PUBLIC_VERSION_ROW_GATES } from './gates';
import { dbQuery } from './query';
import { TtlCache } from './ttlCache';

/** How long a version's relay policy inputs are remembered, in milliseconds. */
export const TRY_IT_POLICY_TTL_MS = 30_000;

/** What the relay's allow-policy is built from. */
export interface TryItVersion {
  /** The version's label, as stored. */
  version_id: string;
  /** Whether the version's public mock is on. */
  mock_enabled: boolean;
  /** The spec's declared `servers[]` rows, in declared order. */
  servers: { url: string; variables: unknown }[];
}

/** Recent lookups of public versions, keyed by the slug chain. */
const tryItCache = new TtlCache(512);

/**
 * Recent lookups that found no public version, keyed the same way. Kept apart from
 * {@link tryItCache} (RCB-3, #7582) so a spray of made-up versions only evicts its own kind.
 */
const unknownTryItCache = new TtlCache(64);

/** Thrown inside the loader when no row is found, so the live cache never stores a miss. */
const NOT_FOUND = Symbol('try-it-version-not-found');

/**
 * The relay policy inputs of one published public version.
 *
 * @param tenantSlug - The organization's slug.
 * @param projectSlug - The project's slug.
 * @param versionSlug - The version's label.
 * @returns The inputs, or null when the version is not public or does not exist (the relay then
 *   refuses).
 * @throws DatabaseUnavailableError When the database fails and no fresh answer is remembered.
 */
export async function getTryItVersion(
  tenantSlug: string,
  projectSlug: string,
  versionSlug: string
): Promise<TryItVersion | null> {
  const key = JSON.stringify([tenantSlug, projectSlug, versionSlug]);
  if (unknownTryItCache.peek(key)) return null;
  try {
    return await tryItCache.read<TryItVersion>(
      key,
      async () => {
        const result = await dbQuery<TryItVersion>(
          'getTryItVersion',
          `SELECT v.version_id,
                  COALESCE(v.mock_enabled, false) AS mock_enabled,
                  COALESCE((SELECT json_agg(json_build_object('url', vs.url, 'variables', vs.variables)
                                            ORDER BY vs.sort_order, vs.url)
                              FROM apiome.version_server vs
                             WHERE vs.version_id = v.id), '[]'::json) AS servers
             FROM apiome.versions v
             JOIN apiome.projects p ON v.project_id = p.id
             JOIN apiome.tenants t ON p.tenant_id = t.id
            WHERE t.slug = $1
              AND p.slug = $2
              AND v.version_id = $3
              AND ${PUBLIC_VERSION_ROW_GATES}
              AND ${LIVE_OWNER_GATES}`,
          [tenantSlug, projectSlug, versionSlug]
        );
        const row = result.rows[0];
        // A miss leaves the live cache (the entry is dropped on a throw) and goes to its own.
        if (!row) throw NOT_FOUND;
        return row;
      },
      // An expired policy is never applied: when the refresh fails, the relay answers 503.
      { ttlMs: TRY_IT_POLICY_TTL_MS, staleOnError: false }
    );
  } catch (err) {
    if (err !== NOT_FOUND) throw err;
    unknownTryItCache.store(key, null, { ttlMs: TRY_IT_POLICY_TTL_MS });
    return null;
  }
}

/** Forget every remembered lookup. For tests. */
export function clearTryItCache(): void {
  tryItCache.clear();
  unknownTryItCache.clear();
}
