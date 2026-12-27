/**
 * The one question "can a new workspace take this slug?", asked of apiome-rest (RCU-24, #7828).
 *
 * The sign-up form and the onboarding wizard used to ask in two ways and could disagree with what
 * provisioning then did: a deleted workspace keeps its slug (#7784), but the sign-up form called it
 * available. Both now ask `GET /v1/onboarding/slug-availability`, which reads what provisioning reads.
 *
 * Server-side only, and not a server action: each caller proves who is asking first.
 */

import { createRestAuthHeaders, REST_API_BASE_URL, type SessionUserForRest } from '../rest-auth';
import type { SlugAvailabilityResult } from './slug-availability';
import { validateTenantSlug } from './tenant-slug';

/**
 * Ask whether a slug is free.
 *
 * The slug is shape-validated before anything else, so arbitrary text never reaches `identify` or the
 * REST API. Failures degrade to `unknown`: the answer is advisory, and provisioning checks again.
 *
 * @param slugInput Candidate slug (whitespace/case are normalized here).
 * @param identify Resolves the user to ask as, or `null` when the caller may not ask.
 * @returns The verdict; never throws.
 */
export async function probeTenantSlug(
  slugInput: string,
  identify: () => Promise<SessionUserForRest | null>
): Promise<SlugAvailabilityResult> {
  const slug = (slugInput ?? '').trim().toLowerCase();
  const slugError = validateTenantSlug(slug);
  if (slugError) return { status: 'invalid', error: slugError };

  try {
    const user = await identify();
    if (!user) return { status: 'unknown' };
    const response = await fetch(
      `${REST_API_BASE_URL}/onboarding/slug-availability?slug=${encodeURIComponent(slug)}`,
      { headers: createRestAuthHeaders(user), cache: 'no-store' }
    );
    if (response.status !== 200) return { status: 'unknown' };
    const body = (await response.json()) as { available?: unknown };
    if (typeof body?.available !== 'boolean') return { status: 'unknown' };
    return { status: body.available ? 'available' : 'taken' };
  } catch (error) {
    console.error('[slug-probe] availability probe failed:', error);
    return { status: 'unknown' };
  }
}
