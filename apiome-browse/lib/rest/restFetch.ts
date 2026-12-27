/**
 * How the Browse **server** calls apiome-rest (RCB-24, #7603).
 *
 * Every server-side call goes through {@link restFetch}, which gives it a deadline. Without one, a REST
 * API that accepts the connection and never answers holds the visitor's request for minutes.
 * Calls made in the visitor's browser do not belong here.
 */

import { DEFAULT_REST_API_BASE_URL } from '../security-headers';

/** Deadline of the reader-session calls: a page or a sign-in is waiting for a small answer. */
export const REST_SESSION_TIMEOUT_MS = 5_000;

/** Deadline of every other call, such as a document apiome-rest builds on request. */
export const REST_DOCUMENT_TIMEOUT_MS = 15_000;

/** What {@link restFetch} takes besides the usual `fetch` options. */
export interface RestFetchInit extends Omit<RequestInit, 'signal'> {
  /** Milliseconds until the call is aborted ({@link REST_DOCUMENT_TIMEOUT_MS} by default). */
  timeoutMs?: number;
  /** `fetch`, or a stand-in in tests. */
  fetchImpl?: typeof fetch;
}

/**
 * The REST root as the Browse server reaches it, ending in `/v1`: the internal address
 * (`APIOME_REST_INTERNAL_BASE_URL`, for example `http://rest:8000/v1` inside a container network) when
 * one is configured, else the browser-facing `NEXT_PUBLIC_REST_API_BASE_URL`, else the local default.
 *
 * @param env - The environment to read (`process.env` by default).
 * @returns The REST root.
 */
export function serverRestBase(env: Record<string, string | undefined> = process.env): string {
  return env.APIOME_REST_INTERNAL_BASE_URL || env.NEXT_PUBLIC_REST_API_BASE_URL || DEFAULT_REST_API_BASE_URL;
}

/**
 * Call apiome-rest with a deadline. It covers the whole call: reading the body rejects too once the
 * time is up, so read the body inside the same `try` as the call.
 *
 * @param url - The absolute URL, built on {@link serverRestBase}.
 * @param init - The `fetch` options, plus `timeoutMs` and `fetchImpl`.
 * @returns The response.
 * @throws DOMException `TimeoutError` when the time is up; `TypeError` when REST is unreachable.
 */
export function restFetch(
  url: string,
  { timeoutMs = REST_DOCUMENT_TIMEOUT_MS, fetchImpl = fetch, ...init }: RestFetchInit = {},
): Promise<Response> {
  return fetchImpl(url, { ...init, signal: AbortSignal.timeout(timeoutMs) });
}
