'use client';

import * as React from 'react';

/**
 * Tell the screen whether this form holds unsaved work (RCU-62, #7866).
 *
 * For a screen with several forms: each reports here, and the screen mounts one
 * `useUnsavedChangesGuard` over all of them. A form that unmounts reports clean, since its draft
 * went with it.
 *
 * @param dirty Whether the form has unsaved work.
 * @param onDirtyChange The screen's setter. Must be stable (a state setter is).
 */
export function useReportDirty(dirty: boolean, onDirtyChange: (dirty: boolean) => void): void {
  React.useEffect(() => {
    if (!dirty) return undefined;
    onDirtyChange(true);
    return () => onDirtyChange(false);
  }, [dirty, onDirtyChange]);
}
