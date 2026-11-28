/**
 * The call of **Serve pacts as a mock** (PFX-9.7, #7325): save a pact stub through
 * `/api/pact/stubs/{provider}/{name}` as the signed-in user. Tenant scoping and `pacts:create` are
 * REST's. It never throws: the dialog shows the failure where it belongs.
 */

import { readStubAnswer, STUB_BFF, type StubAnswer, type StubSaveBody } from '@lib/pact-stub';
import type { CallFailure } from '../pactPublish/publishApi';
import { call, json } from './recordingApi';

/**
 * Create or replace a stub.
 *
 * @param provider - The provider, by name or handle.
 * @param name - The stub's name (its URL's last segment).
 * @param body - The sources and the fallback.
 * @returns What the stub serves, or the failure.
 */
export function saveStub(
  provider: string,
  name: string,
  body: StubSaveBody,
): Promise<StubAnswer | CallFailure> {
  return call(
    `${STUB_BFF}/${encodeURIComponent(provider)}/${encodeURIComponent(name)}`,
    json('PUT', body),
    readStubAnswer,
    'Could not save the stub',
  );
}
