/**
 * A reachability probe for a user-supplied HTTPS URL that cannot be pointed inside the network
 * (RCU-38, #7842).
 *
 * `POST /api/repositories/test-public-url` asks the server whether a clone URL answers. Fetching
 * a URL a user typed is server-side request forgery unless every hop is checked, so this probe:
 *
 * - **checks the host of every hop** with the Try It relay's guard ({@link guardTargetHost}): a
 *   host that is, or resolves to, a private, loopback, link-local (cloud metadata), CGNAT or other
 *   non-public address is refused before anything is sent;
 * - **re-checks at connect time**: the socket resolves the name again through
 *   {@link guardedLookup}, so a DNS answer that flips between the check and the connect is refused
 *   too;
 * - **follows redirects by hand**, at most {@link PROBE_MAX_REDIRECTS} of them, and only to
 *   `https:` URLs, each checked like the first;
 * - **gives up after {@link PROBE_TIMEOUT_MS}** for the whole exchange, every hop included;
 * - **reads no body**: only the status comes back, and a refusal says nothing about what is
 *   behind the address, so the answer is no oracle for internal hosts and ports.
 *
 * Framework-free: the transport and the resolver are injectable, so tests drive it without a
 * network.
 */

import { lookup } from 'node:dns';
import type { LookupAddress, LookupOptions } from 'node:dns';
import { request as httpsRequest } from 'node:https';

import { guardTargetHost, isBlockedIp, SSRF_BLOCKED_CODE } from './tryit/relay';

/** Whole-exchange time budget, every redirect hop included. */
export const PROBE_TIMEOUT_MS = 12_000;

/** Redirect hops followed before the probe gives up. */
export const PROBE_MAX_REDIRECTS = 5;

/** The `User-Agent` the probe sends. */
export const PROBE_USER_AGENT = 'Apiome-RepositoryUrlTest/1.0';

/** Said when a hop's host is not a public address. Deliberately the same for every such host. */
export const PROBE_REFUSED_MESSAGE =
  'This URL points at a private or internal address, which Apiome does not contact.';

/** Said when a redirect leaves HTTPS. */
export const PROBE_NOT_HTTPS_MESSAGE = 'The URL redirected to a non-HTTPS address, which Apiome does not follow.';

/** Said when the redirect chain is longer than {@link PROBE_MAX_REDIRECTS}. */
export const PROBE_TOO_MANY_REDIRECTS_MESSAGE = 'The URL redirected too many times.';

/** Said when the host could not be reached, resolved, or did not answer in time. */
export const PROBE_UNREACHABLE_MESSAGE = 'Could not reach this URL (network error or timeout).';

const REDIRECT_STATUSES = new Set([301, 302, 303, 307, 308]);

/** What one hop answered: its status and, for a redirect, where it points. */
export interface ProbeHop {
  status: number;
  location: string | null;
}

/**
 * Sends one request without following redirects and without reading the body.
 *
 * @param url The hop's URL (already checked).
 * @param init The method, headers and the exchange's abort signal.
 * @returns The hop's status and `Location` header.
 */
export type ProbeTransport = (
  url: URL,
  init: { method: 'HEAD' | 'GET'; headers: Record<string, string>; signal: AbortSignal }
) => Promise<ProbeHop>;

/** Injectable seams of {@link probeHttpsUrl}; production uses the defaults. */
export interface ProbeDeps {
  /** One request; defaults to {@link httpsTransport}. */
  transport?: ProbeTransport;
  /** Resolves a hostname to all of its addresses; defaults to `dns.lookup` with `all: true`. */
  resolve?: (hostname: string) => Promise<string[]>;
  /** Whole-exchange budget in ms; defaults to {@link PROBE_TIMEOUT_MS}. */
  timeoutMs?: number;
}

/** The probe's outcome. */
export type ProbeResult =
  /** The final hop answered with this status. */
  | { kind: 'response'; status: number }
  /** A hop was refused (private host, non-HTTPS redirect, too many redirects). */
  | { kind: 'refused'; message: string }
  /** The host could not be resolved or reached in time. */
  | { kind: 'unreachable'; message: string };

/** Shape of the callback `net.connect` / `tls.connect` pass to a custom `lookup`. */
type LookupCallback = (
  err: NodeJS.ErrnoException | null,
  address: string | LookupAddress[],
  family?: number
) => void;

/**
 * A `dns.lookup`-compatible resolver that fails the connection when any resolved address is
 * blocked: the connect-time half of the guard, against DNS rebinding.
 *
 * @param hostname The host the socket connects to.
 * @param options Node's lookup options.
 * @param callback Receives the addresses, or an error whose `code` is {@link SSRF_BLOCKED_CODE}.
 */
