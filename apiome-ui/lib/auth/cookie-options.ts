import { registrableDomain } from './registrable-domain';

/** Where a login lands when no (valid) callbackUrl was requested. */
export const DEFAULT_LOGIN_LANDING = '/ade';

const TRUSTED_URL_ENVS = [
  'BETTER_AUTH_URL',
  'NEXT_PUBLIC_STUDIO_URL',
  'NEXT_PUBLIC_MAIN_APP_URL',
] as const;

function normalizeCookieDomain(domain: string): string {
  const trimmed = domain.trim();
  return trimmed.startsWith('.') ? trimmed : `.${trimmed}`;
}

function tryOrigin(raw: string | undefined): string | null {
  const trimmed = raw?.trim();
  if (!trimmed) return null;
  try {
    return new URL(trimmed).origin;
  } catch {
    return null;
  }
}

/** Origins of the main app, studio, and Better Auth base — always trusted callback targets. */
export function trustedAppOrigins(): Set<string> {
  const origins = new Set<string>();
  for (const key of TRUSTED_URL_ENVS) {
    const origin = tryOrigin(process.env[key]);
    if (origin) origins.add(origin);
  }
  return origins;
}

function trustedRegistrableDomains(): Set<string> {
  const domains = new Set<string>();
  for (const key of TRUSTED_URL_ENVS) {
    const raw = process.env[key]?.trim();
    if (!raw) continue;
    try {
      const domain = registrableDomain(new URL(raw).hostname);
      if (domain) domains.add(domain);
    } catch {
      // ignore malformed env
    }
  }
  return domains;
}

function inferCookieDomain(): string | undefined {
  if (process.env.NODE_ENV !== 'production') return undefined;
  for (const key of TRUSTED_URL_ENVS) {
    const raw = process.env[key]?.trim();
    if (!raw) continue;
    try {
      const domain = registrableDomain(new URL(raw).hostname);
      if (domain) return normalizeCookieDomain(domain);
    } catch {
      // ignore malformed env
    }
  }
  return undefined;
}

/**
 * Parent domain for shared session cookies, or undefined on localhost / dev.
 *
 * The domain is the deployment's registrable domain (eTLD+1, from the Public Suffix List — #4961),
 * so it never widens to a suffix other people can register under: an app on `apiome.vercel.app`
 * scopes its cookie to `.apiome.vercel.app`, not `.vercel.app`. A configured
 * `BETTER_AUTH_COOKIE_DOMAIN` that is itself a public suffix (`.co.uk`, `.vercel.app`) is ignored
 * for the same reason — browsers refuse such a cookie, and it would put every host under that
 * suffix inside the callback allowlist.
 *
 * @returns The cookie `Domain` with a leading dot, or `undefined` when cookies stay host-only.
 */
export function getSharedCookieDomain(): string | undefined {
  if (process.env.NODE_ENV !== 'production') return undefined;

  const configured = process.env.BETTER_AUTH_COOKIE_DOMAIN?.trim();
  const inferred = inferCookieDomain();

  if (configured) {
    const normalized = normalizeCookieDomain(configured);
    if (!registrableDomain(normalized.slice(1))) {
      return inferred;
    }
    // A stale .apiome.dev cookie domain on an apiome.dev deploy is ignored by
    // browsers and breaks both session sharing and callback validation.
    if (inferred && normalized.slice(1) !== inferred.slice(1)) {
      return inferred;
    }
    return normalized;
  }

  return inferred;
}

/** Placeholder origin a relative callback is resolved against to prove it stays same-origin. */
const RELATIVE_PATH_PROBE_ORIGIN = 'https://callback.invalid';

/**
 * True when a callback value is a same-origin relative path that a browser
 * cannot reinterpret as an absolute URL.
 *
 * Rejects protocol-relative forms (`//evil.com`) and their backslash
 * equivalents (`/\evil.com`) — WHATWG URL parsing treats `\` as `/` in
 * http(s) URLs, so a redirect to `/\evil.com` lands on `https://evil.com/`.
 * Backslashes are rejected anywhere in the value; no legitimate app path
 * contains one.
 *
 * Also rejects any control character or space ({@link hasUnsafeUrlCharacter}):
 * browsers strip tab, CR and LF while parsing, so `/\t/evil.com` lands on
 * `//evil.com` (RCU-20, #7824). As a last guard the value is parsed against a
 * placeholder origin and must stay on it.
 *
 * @param url The raw callback value to test.
 * @returns Whether the value is safe to use as a same-origin redirect path.
 */
export function isSafeRelativeCallbackPath(url: string): boolean {
  if (!url.startsWith('/') || url.startsWith('//') || url.includes('\\')) return false;
  if (hasUnsafeUrlCharacter(url)) return false;
  try {
    return new URL(url, RELATIVE_PATH_PROBE_ORIGIN).origin === RELATIVE_PATH_PROBE_ORIGIN;
  } catch {
    return false;
  }
}

