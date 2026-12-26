'use client';

import * as React from 'react';
import { catchError, type ErrorInfo } from 'next/error';

import { CaughtErrorState } from './ScreenError';

/** Props for {@link PanelErrorBoundary}, besides its children. */
interface PanelErrorBoundaryProps {
  /** What the panel shows, as it reads after "Couldn't show" — `"the relationship graph"`. */
  what: string;
}

/**
 * What stands in for the failed panel. Its retry is `reset`, not `retry`: drawing the panel again
 * is enough, and nothing else on the page should reload.
 */
function PanelError({ what }: PanelErrorBoundaryProps, { error, reset }: ErrorInfo): React.ReactNode {
  return (
    <CaughtErrorState
      error={error}
      boundary={`panel: ${what}`}
      onRetry={reset}
      variant="compact"
      data-testid="panel-error"
      title={`Couldn't show ${what}`}
      description="The rest of the page still works. Try drawing it again."
    />
  );
}

/**
 * Keeps one heavy panel — a canvas, a graph, a code editor — from taking its page down (RCU-16,
 * #7820). Without it a failure in the panel climbs to the route's `error.tsx`, which replaces the
 * page and every unsaved edit on it.
 *
 * ```tsx
 * <PanelErrorBoundary what="the relationship graph">
 *   <GraphCanvas … />
 * </PanelErrorBoundary>
 * ```
 *
 * State the reader must not lose belongs *outside* the boundary. Give it a `key` when the panel
 * can be pointed at other data, so that choosing something else draws the panel again.
 */
export const PanelErrorBoundary = catchError(PanelError);
