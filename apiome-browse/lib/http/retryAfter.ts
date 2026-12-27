/** Wait used when a `429` does not say how long, in milliseconds. */
const DEFAULT_WAIT_MS = 1_000;

/** Longest wait a `Retry-After` can ask of a page that retries by itself, in milliseconds. */
const MAX_WAIT_MS = 60_000;

/**
 * How long to wait before asking again.
 *
 * @param value - The `Retry-After` header in seconds, or null when there is none.
 * @returns Milliseconds: between 1 second and 1 minute.
 */
export function retryAfterMs(value: string | null): number {
  const seconds = Number(value);
  if (!Number.isFinite(seconds) || seconds < 1) return DEFAULT_WAIT_MS;
  return Math.min(seconds * 1_000, MAX_WAIT_MS);
}
