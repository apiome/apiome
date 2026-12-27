/**
 * Keep the directory's reads out of `next build` (RCB-30, #7609).
 *
 * Public pages are cached by Next for a short window (`revalidate` in `src/app/layout.tsx`), so a
 * read no longer opts its page out of caching. The build is the exception: it has no database, and
 * a page prerendered there would be stored with empty lists.
 */

import 'server-only';
import { unstable_noStore as noStore } from 'next/cache';

/** `NEXT_PHASE` while `next build` runs (`PHASE_PRODUCTION_BUILD` in `next/constants`). */
const BUILD_PHASE = 'phase-production-build';

/**
 * Call first in a database read. During `next build` it makes the page being prerendered dynamic, so
 * nothing is read and nothing is stored; when the site runs it does nothing.
 */
export function skipDuringBuild(): void {
  if (process.env.NEXT_PHASE === BUILD_PHASE) noStore();
}
