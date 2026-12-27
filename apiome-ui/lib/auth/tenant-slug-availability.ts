'use server';

// Imported via the alias so the jest `auth/server-session` mock mapping
// applies (a relative `./server-session` would pull the real Better Auth / DB stack into tests).
import { getAuthSession } from '@lib/auth/server-session';
import type { SlugAvailabilityResult } from './slug-availability';
import { probeTenantSlug } from './slug-probe';

/**
 * Check whether a tenant slug is free, for live feedback in the onboarding
 * wizard's organization step (OLO-4.2, #4206).
 *
 * Asks as the signed-in user ({@link probeTenantSlug}); without a session the answer is `unknown`.
 *
 * @param slugInput Candidate slug (whitespace/case are normalized).
 * @returns The availability status; never throws.
 */
export async function checkTenantSlugAvailability(slugInput: string): Promise<SlugAvailabilityResult> {
  return probeTenantSlug(slugInput, async () => {
    const session = await getAuthSession();
    const user = session?.user as
      | { user_id?: string; email?: string | null; name?: string | null }
      | undefined;
    return user?.user_id ? user : null;
  });
}