/**
 * Whether a callback value holds a character a browser may drop or rewrite while parsing it.
 *
 * Every character at or below U+0020 (C0 controls and space) and U+007F (DEL) counts. A legitimate
 * callback carries these percent-encoded, never raw.
 *
 * @param url The raw callback value to test.
 * @returns `true` when the value contains such a character.
 */
export function hasUnsafeUrlCharacter(url: string): boolean {
  for (let i = 0; i < url.length; i += 1) {
    const code = url.charCodeAt(i);
    if (code <= 0x20 || code === 0x7f) return true;
  }
  return false;
}

function hostnameMatchesCookieDomain(hostname: string, cookieDomain: string): boolean {
  const suffix = normalizeCookieDomain(cookieDomain);
  const bare = suffix.slice(1);
  return hostname === bare || hostname.endsWith(suffix);
}

/**
 * Whether a host shares its registrable domain (eTLD+1) with a configured app URL.
 *
 * Compared on the Public Suffix List boundary (#4961), so a host that only shares a platform
 * suffix with the deployment — `attacker.vercel.app` beside `apiome.vercel.app` — does not match.
 *
 * @param hostname The callback target's hostname.
 * @returns `true` when the host sits under the same registrable domain as a trusted app URL.
 */
function hostnameMatchesTrustedDeployment(hostname: string): boolean {
  const targetDomain = registrableDomain(hostname);
  if (!targetDomain) return false;
  return trustedRegistrableDomains().has(targetDomain);
}

/**
 * Rewrite a stale studio hostname baked into an older bundle (e.g.
 * studio.apiome.dev) to the configured studio origin (suite.apiome.dev).
 */
export function canonicalizeCrossAppCallback(url: string): string {
  if (url.startsWith('/')) return url;

  let target: URL;
  try {
    target = new URL(url);
  } catch {
    return url;
  }

  const mainOrigin = tryOrigin(process.env.BETTER_AUTH_URL);
  const studioOrigin = tryOrigin(process.env.NEXT_PUBLIC_STUDIO_URL);
  const targetDomain = registrableDomain(target.hostname);
  if (!targetDomain) return url;

  if (studioOrigin) {
    try {
      const canonical = new URL(studioOrigin);
      if (
        registrableDomain(canonical.hostname) === targetDomain &&
        target.origin !== canonical.origin
      ) {
        return `${canonical.origin}${target.pathname}${target.search}${target.hash}`;
      }
    } catch {
      // ignore malformed studio URL
    }
  }

  // Fall back to any other trusted non-main origin on the same registrable domain.
  if (target.origin !== mainOrigin) {
    for (const origin of trustedAppOrigins()) {
      if (origin === mainOrigin) continue;
      try {
        if (registrableDomain(new URL(origin).hostname) === targetDomain) {
          const canonical = new URL(origin);
          return `${canonical.origin}${target.pathname}${target.search}${target.hash}`;
        }
      } catch {
        // ignore malformed trusted origin
      }
    }
  }

  return url;
}

/**
 * A login callback URL may leave this origin only for hosts covered by the
 * shared session cookie (e.g. suite.apiome.dev when the cookie domain is
 * .apiome.dev) or configured app URLs — anything else is an open-redirect vector.
 */
export function isAllowedCallbackUrl(url: string, baseUrl?: string): boolean {
  if (url.startsWith('/')) return isSafeRelativeCallbackPath(url);
  if (hasUnsafeUrlCharacter(url)) return false;

  let target: URL;
  try {
    target = new URL(url);
  } catch {
    return false;
  }

  if (baseUrl) {
    try {
      if (target.origin === new URL(baseUrl).origin) return true;
    } catch {
      // Malformed baseUrl — fall through.
    }
  }

  if (trustedAppOrigins().has(target.origin)) {
    return process.env.NODE_ENV !== 'production' || target.protocol === 'https:';
  }

  if (process.env.NODE_ENV !== 'production') {
    return target.hostname === 'localhost' || target.hostname === '127.0.0.1';
  }

  if (target.protocol !== 'https:') return false;

  if (hostnameMatchesTrustedDeployment(target.hostname)) {
    return true;
  }

  const cookieDomain = getSharedCookieDomain();
  if (!cookieDomain) return false;
  return hostnameMatchesCookieDomain(target.hostname, cookieDomain);
}

/** Validated callback URL for the login flow, or the default landing page. */
export function resolveCallbackUrl(url: string | undefined | null, baseUrl?: string): string {
  const trimmed = url?.trim();
  if (!trimmed) return DEFAULT_LOGIN_LANDING;

  const canonical = canonicalizeCrossAppCallback(trimmed);
  return isAllowedCallbackUrl(canonical, baseUrl ?? process.env.BETTER_AUTH_URL)
    ? canonical
    : DEFAULT_LOGIN_LANDING;
}
