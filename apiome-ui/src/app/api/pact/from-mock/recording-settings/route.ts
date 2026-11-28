/**
 * The standing recording policy of one mock version and consumer — PFX-9.6 (#7324).
 *
 * `GET ?project=&version=&consumer=` proxies `GET /v1/tenants/{slug}/pact-recording/settings`:
 * *Publish when*, *If the pact got looser*, whether it was saved, and the last CI run.
 * `PUT { project, version, consumer, publish_when, if_looser }` proxies the `PUT`. Any other
 * parameter or field, a missing, repeated, empty or oversized name, or an unknown value is a 400
 * naming it, without calling REST. Permissions (`pacts:view` / `pacts:edit`), tenant scoping and the
 * audit entry are REST's.
 */

import { NextRequest } from 'next/server';
import {
  RECORDING_SETTINGS_PROXY_PATH,
  pickSettingBody,
  pickSettingsQuery,
} from '@lib/pact-recording';
import { forwardPactRead, forwardPactWrite, pactError } from '@lib/pact-proxy';

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  const picked = pickSettingsQuery(request.nextUrl.searchParams);
  if (!picked.ok) return pactError(400, picked.error);
  return forwardPactRead(`${RECORDING_SETTINGS_PROXY_PATH}?${picked.value.toString()}`);
}

export async function PUT(request: NextRequest) {
  const picked = pickSettingBody(await request.json().catch(() => null));
  if (!picked.ok) return pactError(400, picked.error);
  return forwardPactWrite(RECORDING_SETTINGS_PROXY_PATH, 'PUT', picked.value);
}