export function guardedLookup(hostname: string, options: LookupOptions, callback: LookupCallback): void {
  lookup(hostname, { ...options, all: true }, (err, addresses) => {
    if (err) {
      callback(err, options.all ? [] : '');
      return;
    }
    const list = addresses as LookupAddress[];
    if (list.length === 0 || list.some((entry) => isBlockedIp(entry.address))) {
      const blocked: NodeJS.ErrnoException = new Error('The target resolved to a blocked address (SSRF guard).');
      blocked.code = SSRF_BLOCKED_CODE;
      callback(blocked, options.all ? [] : '');
      return;
    }
    if (options.all) {
      callback(null, list);
    } else {
      callback(null, list[0].address, list[0].family);
    }
  });
}

/**
 * Resolve a hostname to every address it has.
 *
 * @param hostname The host.
 * @returns Its addresses.
 */
function resolveAllAddresses(hostname: string): Promise<string[]> {
  return new Promise((resolvePromise, rejectPromise) => {
    lookup(hostname, { all: true }, (err, addresses) => {
      if (err) rejectPromise(err);
      else resolvePromise(addresses.map((entry) => entry.address));
    });
  });
}

/**
 * The production transport: one `node:https` request through {@link guardedLookup}. The body is
 * discarded unread (the socket is destroyed as soon as the status is known).
 *
 * @param url The hop's URL.
 * @param init Method, headers and abort signal.
 * @returns The hop's status and `Location`.
 */
export const httpsTransport: ProbeTransport = (url, init) =>
  new Promise((resolvePromise, rejectPromise) => {
    const req = httpsRequest(
      url,
      { method: init.method, headers: init.headers, signal: init.signal, lookup: guardedLookup },
      (res) => {
        const location = res.headers.location;
        resolvePromise({ status: res.statusCode ?? 0, location: typeof location === 'string' ? location : null });
        res.destroy();
      }
    );
    req.on('error', rejectPromise);
    req.end();
  });

/**
 * Whether an error came from the connect-time guard.
 *
 * @param err What the transport threw.
 * @returns `true` for an SSRF block, also when wrapped in `cause`.
 */
function isSsrfBlocked(err: unknown): boolean {
  for (let current: unknown = err; current && typeof current === 'object'; ) {
    if ((current as { code?: unknown }).code === SSRF_BLOCKED_CODE) return true;
    current = (current as { cause?: unknown }).cause;
  }
  return false;
}

/**
 * Probe one already-checked URL: `HEAD`, and `GET` of a single byte when the server refuses
 * `HEAD` (405 / 501).
 *
 * @param url The hop's URL.
 * @param transport The transport.
 * @param signal The exchange's abort signal.
 * @returns The hop's answer.
 */
async function probeHop(url: URL, transport: ProbeTransport, signal: AbortSignal): Promise<ProbeHop> {
  const hop = await transport(url, { method: 'HEAD', headers: { 'User-Agent': PROBE_USER_AGENT }, signal });
  if (hop.status !== 405 && hop.status !== 501) return hop;
  return transport(url, {
    method: 'GET',
    headers: { 'User-Agent': PROBE_USER_AGENT, Range: 'bytes=0-0' },
    signal,
  });
}

/**
 * Ask whether an HTTPS URL answers, with every hop guarded (see the module header).
 *
 * @param rawUrl The URL the user typed.
 * @param deps Injectable transport, resolver and time budget.
 * @returns The final status, a refusal, or "unreachable".
 */
export async function probeHttpsUrl(rawUrl: string, deps: ProbeDeps = {}): Promise<ProbeResult> {
  const transport = deps.transport ?? httpsTransport;
  const resolve = deps.resolve ?? resolveAllAddresses;
  const signal = AbortSignal.timeout(deps.timeoutMs ?? PROBE_TIMEOUT_MS);

  let url: URL;
  try {
    url = new URL(rawUrl);
  } catch {
    return { kind: 'refused', message: 'Invalid URL format.' };
  }

  for (let hops = 0; ; hops += 1) {
    if (url.protocol !== 'https:') return { kind: 'refused', message: PROBE_NOT_HTTPS_MESSAGE };
    const verdict = await guardTargetHost(url.hostname, resolve);
    if (!verdict.ok) {
      return verdict.refused
        ? { kind: 'refused', message: PROBE_REFUSED_MESSAGE }
        : { kind: 'unreachable', message: PROBE_UNREACHABLE_MESSAGE };
    }

    let hop: ProbeHop;
    try {
      hop = await probeHop(url, transport, signal);
    } catch (err) {
      return isSsrfBlocked(err)
        ? { kind: 'refused', message: PROBE_REFUSED_MESSAGE }
        : { kind: 'unreachable', message: PROBE_UNREACHABLE_MESSAGE };
    }

    if (!REDIRECT_STATUSES.has(hop.status) || !hop.location) {
      return { kind: 'response', status: hop.status };
    }
    if (hops >= PROBE_MAX_REDIRECTS) return { kind: 'refused', message: PROBE_TOO_MANY_REDIRECTS_MESSAGE };
    try {
      url = new URL(hop.location, url);
    } catch {
      return { kind: 'unreachable', message: PROBE_UNREACHABLE_MESSAGE };
    }
  }
}
