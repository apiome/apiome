/**
 * Abuse limits for Browse's public Try It relay — RCB-3 (#7582).
 *
 * `POST /api/try-it` is reachable without a session, so on its own it would relay any caller's
 * traffic from Apiome's address. This module holds the checks the route applies before it reads
 * the version's policy or opens a connection:
 *
 * - {@link isSameOriginRequest} — the POST must come from a Browse page (`Sec-Fetch-Site:
 *   same-origin`, or an `Origin` naming this host).
 * - {@link TokenBucketLimiter} — requests per minute, one bucket per client address and one per
 *   version, answered `429` with `Retry-After` when empty. The per-address limits of every public
 *   route are built on it (`lib/http/visitorLimit.ts`).
 * - {@link ConcurrencyGate} — how many relayed requests one Browse process runs at once.
 * - {@link readTryItRelaySettings} — the operator's settings, including the switch for custom
 *   hosts (`BROWSE_TRY_IT_CUSTOM_HOSTS`, off unless set to `on`).
 *
 * The version-bound page token is `relayToken.ts`. Everything here is per process and
 * framework-free, so it is unit-tested without a server.
 */

/** The request header that carries the page token (`relayToken.ts`) to the relay. */
export const RELAY_TOKEN_HEADER = 'X-Apiome-Try-It-Token';

/** Default relayed requests per minute from one client address. */
export const DEFAULT_CLIENT_REQUESTS_PER_MINUTE = 30;

/** Default relayed requests per minute to one version, from every client together. */
export const DEFAULT_VERSION_REQUESTS_PER_MINUTE = 300;

/** Default relayed requests one Browse process runs at the same time. */
export const DEFAULT_MAX_CONCURRENT_RELAYS = 16;

/** The operator's Try It relay settings. */
export interface TryItRelaySettings {
  /** Whether a visitor may send to a URL of their own (`custom` targets). */
  customHosts: boolean;
  /** Relayed requests per minute from one client address. */
  clientRequestsPerMinute: number;
  /** Relayed requests per minute to one version. */
  versionRequestsPerMinute: number;
  /** Relayed requests running at once in this process. */
  maxConcurrent: number;
}

/**
 * Read a positive whole number from the environment.
 *
 * @param raw - The variable's value, or undefined when unset.
 * @param fallback - Used when the value is unset, not a whole number, or below 1.
 * @returns The number to use.
 */
export function positiveInteger(raw: string | undefined, fallback: number): number {
  if (raw === undefined || raw.trim() === '') return fallback;
  const value = Number(raw);
  return Number.isInteger(value) && value >= 1 ? value : fallback;
}

/**
 * The relay settings from the environment.
 *
 * - `BROWSE_TRY_IT_CUSTOM_HOSTS` — `on` lets visitors send to a URL of their own; anything else
 *   (and unset) keeps them to the version's mock and the servers its specification declares.
 * - `BROWSE_TRY_IT_CLIENT_PER_MINUTE` — per client address (default 30).
 * - `BROWSE_TRY_IT_VERSION_PER_MINUTE` — per version (default 300).
 * - `BROWSE_TRY_IT_MAX_CONCURRENT` — per process (default 16).
 *
 * @param env - The environment to read; defaults to `process.env`.
 * @returns The settings, with defaults for missing or unusable values.
 */
export function readTryItRelaySettings(
  env: Record<string, string | undefined> = process.env
): TryItRelaySettings {
  return {
    customHosts: env.BROWSE_TRY_IT_CUSTOM_HOSTS?.trim().toLowerCase() === 'on',
    clientRequestsPerMinute: positiveInteger(
      env.BROWSE_TRY_IT_CLIENT_PER_MINUTE,
      DEFAULT_CLIENT_REQUESTS_PER_MINUTE
    ),
    versionRequestsPerMinute: positiveInteger(
      env.BROWSE_TRY_IT_VERSION_PER_MINUTE,
      DEFAULT_VERSION_REQUESTS_PER_MINUTE
    ),
    maxConcurrent: positiveInteger(env.BROWSE_TRY_IT_MAX_CONCURRENT, DEFAULT_MAX_CONCURRENT_RELAYS),
  };
}

/** Request headers, as a route handler sees them. */
export interface HeaderReader {
  get(name: string): string | null;
}

