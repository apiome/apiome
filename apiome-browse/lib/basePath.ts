/**
 * The Browse base path — RCB-13 (#7592).
 *
 * When Browse is hosted under a sub-path (`NEXT_PUBLIC_BASE_PATH=/browse`), Next prefixes only
 * `<Link>` and the router. Everything else — a `fetch` to an `/api/…` route, a plain `<a>` or
 * `<form action>`, an `<img>`, a URL copied to the clipboard, a metadata `<link rel="alternate">` —
 * must add the prefix itself. This module is the one place that does it, for client and server
 * code alike. It is framework-free so it is unit-testable under the Browse Vitest setup.
 *
 * `process.env.NEXT_PUBLIC_BASE_PATH` is read as a literal property access so Next inlines it into
 * the client bundle at build time.
 */

/**
 * Normalise a base path: `''` for the root, otherwise a leading `/` and no trailing `/`.
 *
 * @param raw - A configured base path such as `/browse`, `/browse/`, `browse` or `''`.
 * @returns The normalised base path, e.g. `/browse`, or `''`.
 */
export function normaliseBasePath(raw: string | undefined | null): string {
  const trimmed = (raw ?? '').trim().replace(/\/+$/, '');
  if (!trimmed) return '';
  return trimmed.startsWith('/') ? trimmed : `/${trimmed}`;
}

/**
 * The configured Browse base path.
 *
 * @returns `NEXT_PUBLIC_BASE_PATH`, normalised (`''` when Browse is served at the root).
 */
export function basePath(): string {
  return normaliseBasePath(process.env.NEXT_PUBLIC_BASE_PATH);
}

/**
 * Prefix a root-relative Browse path with the base path.
 *
 * @param path - A path starting with `/`, e.g. `/api/try-it` or `/tenant/acme`.
 * @param base - The base path to use; defaults to {@link basePath}. Tests pass it explicitly.
 * @returns The path under the base path, e.g. `/browse/api/try-it`.
 * @throws {Error} When `path` does not start with `/` — a relative or absolute URL is never prefixed.
 */
export function withBasePath(path: string, base: string = basePath()): string {
  if (!path.startsWith('/') || path.startsWith('//')) {
    throw new Error(`withBasePath expects a root-relative path, got "${path}"`);
  }
  return `${normaliseBasePath(base)}${path}`;
}

/**
 * The URL of a Browse API route (`/api/…`), under the base path. Use it for every `fetch` of an
 * internal route; the `no-restricted-syntax` ESLint rule rejects a bare `fetch('/api/…')`.
 *
 * @param path - The route path, starting with `/api/`.
 * @param base - The base path to use; defaults to {@link basePath}.
 * @returns The route URL under the base path.
 */
export function apiPath(path: string, base: string = basePath()): string {
  return withBasePath(path, base);
}

/** The subset of `Headers` {@link requestOrigin} reads (Next's `headers()` satisfies it). */
export interface OriginHeaders {
  get(name: string): string | null;
}

/**
 * The origin a request says it was addressed to: `X-Forwarded-Proto` and `X-Forwarded-Host` (as a
 * reverse proxy sets them) first, then `Host` over `http`. A client can send any of them, so this is only
 * the development fallback of `publicOrigin` (`lib/publicUrl.ts`, #7588); use that instead.
 *
 * Only the origin is returned, never the base path: for `metadataBase`, Next joins `metadataBase`'s path with every
 * metadata URL, and the metadata URLs already carry the base path through {@link withBasePath}.
 *
 * @param headers - The request's headers.
 * @returns The origin as a URL, or `undefined` when the request names no usable host.
 */
export function requestOrigin(headers: OriginHeaders): URL | undefined {
  const host =
    headers.get('x-forwarded-host')?.split(',')[0]?.trim() || headers.get('host')?.trim() || '';
  if (!host) return undefined;
  const proto = headers.get('x-forwarded-proto')?.split(',')[0]?.trim().toLowerCase();
  const scheme = proto === 'https' || proto === 'http' ? proto : 'http';
  try {
    const url = new URL(`${scheme}://${host}`);
    // A Host header carrying a path, a query or credentials is not a host: refuse it.
    const plainHost = url.pathname === '/' && !url.search && !url.hash && !url.username && !url.password;
    return plainHost ? new URL(url.origin) : undefined;
  } catch {
    return undefined;
  }
}
