'use client';

import { useMemo, useRef } from 'react';

/** What {@link useLatestRequest} returns. */
export interface LatestRequest {
  /**
   * Start a request, superseding every earlier one.
   *
   * @returns `isCurrent`: `true` while no later request has begun and nothing was invalidated.
   *   Ask it after each `await`, before writing the response into state.
   */
  begin: () => () => boolean;
  /** Supersede every request in flight without starting one (the subject went away). */
  invalidate: () => void;
}

/**
 * Keep only the newest response of a loader that can run again before it has answered (#7859).
 *
 * A loader that writes whatever arrives last shows a slow first response over a fast second
 * one: one project's rows under another project's header. Each run calls `begin()` and writes
 * its response only while the returned `isCurrent()` still holds.
 *
 * @returns A stable `{ begin, invalidate }` pair, safe in dependency lists.
 */
export function useLatestRequest(): LatestRequest {
  const sequence = useRef(0);
  return useMemo(
    () => ({
      begin: () => {
        sequence.current += 1;
        const mine = sequence.current;
        return () => sequence.current === mine;
      },
      invalidate: () => {
        sequence.current += 1;
      },
    }),
    []
  );
}
