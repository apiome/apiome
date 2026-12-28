/**
 * `GET /.well-known/security.txt` — where to report a security problem (REL-20, #8110).
 */

import { securityTxtResponse } from '../../../../lib/contact';

/** The address is read when the site runs, not when it is built. */
export const dynamic = 'force-dynamic';

/**
 * @returns The file, or `404` without `APIOME_CONTACT_EMAIL`.
 */
export function GET(): Response {
  return securityTxtResponse();
}
