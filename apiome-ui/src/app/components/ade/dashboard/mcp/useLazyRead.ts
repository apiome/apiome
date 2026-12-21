'use client';

/**
 * One lazily-run, cached JSON read for a client panel (RCU-50, #7854).
 *
 * The MCP Insight tab used to run twelve near-identical effects on mount — one per view's data —
 * so opening the tab fired every read at once whether or not its view was ever opened. This hook
 * is that effect written once, with two differences: it runs only once `enabled` turns true (the
 * view was activated), and it remembers each URL's parsed result for the life of the component,
 * so switching back to a snapshot or a view never reads it again.
 */

import { useEffect, useRef, useState } from 'react';

/** What a panel renders from a {@link useLazyRead}. */
export interface LazyRead<T> {
  /** The parsed body, or `null` before it loads or after a failure. */
  data: T | null;
  /** True while the read for the current URL is in flight. */
  loading: boolean;
  /** The failure message for the current URL, or `null`. */
  error: string | null;
}

interface ReadState<T> extends LazyRead<T> {
  /** The URL this state describes; a state for another URL is never shown. */
  url: string | null;
}

/**
 * Read `url` once `enabled` is true, parse its JSON body, and cache the result by URL.
 *
 * A non-2xx answer surfaces the body's `error` string (else the status text); a `parse` that
 * throws surfaces its message. Failures are not cached, so a later change of URL and back reads
 * again. A `null` URL, or `enabled` false, reads nothing and reports an idle, empty state.
 *
 * @param url          The BFF URL to read, or `null` to read nothing (e.g. no snapshot selected).
 * @param enabled      Whether the panel that needs the data has been shown yet.
 * @param parse        Turns the JSON body into the panel's data; may throw on a malformed body.
 * @param fallbackError The message when the failure carries none.
 * @param reloadToken  Changing it drops the cache and re-reads the current URL (e.g. after a
 *   re-discovery that kept the component mounted). Defaults to `0`.
 * @returns The current URL's data, loading flag and error.
 */
export function useLazyRead<T>(
  url: string | null,
  enabled: boolean,
  parse: (body: unknown) => T,
  fallbackError: string,
  reloadToken: number = 0,
): LazyRead<T> {
  const [state, setState] = useState<ReadState<T>>({
    url: null,
    data: null,
    loading: false,
    error: null,
  });
  const cache = useRef(new Map<string, T>());
  const parseRef = useRef(parse);

  useEffect(() => {
    parseRef.current = parse;
  }, [parse]);

  // Declared before the read effect, so a new token empties the cache before the re-read runs.
  useEffect(() => {
    cache.current.clear();
  }, [reloadToken]);

  useEffect(() => {
    if (!enabled || !url) return;
    if (cache.current.has(url)) {
      setState({ url, data: cache.current.get(url) ?? null, loading: false, error: null });
      return;
    }
    let active = true;
    setState({ url, data: null, loading: true, error: null });
    (async () => {
      try {
        const res = await fetch(url, { credentials: 'include', cache: 'no-store' });
        const body = await res.json().catch(() => ({}));
        if (!res.ok) {
          const message = (body as { error?: unknown })?.error;
          throw new Error(typeof message === 'string' ? message : res.statusText);
        }
        const data = parseRef.current(body);
        cache.current.set(url, data);
        if (active) setState({ url, data, loading: false, error: null });
      } catch (e) {
        if (!active) return;
        const message = e instanceof Error && e.message ? e.message : fallbackError;
        setState({ url, data: null, loading: false, error: message });
      }
    })();
    return () => {
      active = false;
    };
  }, [url, enabled, fallbackError, reloadToken]);

  if (!enabled || !url) return { data: null, loading: false, error: null };
  if (state.url !== url) return { data: null, loading: true, error: null };
  return { data: state.data, loading: state.loading, error: state.error };
}
