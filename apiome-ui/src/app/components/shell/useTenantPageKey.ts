'use client';

import * as React from 'react';

/**
 * A React `key` for the page under the shell that changes when the active workspace does
 * (RCU-60, #7864).
 *
 * The screens under the shell load their rows and grants in effects that do not depend on the
 * workspace, and a workspace switch only calls `router.refresh()`, which keeps client state.
 * Keying the page subtree with this value remounts it after a switch, so every screen reloads
 * for the new workspace instead of acting on the old one's rows with the new session.
 *
 * Only a change from one workspace to *another* moves the key. The session arriving
 * (no workspace → a workspace) or briefly going missing during a refetch (a workspace → none)
 * leaves it alone, so a first load or a refetch never throws away a page the reader is using.
 *
 * @param tenantId The session's active workspace id, if any.
 * @returns A key that is stable until the active workspace changes to a different one.
 */
export function useTenantPageKey(tenantId: string | null | undefined): string {
  const [seen, setSeen] = React.useState<{ tenantId: string | null; generation: number }>(() => ({
    tenantId: tenantId || null,
    generation: 0,
  }));

  let current = seen;
  if (tenantId && tenantId !== seen.tenantId) {
    current = {
      tenantId,
      generation: seen.tenantId ? seen.generation + 1 : seen.generation,
    };
    // Adjusting state while rendering (React's documented pattern for state derived from a
    // prop): React re-renders before committing, so no stale page is ever painted.
    setSeen(current);
  }

  return `tenant-page-${current.generation}`;
}
