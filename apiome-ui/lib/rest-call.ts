/**
 * The one way a proxy route builds an apiome-rest URL from request values (RCU-37, #7841).
 *
 * A route that writes `${base}/catalog/${tenantSlug}/${itemId}` lets the caller choose the REST
 * path: `itemId = "x/../../tenants/acme/repositories"` is collapsed by URL parsing to
 * `/v1/tenants/acme/repositories`, and `?` starts a query string. The call then goes out under
 * the caller's own token, to a REST route no browser session was meant to reach.
 *
 * So a path is given here as a **list of segments**, never as a string, and every segment that
 * came from the request is checked and encoded:
 *
 * - `.` and `..` are refused — `encodeURIComponent('..')` is still `..`.
 * - A `/` or `\` inside one segment is refused. Encoding it to `%2F` is not enough: the REST
 *   server decodes the path before it routes, so `a%2Fsource` would be read as two segments.
 * - Everything else is percent-encoded, so `?` and `#` stay part of the segment.
 * - An id that is a UUID is given as `uuid(value)` and refused unless it is one.
 *
 * A refused path never reaches apiome-rest: {@link restCall} answers with a `400` it makes
 * itself, shaped like a REST refusal (`{ detail }`), so a route's existing error handling
 * passes it on unchanged.
 */

import { getRestApiBaseUrl } from '@lib/rest-auth';

/** What a refused path says to the browser. It names no value, since the value is the attack. */
export const UNSAFE_REST_PATH_MESSAGE = 'Invalid request path';

/** One path segment: a string, or a value that must be a UUID (see {@link uuid}). */
export type RestSegment = string | { readonly uuid: unknown };

/** A query string's values; `undefined` and `null` entries are left out. */
export type RestQuery =
  | URLSearchParams
  | Readonly<Record<string, string | number | boolean | null | undefined>>;

/** Thrown by {@link restUrl} for a path that must not be sent. */
export class UnsafeRestPathError extends Error {
  constructor() {
    super(UNSAFE_REST_PATH_MESSAGE);
    this.name = 'UnsafeRestPathError';
  }
}

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Control characters, and the two separators a single segment may never hold. */
const FORBIDDEN_IN_SEGMENT = /[/\\\u0000-\u001f\u007f]/;

/**
 * Whether a value is a UUID in its canonical 8-4-4-4-12 form (any version, either case).
 *
 * @param value The value to test.
 * @returns True for a UUID string.
 */
export function isUuid(value: unknown): value is string {
  return typeof value === 'string' && UUID_PATTERN.test(value);
}

/**
 * Mark a path segment as an id that must be a UUID.
 *
 * @param value The id from the request (a route param, a query value or a body field).
 * @returns The segment; {@link restUrl} refuses the path unless `value` is a UUID.
 */
export function uuid(value: unknown): RestSegment {
  return { uuid: value };
}

/**
 * Whether one string may be sent as a single path segment.
 *
 * @param value The candidate segment, not yet encoded.
 * @returns False for a non-string, an empty string, `.`, `..`, or a string holding `/`, `\` or a
 *   control character.
 */
export function isSafeRestSegment(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    value !== '' &&
    value !== '.' &&
    value !== '..' &&
    !FORBIDDEN_IN_SEGMENT.test(value)
  );
}

/**
 * Check and percent-encode one path segment.
 *
 * @param segment The segment, as a string or as `uuid(value)`.
 * @returns The encoded segment.
 * @throws UnsafeRestPathError when the segment must not be sent.
 */
export function encodeRestSegment(segment: RestSegment): string {
  if (typeof segment === 'object' && segment !== null) {
    if (!isUuid(segment.uuid)) throw new UnsafeRestPathError();
    return segment.uuid.toLowerCase();
  }
  if (!isSafeRestSegment(segment)) throw new UnsafeRestPathError();
  return encodeURIComponent(segment);
}

/**
 * Serialize a query, leaving out the entries with no value.
 *
 * @param query The query values, or none.
 * @returns `?a=b&c=d`, or an empty string when nothing is left.
 */
export function restQueryString(query?: RestQuery | null): string {
  if (!query) return '';
  const params =
    query instanceof URLSearchParams ? query : new URLSearchParams();
  if (!(query instanceof URLSearchParams)) {
    for (const [name, value] of Object.entries(query)) {
      if (value !== undefined && value !== null) params.set(name, String(value));
    }
  }
  const text = params.toString();
  return text ? `?${text}` : '';
}

/**
 * Build an absolute apiome-rest URL from path segments.
 *
 * @param path The segments below the base URL, e.g. `['catalog', tenantSlug, uuid(itemId)]`.
 * @param query The query values, or none.
 * @param baseUrl The REST base URL; the runtime one ({@link getRestApiBaseUrl}) when omitted.
 * @returns The URL.
 * @throws UnsafeRestPathError when a segment must not be sent, or when there are no segments.
 */
