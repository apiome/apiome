/**
 * Who may record mock calls without an API key, and how long captures are kept — RMK-6 (#7730),
 * **Settings → Mock capture**.
 *
 * Proxies `GET` and `PUT /v1/tenants/{slug}/pact-captures/settings`. Any query parameter or unknown
 * field is a 400 naming it. Permissions (`pacts:view`, `pacts:delete` to save), the rules of the
 * address list and tenant scoping are REST's.
 */

import { NextRequest } from 'next/server';
import { CAPTURE_SETTINGS_PROXY_PATH, checkCaptureSettingsBody } from '@lib/pact-capture-settings';
import { forwardPactRead, forwardPactWrite, pactError } from '@lib/pact-proxy';

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  const [first] = [...request.nextUrl.searchParams.keys()];
  if (first !== undefined) return pactError(400, `Unsupported parameter ${first}: the settings take none.`);
  return forwardPactRead(CAPTURE_SETTINGS_PROXY_PATH);
}

export async function PUT(request: NextRequest) {
  const checked = checkCaptureSettingsBody(await request.json().catch(() => null));
  if (!checked.ok) return pactError(400, checked.error);
  return forwardPactWrite(CAPTURE_SETTINGS_PROXY_PATH, 'PUT', checked.body);
}
