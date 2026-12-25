/**
 * `POST /api/try-it` — the Try It CORS-safe relay route handler — SIM-3.2 (#4448).
 *
 * The browser cannot call arbitrary API hosts (CORS), so `sendViaProxy` (`lib/tryit/send.ts`)
 * posts composed Try It requests here and this handler relays them with undici. All policy and
 * pipeline logic lives in `lib/tryit/relay.ts` (framework-free, unit-tested); this module only
 * wires in the real network dependencies:
 *
 * - **DNS pre-check** via `node:dns` `lookup` with `all: true` — every resolved address is
 *   judged by the relay's IP guard before any connection is made.
 * - **Connect-time re-check** — the undici `Agent` used for guarded hops re-resolves inside the
 *   socket connect with the same guard, so a DNS-rebinding flip between the pre-check and the
 *   connect is also refused. The operator-configured mock origin uses a separate, unguarded
 *   agent (it is deployment infrastructure and often loopback in dev), and only when the hop
 *   matches that exact origin.
 * - **Allow-policy inputs** — the version's mock origin (env `APIOME_MOCK_PUBLIC_BASE_URL` +
 *   `mock_enabled`, mirroring the version page) and its declared spec `servers[]` are looked up
 *   server-side from the request's context slugs (`getTryItVersion`: one statement, remembered
 *   for 30 s), so the browser cannot forge the policy. When that lookup fails the relay answers
 *   503 with `Retry-After`.
 *
 * - **Abuse limits** (RCB-3, #7582) — the relay is public, so before it reads the version's policy
 *   it requires a POST from a Browse page (`Sec-Fetch-Site` / `Origin`), the page token minted
 *   when the version page rendered (`lib/tryit/relayToken.ts`), and a free slot in the per-client
 *   and per-version request buckets and the process-wide concurrency cap
 *   (`lib/tryit/relayGuard.ts`); a full bucket or cap answers 429 with `Retry-After`. Custom
 *   hosts are refused unless the operator sets `BROWSE_TRY_IT_CUSTOM_HOSTS=on`.
 *
 * - **Caller's address** (#7736) — the mock sees this process as the caller of every relayed
 *   request, so hops to the mock origin name the visitor in a signed header
 *   (`lib/tryit/clientAddress.ts`) and the mock limits each visitor on their own.
 *
 * Credential hygiene: nothing here logs URLs, headers, or bodies (query strings and headers can
 * carry credentials) — unexpected failures log the error message only. Request contents are
 * never persisted.
 */

import { lookup } from 'node:dns';
import type { LookupAddress, LookupOptions } from 'node:dns';
import { Agent, request as undiciRequest } from 'undici';
import type { Dispatcher } from 'undici';
import { DatabaseUnavailableError, unavailableProblem } from '../../../../lib/db/errors';
import { getTryItVersion } from '../../../../lib/db/tryIt';
import { buildMockBaseUrl } from '../../../../lib/mock/mockUrl';
import { withClientAddress } from '../../../../lib/tryit/clientAddress';
import {
  clientAddress,
  ConcurrencyGate,
  isSameOriginRequest,
  readTryItRelaySettings,
  TokenBucketLimiter,
} from '../../../../lib/tryit/relayGuard';
import { RELAY_TOKEN_HEADER, verifyRelayToken } from '../../../../lib/tryit/relayToken';
import {
  deriveAllowedSpecOrigins,
  executeRelay,
  isBlockedIp,
  parseRelayEnvelope,
  SSRF_BLOCKED_CODE,
  type RelayHttpRequest,
  type RelayRequest,
  type RelayPolicy,
} from '../../../../lib/tryit/relay';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

/** Shape of the callback `net.connect`/`tls.connect` pass to a custom `lookup`. */
type LookupCallback = (
  err: NodeJS.ErrnoException | null,
  address: string | LookupAddress[],
  family?: number
) => void;

/**
 * A `dns.lookup`-compatible resolver that fails the connection when any resolved address is
 * blocked by the SSRF guard. Wired into the guarded agent's socket connect, it re-validates
 * resolution at connect time — the defense against DNS rebinding between check and connect.
 */
