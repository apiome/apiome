/**
 * The address a request is counted against (REL-9, #8097). Every per-visitor limit reads it here.
 *
 * A proxy that appends to `X-Forwarded-For` writes the address it saw at the **right**, after
 * whatever the caller sent. So the address is counted from the right: with
 * `APIOME_TRUSTED_PROXY_HOPS` proxies (default 1) in front of Browse, it is the entry that many
 * places from the end. The same setting and rule as apiome-ui's `lib/auth/client-ip.ts`.
 *
 * With no proxy in front at all, every header is the caller's own, and no limit by address holds.
 *
 * Server-only (`node:net`).
 */

import { subscribe } from 'node:diagnostics_channel';
import type { IncomingMessage } from 'node:http';
import { isIP } from 'node:net';
import type { HeaderReader } from '../tryit/relayGuard';

/** What {@link callerAddress} answers for a request that names no address. */
export const UNKNOWN_ADDRESS = 'unknown';

/** Proxies assumed in front of Browse when `APIOME_TRUSTED_PROXY_HOPS` is unset or unusable. */
export const DEFAULT_TRUSTED_PROXY_HOPS = 1;

/**
 * How many proxies in front of Browse add an entry to `X-Forwarded-For`.
 *
 * @returns `APIOME_TRUSTED_PROXY_HOPS` when it is a whole number of at least 1, else the default.
 */
function trustedProxyHops(): number {
  const raw = process.env.APIOME_TRUSTED_PROXY_HOPS?.trim() ?? '';
  return /^\d+$/.test(raw) && Number(raw) >= 1 ? Number(raw) : DEFAULT_TRUSTED_PROXY_HOPS;
}

/**
 * The IP address in one header entry. Some proxies add the caller's port (`203.0.113.7:51234`,
 * `[2001:db8::1]:51234`), which changes with every connection, so it is dropped.
 *
 * @param entry - The entry, or null when there is none.
 * @returns The address, or null when the entry does not hold one.
 */
function ipOf(entry: string | null | undefined): string | null {
  const text = entry?.trim() ?? '';
  const address = /^\[([^\]]+)\](?::\d+)?$/.exec(text)?.[1] ?? /^([\d.]+):\d+$/.exec(text)?.[1] ?? text;
  return isIP(address) ? address.toLowerCase() : null;
}

/**
 * The address a request is counted against.
 *
 * @param headers - The request's headers.
 * @returns The `X-Forwarded-For` entry {@link trustedProxyHops} places from the right (the first one
 *   when there are fewer), or `X-Real-IP` when that header is missing, or {@link UNKNOWN_ADDRESS}.
 */
export function callerAddress(headers: HeaderReader): string {
  const entries = (headers.get('x-forwarded-for') ?? '')
    .split(',')
    .map((entry) => entry.trim())
    .filter(Boolean);
  const counted =
    entries.length > 0 ? entries[Math.max(0, entries.length - trustedProxyHops())] : headers.get('x-real-ip');
  return ipOf(counted) ?? UNKNOWN_ADDRESS;
}

/**
 * Keep a missing `X-Forwarded-For` recognisable.
 *
 * Next.js fills a missing one with the address of the connection, which behind a proxy that sends none is
 * the proxy: every visitor would then share one visitor's limit. An empty header is left alone, and
 * {@link callerAddress} reads it as "none".
 *
 * @param message - What Node publishes on `http.server.request.start`, before Next.js sees the request.
 */
export function markMissingAddress(message: unknown): void {
  const { headers } = (message as { request: IncomingMessage }).request;
  headers['x-forwarded-for'] ??= '';
}

/** Apply {@link markMissingAddress} to every request of this process. Called once, at startup. */
export function watchForMissingAddresses(): void {
  subscribe('http.server.request.start', markMissingAddress);
}
