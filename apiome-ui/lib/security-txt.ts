/**
 * `/.well-known/security.txt` (RFC 9116): where to report a security problem (REL-20, #8110).
 *
 * The address is the installation's own, `APIOME_CONTACT_EMAIL`. Browse serves the same file from the same
 * setting (`apiome-browse/lib/contact.ts`); the two apps share no package, so change both.
 */

/** Env var naming the address people write to. */
export const CONTACT_EMAIL_ENV = 'APIOME_CONTACT_EMAIL';

/** Days a served file stays valid. RFC 9116 asks for less than a year; it is written for each request. */
export const SECURITY_TXT_VALID_DAYS = 180;

/** A plain address. Nothing that would need escaping in a `mailto:` link, a header or a line of text. */
const PLAIN_EMAIL = /^[a-z0-9._+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+$/i;

/**
 * Read the contact address from the environment.
 *
 * @param env Environment map; defaults to `process.env`.
 * @returns The address, or `null` when it is unset or not a plain e-mail address.
 */
export function contactEmail(env: NodeJS.Dict<string> = process.env): string | null {
  const raw = env.APIOME_CONTACT_EMAIL?.trim();
  return raw && PLAIN_EMAIL.test(raw) ? raw : null;
}

/**
 * Answer a request for `security.txt`.
 *
 * @param env Environment map; defaults to `process.env`.
 * @param now The current time; tests pass it.
 * @returns The file, or `404` when the installation has no contact address.
 */
export function securityTxtResponse(env: NodeJS.Dict<string> = process.env, now: Date = new Date()): Response {
  const headers = { 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store' };
  const email = contactEmail(env);
  if (!email) return new Response('This installation has no contact address.\n', { status: 404, headers });
  const expires = new Date(now.getTime() + SECURITY_TXT_VALID_DAYS * 24 * 60 * 60 * 1000);
  return new Response(`Contact: mailto:${email}\nExpires: ${expires.toISOString()}\n`, { headers });
}