function guardedLookup(hostname: string, options: LookupOptions, callback: LookupCallback): void {
  lookup(hostname, { ...options, all: true }, (err, addresses) => {
    if (err) {
      callback(err, options.all ? [] : '');
      return;
    }
    const list = addresses as LookupAddress[];
    if (list.length === 0 || list.some((entry) => isBlockedIp(entry.address))) {
      const blocked: NodeJS.ErrnoException = new Error(
        'The target resolved to a blocked address (SSRF guard).'
      );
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

/** Dispatcher for untrusted hops: every socket connect re-resolves through the SSRF guard. */
const guardedAgent = new Agent({ connect: { lookup: guardedLookup } });

/** Dispatcher for the operator-configured mock origin only (exempt from the IP guard). */
const mockOriginAgent = new Agent();

/** One HTTP exchange via undici, without following redirects (the relay follows manually). */
const relayHttpRequest: RelayHttpRequest = async (url, init) => {
  const response = await undiciRequest(url, {
    method: init.method as Dispatcher.HttpMethod,
    headers: init.headers,
    body: init.body ?? undefined,
    signal: init.signal,
    dispatcher: init.ipGuard ? guardedAgent : mockOriginAgent,
  });
  return {
    statusCode: response.statusCode,
    headers: response.headers,
    body: response.body,
  };
};

/** Resolve a hostname to all of its addresses for the relay's pre-connect SSRF check. */
function resolveAllAddresses(hostname: string): Promise<string[]> {
  return new Promise((resolvePromise, rejectPromise) => {
    lookup(hostname, { all: true }, (err, addresses) => {
      if (err) rejectPromise(err);
      else resolvePromise(addresses.map((entry) => entry.address));
    });
  });
}

/** JSON problem response (`{ detail }`), matching what `sendViaProxy` reads on refusals. */
function problem(status: number, detail: string): Response {
  return Response.json({ detail }, { status });
}

/** The version's mock origin, or null when the mock is disabled or the env value is unusable. */
function resolveMockOrigin(
  mockEnabled: boolean,
  tenantSlug: string,
  projectSlug: string,
  versionId: string
): string | null {
  if (!mockEnabled) return null;
  const mockPublicBaseUrl = process.env.APIOME_MOCK_PUBLIC_BASE_URL || 'http://localhost:8775';
  const mockBaseUrl = buildMockBaseUrl(mockPublicBaseUrl, tenantSlug, projectSlug, versionId);
  if (!mockBaseUrl) return null;
  try {
    return new URL(mockBaseUrl).origin;
  } catch {
    return null;
  }
}

/** `429 Too Many Requests` with the seconds to wait before the next request. */
function tooManyRequests(retryAfterSeconds: number, detail: string): Response {
  return Response.json(
    { detail },
    { status: 429, headers: { 'Retry-After': String(retryAfterSeconds) } }
  );
}

/** The operator's relay settings, read once per process. */
const settings = readTryItRelaySettings();

/** Requests per minute from one client address (RCB-3). */
const clientLimiter = new TokenBucketLimiter(settings.clientRequestsPerMinute);

/** Requests per minute to one version, from every client together (RCB-3). */
const versionLimiter = new TokenBucketLimiter(settings.versionRequestsPerMinute, 2_000);

/** Relayed requests running at once in this process (RCB-3). */
const concurrency = new ConcurrencyGate(settings.maxConcurrent);

/** Generous ceiling for the relay POST itself (envelope JSON around the 1MB body cap). */
const MAX_ENVELOPE_BYTES = 4 * 1024 * 1024;

/**
 * Relay one composed Try It request.
 *
 * Refusals (allow-policy, SSRF guard, unknown version) are HTTP 403 with `{ detail }`; invalid
 * envelopes are HTTP 400; every upstream outcome — including synthesized 502/504 gateway
 * failures — is HTTP 200 with the response envelope, per the contract in `send.ts`.
 */
export async function POST(request: Request): Promise<Response> {
  // RCB-3: only Browse's own pages may use the relay.
  if (!isSameOriginRequest(request.headers)) {
    return problem(403, 'The Try It relay only accepts requests from this site’s pages.');
  }
  // RCB-3: per client address, before anything is read or looked up.
  const visitorAddress = clientAddress(request.headers);
  const clientDecision = clientLimiter.take(visitorAddress);
  if (!clientDecision.allowed) {
    return tooManyRequests(
      clientDecision.retryAfterSeconds,
      'Too many Try It requests from your address. Wait a moment and send again.'
    );
  }

  const contentLength = Number(request.headers.get('content-length') ?? '0');
  if (Number.isFinite(contentLength) && contentLength > MAX_ENVELOPE_BYTES) {
    return problem(413, 'The relay request is too large.');
  }

  let raw: unknown;
  try {
    raw = await request.json();
  } catch {
    return problem(400, 'The relay request body is not valid JSON.');
  }

  const parsed = parseRelayEnvelope(raw);
  if (!parsed.ok) {
    return problem(400, parsed.detail);
  }
  const relayRequest = parsed.request;
  const { tenantSlug, projectSlug, versionSlug } = relayRequest.context;

  // RCB-3: the operator decides whether visitors may send to hosts of their own.
  if (relayRequest.target.kind === 'custom' && !settings.customHosts) {
    return problem(
      403,
      'This site does not relay requests to custom hosts. Pick the mock or a server the specification declares.'
    );
  }

  // RCB-3: the token the version page minted, bound to this version.
  const tokenCheck = verifyRelayToken(
    request.headers.get(RELAY_TOKEN_HEADER),
    relayRequest.context
  );
  if (tokenCheck !== 'valid') {
    return problem(
      403,
      tokenCheck === 'expired'
        ? 'This page’s Try It session has expired. Reload the page and send again.'
        : 'Send Try It requests from the version’s page. Reload the page and send again.'
    );
  }

  const versionDecision = versionLimiter.take(
    JSON.stringify([tenantSlug, projectSlug, versionSlug])
  );
  if (!versionDecision.allowed) {
    return tooManyRequests(
      versionDecision.retryAfterSeconds,
      'This API is receiving too many Try It requests. Wait a moment and send again.'
    );
  }

  if (!concurrency.tryAcquire()) {
    return tooManyRequests(1, 'The Try It relay is busy. Wait a moment and send again.');
  }
  try {
    return await relayForVersion(relayRequest, visitorAddress);
  } finally {
    concurrency.release();
  }
}

/**
 * Look up the version's policy and relay the request — the part of {@link POST} that runs inside
 * a concurrency slot.
 *
 * @param relayRequest - The validated envelope.
 * @param visitorAddress - The visitor's address, named to the mock.
 * @returns The relay's response.
 */
async function relayForVersion(
  relayRequest: RelayRequest,
  visitorAddress: string
): Promise<Response> {
  const { tenantSlug, projectSlug, versionSlug } = relayRequest.context;

  // Server-side allow-policy inputs; the browser only names the version, never the policy.
  // One statement, remembered for 30 s (DBP-1.27): `lib/db/tryIt.ts`.
  let version;
  try {
    version = await getTryItVersion(tenantSlug, projectSlug, versionSlug);
  } catch (err) {
    // The catalog could not be read: say so (503, retry) instead of refusing as "unknown version".
    if (err instanceof DatabaseUnavailableError) return unavailableProblem();
    throw err;
  }
  if (!version) {
    return problem(403, 'Unknown or unpublished API version.');
  }

  const policy: RelayPolicy = {
    mockOrigin: resolveMockOrigin(
      version.mock_enabled === true,
      tenantSlug,
      projectSlug,
      version.version_id
    ),
    specOrigins: deriveAllowedSpecOrigins(version.servers),
  };

  try {
    const outcome = await executeRelay(relayRequest, policy, {
      httpRequest: withClientAddress(relayHttpRequest, visitorAddress),
      resolve: resolveAllAddresses,
    });
    if (outcome.kind === 'refused') {
      return problem(403, outcome.detail);
    }
    return Response.json(outcome.envelope);
  } catch (err) {
    // Never log request contents — the message alone cannot carry the caller's credentials.
    console.error('[try-it] relay error:', err instanceof Error ? err.message : String(err));
    return problem(500, 'The Try It relay hit an unexpected error.');
  }
}
