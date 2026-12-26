'use client';

import * as React from 'react';

import { CLIENT_ERROR_ENDPOINT, clipClientErrorReport } from '@lib/client-error-report';

/**
 * The id Next gave an error thrown on the server. Next logs the error there with the same id.
 *
 * @param error What was thrown.
 * @returns The digest, or `null` for an error thrown in the browser.
 */
function serverDigest(error: unknown): string | null {
  const digest = (error as { digest?: unknown } | null | undefined)?.digest;
  return typeof digest === 'string' && digest ? digest : null;
}

/**
 * Send an error thrown in the browser to the server's log.
 *
 * @param error What was thrown; not always an `Error`.
 * @param boundary Which boundary caught it.
 * @returns The id it was logged under, or `null` when it was not logged (signed out, offline).
 *   Never throws: it runs while the page is already failing.
 */
async function logOnServer(error: unknown, boundary: string): Promise<string | null> {
  try {
    const { name, message, stack } =
      error instanceof Error ? error : { name: typeof error, message: String(error), stack: '' };
    const response = await fetch(CLIENT_ERROR_ENDPOINT, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(
        clipClientErrorReport({ boundary, name, message, stack, path: window.location.pathname }),
      ),
      // The reader may leave the broken page at once.
      keepalive: true,
    });
    if (!response.ok) return null;
    const { id } = (await response.json()) as { id?: unknown };
    return typeof id === 'string' ? id : null;
  } catch {
    return null;
  }
}

/**
 * The id under which the server's log holds an error, logging it there first if need be.
 *
 * @param error What was thrown.
 * @param boundary Which boundary caught it, for the log.
 * @returns The id, or `null` until (or unless) the error is in the log — an id that finds nothing
 *   is never shown.
 */
export function useErrorId(error: unknown, boundary: string): string | null {
  const digest = serverDigest(error);
  const [logged, setLogged] = React.useState<{ error: unknown; id: string | null } | null>(null);

  React.useEffect(() => {
    if (digest) return;
    let current = true;
    void logOnServer(error, boundary).then((id) => {
      if (current) setLogged({ error, id });
    });
    return () => {
      current = false;
    };
  }, [error, digest, boundary]);

  return digest ?? (logged && logged.error === error ? logged.id : null);
}
