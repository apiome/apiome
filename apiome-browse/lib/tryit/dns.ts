/**
 * DNS for the Try It relay's guarded hops (RCB-7, #7586).
 *
 * `dns.lookup` holds one of the process's few libuv threadpool threads until the system resolver
 * gives up, so a visitor naming hosts whose DNS never answers could stall every other lookup,
 * including the database's. These functions ask the DNS servers over the event loop instead
 * (`dns.promises.Resolver`), with a timeout. That skips the hosts file, whose names are not public.
 * Server-only (`node:dns`).
 */

import type { LookupAddress, LookupOptions } from 'node:dns';
import { Resolver } from 'node:dns/promises';
import { isIP } from 'node:net';
import { isBlockedIp, SSRF_BLOCKED_CODE } from './relay';

/** First timeout for one DNS server, in milliseconds. */
const DNS_TIMEOUT_MS = 2_000;

/** Attempts per DNS server. */
const DNS_TRIES = 2;

/** The part of `dns.promises.Resolver` used here. */
export type AddressResolver = Pick<Resolver, 'resolve4' | 'resolve6'>;

/** Shape of the callback `net.connect`/`tls.connect` pass to a custom `lookup`. */
type LookupCallback = (
  err: NodeJS.ErrnoException | null,
  address: string | LookupAddress[],
  family?: number
) => void;

/**
 * Resolve a hostname to all of its IPv4 and IPv6 addresses.
 *
 * @param hostname - The host name.
 * @param resolver - The resolver to ask; a new one by default, so it uses the current DNS servers.
 * @returns The addresses, IPv4 first. Rejects when neither query has an answer.
 */
export async function resolveAllAddresses(
  hostname: string,
  resolver: AddressResolver = new Resolver({ timeout: DNS_TIMEOUT_MS, tries: DNS_TRIES })
): Promise<string[]> {
  const [v4, v6] = await Promise.allSettled([
    resolver.resolve4(hostname),
    resolver.resolve6(hostname),
  ]);
  // Most hosts have only one kind of address; the other query then fails.
  if (v4.status === 'rejected' && v6.status === 'rejected') throw v4.reason;
  return [
    ...(v4.status === 'fulfilled' ? v4.value : []),
    ...(v6.status === 'fulfilled' ? v6.value : []),
  ];
}

/**
 * A `dns.lookup`-compatible resolver that fails the connection when any resolved address is
 * blocked by the SSRF guard. Wired into the guarded agent's socket connect, it re-validates
 * resolution at connect time — the defense against DNS rebinding between check and connect.
 *
 * @param hostname - The host the socket connects to.
 * @param options - Node's lookup options; `all` and `family` are honored.
 * @param callback - Receives the addresses, or an error (`code` {@link SSRF_BLOCKED_CODE} for a
 *   blocked address).
 * @param resolve - Resolves the host; defaults to {@link resolveAllAddresses}.
 */
export function guardedLookup(
  hostname: string,
  options: LookupOptions,
  callback: LookupCallback,
  resolve: (hostname: string) => Promise<string[]> = resolveAllAddresses
): void {
  const fail = (err: NodeJS.ErrnoException) => callback(err, options.all ? [] : '');
  resolve(hostname).then((addresses) => {
    if (addresses.length === 0 || addresses.some((address) => isBlockedIp(address))) {
      fail(
        Object.assign(new Error('The target resolved to a blocked address (SSRF guard).'), {
          code: SSRF_BLOCKED_CODE,
        })
      );
      return;
    }
    const family = Number(String(options.family ?? 0).replace('IPv', ''));
    const list = addresses
      .map((address) => ({ address, family: isIP(address) }))
      .filter((entry) => family === 0 || entry.family === family);
    if (list.length === 0) {
      fail(Object.assign(new Error('No address of the requested family.'), { code: 'ENOTFOUND' }));
    } else if (options.all) {
      callback(null, list);
    } else {
      callback(null, list[0].address, list[0].family);
    }
  }, fail);
}
