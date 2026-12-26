/**
 * What the browser reports when a screen fails to draw — RCU-16 (#7820).
 *
 * The error pages send this to `POST /api/client-errors`, which writes it to the server's log under
 * the error id the reader sees. Both sides cut it with the same limits: the browser to keep the
 * request small, the server because it cannot trust the browser.
 */

/** Where the browser sends a report. */
export const CLIENT_ERROR_ENDPOINT = '/api/client-errors';

/** Most characters kept of each field. */
export const CLIENT_ERROR_LIMITS = {
  boundary: 80,
  name: 80,
  message: 500,
  path: 300,
  stack: 4000,
} as const;

/** One failure, as text. */
export type ClientErrorReport = Record<keyof typeof CLIENT_ERROR_LIMITS, string>;

/**
 * Cut a report to its limits. The path loses its query string and fragment, which can carry a
 * token or a search.
 *
 * @param raw The fields as received; anything that is not a string becomes empty.
 * @returns The report, with every field present.
 */
export function clipClientErrorReport(raw: Record<string, unknown>): ClientErrorReport {
  const clip = (field: keyof ClientErrorReport): string => {
    const value = raw[field];
    return typeof value === 'string' ? value.slice(0, CLIENT_ERROR_LIMITS[field]) : '';
  };
  return {
    boundary: clip('boundary'),
    name: clip('name'),
    message: clip('message'),
    path: clip('path').split(/[?#]/)[0],
    stack: clip('stack'),
  };
}