export function restUrl(
  path: readonly RestSegment[],
  query?: RestQuery | null,
  baseUrl?: string
): string {
  const base = (baseUrl ?? getRestApiBaseUrl()).replace(/\/+$/, '');
  return `${base}${restPath(path, query)}`;
}

/**
 * Build a REST path (below the base URL) from path segments, for the helpers that take one as a
 * string (`proxyRestGet(user, path)`).
 *
 * @param path The segments, e.g. `['slate', 'sites', siteId, 'releases']`.
 * @param query The query values, or none.
 * @returns The path with a leading slash, e.g. `/slate/sites/s1/releases?limit=5`.
 * @throws UnsafeRestPathError when a segment must not be sent, or when there are no segments.
 */
export function restPath(path: readonly RestSegment[], query?: RestQuery | null): string {
  if (path.length === 0) throw new UnsafeRestPathError();
  return `/${path.map(encodeRestSegment).join('/')}${restQueryString(query)}`;
}

/**
 * Whether a REST path given as a string holds a `.` or `..` segment before its query string.
 *
 * For the older helpers that still take a path string: a dot segment in it would be collapsed
 * by URL parsing and retarget the call.
 *
 * @param path A path such as `/slate/sites/x/releases?environmentId=y`.
 * @returns True when the path must not be sent.
 */
export function hasDotSegment(path: string): boolean {
  const [pathname] = path.split(/[?#]/, 1);
  return pathname.split(/[/\\]/).some((segment) => {
    const plain = segment.replace(/%2e/gi, '.');
    return plain === '.' || plain === '..';
  });
}

/** The refusal {@link restCall} answers with instead of calling apiome-rest. */
export function unsafeRestPathResponse(): Response {
  return new Response(JSON.stringify({ detail: UNSAFE_REST_PATH_MESSAGE }), {
    status: 400,
    headers: { 'Content-Type': 'application/json' },
  });
}

/** What {@link restCall} takes. */
export interface RestCallOptions {
  /** The HTTP method; `GET` when omitted. */
  method?: string;
  /** The path segments below the base URL. Request values go in as segments, never joined. */
  path: readonly RestSegment[];
  /** The query values, or none. Give names the route chose, not the browser's raw query string. */
  query?: RestQuery | null;
  /**
   * The request body. A string (or another `BodyInit`) is sent as it is; a plain object or an
   * array is sent as JSON.
   */
  body?: unknown;
  /** The request headers, usually `createRestAuthHeaders(user)`. */
  headers?: HeadersInit;
  /** Aborts the call. */
  signal?: AbortSignal | null;
  /** The fetch cache mode. */
  cache?: RequestCache;
  /** How a redirect is handled; `follow` when omitted. */
  redirect?: RequestRedirect;
  /** The REST base URL; the runtime one when omitted. */
  baseUrl?: string;
}

/**
 * Whether a body is a plain object or an array, to be sent as JSON.
 *
 * @param body The body given to {@link restCall}.
 * @returns True when the body is to be serialized.
 */
function isJsonValue(body: unknown): boolean {
  if (Array.isArray(body)) return true;
  if (body === null || typeof body !== 'object') return false;
  const prototype = Object.getPrototypeOf(body);
  return prototype === Object.prototype || prototype === null;
}

/**
 * Call apiome-rest at a path built from segments.
 *
 * @param options The method, path segments, query, body, headers and signal.
 * @returns The REST response — or, for a path that must not be sent, a `400` with
 *   `{ detail: 'Invalid request path' }` made here, without any call to apiome-rest.
 * @throws Whatever `fetch` throws when apiome-rest cannot be reached.
 */
export async function restCall(options: RestCallOptions): Promise<Response> {
  let url: string;
  try {
    url = restUrl(options.path, options.query, options.baseUrl);
  } catch (error) {
    if (error instanceof UnsafeRestPathError) return unsafeRestPathResponse();
    throw error;
  }
  const init: RequestInit = { method: options.method ?? 'GET' };
  if (options.headers !== undefined) init.headers = options.headers;
  if (options.signal) init.signal = options.signal;
  if (options.cache !== undefined) init.cache = options.cache;
  if (options.redirect !== undefined) init.redirect = options.redirect;
  if (options.body !== undefined && options.body !== null) {
    init.body = isJsonValue(options.body)
      ? JSON.stringify(options.body)
      : (options.body as BodyInit);
  }
  return fetch(url, init);
}

/**
 * Build an absolute apiome-rest URL, or `null` for a path that must not be sent.
 *
 * For callers that hand a URL string to another helper (a paged list, a job follower) and so
 * cannot use {@link restCall}.
 *
 * @param path The segments below the base URL.
 * @param query The query values, or none.
 * @param baseUrl The REST base URL; the runtime one when omitted.
 * @returns The URL, or `null` when a segment must not be sent.
 */
export function safeRestUrl(
  path: readonly RestSegment[],
  query?: RestQuery | null,
  baseUrl?: string
): string | null {
  try {
    return restUrl(path, query, baseUrl);
  } catch (error) {
    if (error instanceof UnsafeRestPathError) return null;
    throw error;
  }
}