/**
 * Whether a relay POST was sent by a page of this site.
 *
 * Browsers send `Sec-Fetch-Site` on every fetch; when it is present it decides (`same-origin`
 * only). Older browsers send only `Origin`, which must then name the host the request was sent
 * to (`X-Forwarded-Host` first, as set by a reverse proxy, then `Host`). A request with neither
 * header — a script, not a browser — is refused.
 *
 * This keeps other sites from using a visitor's browser as a relay client. It does not stop a
 * script that forges the headers; the page token and the rate limits do that.
 *
 * @param headers - The relay request's headers.
 * @returns True when the request comes from this site.
 */
export function isSameOriginRequest(headers: HeaderReader): boolean {
  const site = headers.get('sec-fetch-site');
  if (site !== null) return site.trim().toLowerCase() === 'same-origin';

  const origin = headers.get('origin');
  if (!origin) return false;
  const host =
    headers.get('x-forwarded-host')?.split(',')[0]?.trim() || headers.get('host')?.trim() || '';
  if (!host) return false;
  try {
    return new URL(origin).host.toLowerCase() === host.toLowerCase();
  } catch {
    return false;
  }
}

/** A limiter's answer. */
export type LimitDecision = { allowed: true } | { allowed: false; retryAfterSeconds: number };

/** One key's bucket. */
interface Bucket {
  /** Requests still allowed now (fractional while refilling). */
  tokens: number;
  /** Epoch milliseconds of the last refill. */
  updatedAt: number;
}

/**
 * Requests-per-minute limiter: one token bucket per key (a client address, a version).
 *
 * A bucket holds up to `perMinute` requests and refills evenly over a minute, so a visitor can
 * send a burst and then a steady stream. At most `maxKeys` buckets are kept; the least recently
 * used one is dropped first (it starts full again if that key returns).
 */
export class TokenBucketLimiter {
  private readonly buckets = new Map<string, Bucket>();

  /**
   * @param perMinute - Requests allowed per key and minute (also the burst size).
   * @param maxKeys - Most keys remembered at once.
   * @param now - Clock in epoch milliseconds; injectable for tests.
   */
  constructor(
    private readonly perMinute: number,
    private readonly maxKeys = 10_000,
    private readonly now: () => number = Date.now
  ) {}

  /**
   * Take one request from a key's bucket.
   *
   * @param key - The client address or version the request is counted against.
   * @returns `allowed`, or the whole seconds until the next request is allowed.
   */
  take(key: string): LimitDecision {
    const bucket = this.refilled(key);

    // Re-insert so Map order is least recently used first.
    this.buckets.delete(key);
    this.buckets.set(key, bucket);
    while (this.buckets.size > this.maxKeys) {
      const oldest = this.buckets.keys().next().value as string;
      this.buckets.delete(oldest);
    }

    const decision = this.decide(bucket);
    if (decision.allowed) bucket.tokens -= 1;
    return decision;
  }

  /**
   * What {@link take} would answer for a key now. Takes nothing and remembers nothing.
   *
   * @param key - The client address or version.
   * @returns `allowed`, or the whole seconds until the next request is allowed.
   */
  peek(key: string): LimitDecision {
    return this.decide(this.refilled(key));
  }

  /** A key's bucket as it is now: refilled since its last request, full for a new key. */
  private refilled(key: string): Bucket {
    const now = this.now();
    const previous = this.buckets.get(key);
    const tokens = previous
      ? Math.min(this.perMinute, previous.tokens + ((now - previous.updatedAt) * this.perMinute) / 60_000)
      : this.perMinute;
    return { tokens, updatedAt: now };
  }

  /** Whether a bucket has a request left, or how long until it does. */
  private decide(bucket: Bucket): LimitDecision {
    if (bucket.tokens >= 1) return { allowed: true };
    const seconds = ((1 - bucket.tokens) * 60) / this.perMinute;
    return { allowed: false, retryAfterSeconds: Math.max(1, Math.ceil(seconds)) };
  }

  /** Forget every bucket. For tests. */
  clear(): void {
    this.buckets.clear();
  }
}

/**
 * Caps how many relayed requests run at once. A caller that gets a slot must release it when
 * its request ends, whatever the outcome.
 */
export class ConcurrencyGate {
  private running = 0;

  /** @param max - Most requests running at once. */
  constructor(private readonly max: number) {}

  /**
   * Take a slot if one is free.
   *
   * @returns True when the caller may run (and must {@link release} afterwards).
   */
  tryAcquire(): boolean {
    if (this.running >= this.max) return false;
    this.running += 1;
    return true;
  }

  /** Give back a slot taken with {@link tryAcquire}. */
  release(): void {
    this.running = Math.max(0, this.running - 1);
  }

  /** Requests running now. */
  get inUse(): number {
    return this.running;
  }
}
