/**
 * Re-export of the promoted Try It send pipeline — DWX-4.2 (private-suite#2691).
 *
 * `apiome-ui/lib/tryit/send.ts` owns the relay's request/response envelope contract, so a request
 * composed in the studio and one composed in Browse are the same request. Browse posts to its own
 * `/api/try-it` (the pipeline's default relay path) under the Browse base path: see
 * {@link browseRelayPath}.
 */

import { DEFAULT_RELAY_PATH } from '../../../apiome-ui/lib/tryit/send';
import { apiPath, basePath } from '../basePath';

export * from '../../../apiome-ui/lib/tryit/send';

/**
 * The Browse Try It relay route under `NEXT_PUBLIC_BASE_PATH` — RCB-13 (#7592). Pass it as
 * `relayPath` to `sendTryIt`, whose default (`/api/try-it`) is root-relative and 404s when Browse is
 * hosted under a sub-path.
 *
 * @param base - The base path to use; defaults to the configured one.
 * @returns The relay path, e.g. `/browse/api/try-it`.
 */
export function browseRelayPath(base: string = basePath()): string {
  return apiPath(DEFAULT_RELAY_PATH, base);
}
