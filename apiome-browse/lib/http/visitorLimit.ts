/**
 * Per-visitor limits for Browse's public routes (REL-9, #8097).
 *
 * Anyone can call the search routes and "Generate sample" without signing in, and each call costs a
 * database search or up to 256 KB of parsing. So each visitor's address has a request budget per route;
 * over it, the route answers {@link tooManyRequests}.
 *
 * Everything here is per process, like the Try It relay's limits (`lib/tryit/relayGuard.ts`).
 */

import {
  TokenBucketLimiter,
  positiveInteger,
  type HeaderReader,
  type LimitDecision,
} from '../tryit/relayGuard';
import { UNKNOWN_ADDRESS, callerAddress } from './callerAddress';

/** Default palette suggestions per minute from one address. The palette sends at most about 6 a second. */
export const DEFAULT_SUGGEST_PER_MINUTE = 300;

/** Default search pages per minute from one address. */
export const DEFAULT_SEARCH_PER_MINUTE = 120;

/** Default "Show all versions" lists per minute from one address. */
export const DEFAULT_HIT_VERSIONS_PER_MINUTE = 120;

/** Default generated sample bodies per minute from one address. */
export const DEFAULT_SAMPLE_PER_MINUTE = 60;

/** How many visitors' worth of requests the callers without an address may send together. */
export const UNKNOWN_ADDRESS_SHARE = 20;

/** What this module keeps on `globalThis`: Next bundles the proxy, the pages and the routes apart. */
interface SharedState {
  /** The search page's limiter: the page counts, `src/proxy.ts` looks. */
  searchPage?: VisitorLimiter;
  /** Whether a caller without an address has been logged. */
  unknownLogged?: boolean;
}

const STATE_KEY = '__apiomeBrowseVisitorLimits';

/** The shared state, created on first use. */
function state(): SharedState {
  const holder = globalThis as unknown as Record<string, SharedState | undefined>;
  return (holder[STATE_KEY] ??= {});
}

/** Log, once per process, that requests arrive without an address. */
function noteUnknownAddress(): void {
  const current = state();
  if (current.unknownLogged) return;
  current.unknownLogged = true;
  console.warn(
    '[browse] A request names no client address, so such visitors share one request limit. ' +
      'Have the reverse proxy set X-Forwarded-For.'
  );
}

/** One route's budget: a bucket per address, and one large bucket for the callers without an address. */
export class VisitorLimiter {
  private readonly known: TokenBucketLimiter;
  private readonly unknown: TokenBucketLimiter;

  /**
   * @param perMinute - Requests allowed per address and minute (also the burst size).
   * @param now - Clock in epoch milliseconds; injectable for tests.
   */
  constructor(perMinute: number, now?: () => number) {
    this.known = new TokenBucketLimiter(perMinute, undefined, now);
    this.unknown = new TokenBucketLimiter(perMinute * UNKNOWN_ADDRESS_SHARE, 1, now);
  }

  /** The limiter that holds an address's bucket. */
  private limiterOf(address: string): TokenBucketLimiter {
    return address === UNKNOWN_ADDRESS ? this.unknown : this.known;
  }

  /**
   * Count one request.
   *
   * @param headers - The request's headers.
   * @returns `allowed`, or the whole seconds until the next request is allowed.
   */
  take(headers: HeaderReader): LimitDecision {
    const address = callerAddress(headers);
    if (address === UNKNOWN_ADDRESS) noteUnknownAddress();
    return this.limiterOf(address).take(address);
  }

  /**
   * What {@link take} would answer, without counting a request.
   *
   * @param headers - The request's headers.
   * @returns The decision.
   */
  peek(headers: HeaderReader): LimitDecision {
    const address = callerAddress(headers);
    return this.limiterOf(address).peek(address);
  }
}

/**
 * A limiter whose budget the operator can set.
 *
 * @param variable - The environment variable with the requests per minute.
 * @param fallback - Used when it is unset or not a whole number of at least 1.
 * @returns The limiter.
 */
export function visitorLimiterFromEnv(variable: string, fallback: number): VisitorLimiter {
  return new VisitorLimiter(positiveInteger(process.env[variable], fallback));
}

/**
 * The search page's limiter (`BROWSE_SEARCH_PER_MINUTE`), one for the page and the proxy together.
 *
 * The page counts, because Next.js prefetches links to it without running it. Only the proxy can still
 * answer `429`, because a page has begun its response by the time it runs.
 *
 * @returns The limiter.
 */
export function searchPageLimiter(): VisitorLimiter {
  return (state().searchPage ??= visitorLimiterFromEnv('BROWSE_SEARCH_PER_MINUTE', DEFAULT_SEARCH_PER_MINUTE));
}

/** Forget the shared state. For tests. */
export function resetVisitorLimits(): void {
  delete (globalThis as unknown as Record<string, SharedState | undefined>)[STATE_KEY];
}

/**
 * The headers of a `429`.
 *
 * @param retryAfterSeconds - Seconds until the next request is allowed.
 * @returns `Retry-After`, and that no cache may store the answer.
 */
export function tooManyRequestsHeaders(retryAfterSeconds: number): Record<string, string> {
  return { 'Retry-After': String(retryAfterSeconds), 'Cache-Control': 'no-store' };
}

/**
 * The `429 Too Many Requests` a JSON route answers.
 *
 * @param retryAfterSeconds - Seconds until the next request is allowed.
 * @param detail - What the visitor is told.
 * @returns A `{ detail }` response with `Retry-After`.
 */
export function tooManyRequests(retryAfterSeconds: number, detail: string): Response {
  return Response.json({ detail }, { status: 429, headers: tooManyRequestsHeaders(retryAfterSeconds) });
}
