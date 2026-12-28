/**
 * Who to write to about this site (REL-20, #8110): `/.well-known/security.txt` and **Report this API**.
 *
 * Both use the installation's own address, `APIOME_CONTACT_EMAIL`, read when the site runs. Without it there is
 * no file and no link. Server-side only: a page gives the finished link to its client component as a prop.
 *
 * The UI serves the same `security.txt` from the same setting (`apiome-ui/lib/security-txt.ts`); the two apps
 * share no package, so change both.
 */

import { withBasePath } from './basePath';
import { siteRoot } from './publicUrl';

/** The environment variables this module reads. */
type Env = Record<string, string | undefined>;

/** Days a served file stays valid. RFC 9116 asks for less than a year; it is written for each request. */
export const SECURITY_TXT_VALID_DAYS = 180;

/** A plain address. Nothing that would need escaping in a `mailto:` link, a header or a line of text. */
const PLAIN_EMAIL = /^[a-z0-9._+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+$/i;

/**
 * Read the contact address from the environment.
 *
 * @param env - The environment to read; defaults to `process.env`.
 * @returns The address, or `null` when it is unset or not a plain e-mail address.
 */
export function contactEmail(env: Env = process.env): string | null {
  const raw = env.APIOME_CONTACT_EMAIL?.trim();
  return raw && PLAIN_EMAIL.test(raw) ? raw : null;
}

/**
 * Answer a request for `security.txt`.
 *
 * @param env - The environment to read; defaults to `process.env`.
 * @param now - The current time; tests pass it.
 * @returns The file, or `404` when the installation has no contact address.
 */
export function securityTxtResponse(env: Env = process.env, now: Date = new Date()): Response {
  const headers = { 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store' };
  const email = contactEmail(env);
  if (!email) return new Response('This installation has no contact address.\n', { status: 404, headers });
  const expires = new Date(now.getTime() + SECURITY_TXT_VALID_DAYS * 24 * 60 * 60 * 1000);
  return new Response(`Contact: mailto:${email}\nExpires: ${expires.toISOString()}\n`, { headers });
}

/**
 * The link that opens an e-mail reporting a public page, with the page's address filled in.
 *
 * @param path - The page's path without the base path, e.g. `/tenant/acme/payments/2.0.0`.
 * @param env - The environment to read; defaults to `process.env`.
 * @returns A `mailto:` link, or `null` when the installation has no contact address. Where the public address
 *   is not known (`BROWSE_PUBLIC_URL`), the e-mail names the path only.
 */
export function reportHref(path: string, env: Env = process.env): string | null {
  const email = contactEmail(env);
  if (!email) return null;
  // No request is read, so that the page stays cacheable (README.md, "Page caching").
  const root = siteRoot({ headers: { get: () => null } }, env);
  const page = root ? `${root}${path}` : withBasePath(path);
  const subject = `Report: ${path.replace(/^\/tenant\//, '')}`;
  const body = `Page: ${page}\r\n\r\nWhat is wrong with it?\r\n`;
  return `mailto:${email}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
}
