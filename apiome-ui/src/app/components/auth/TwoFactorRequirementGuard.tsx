import type { ReactNode } from 'react';
import { getAuthSession } from '@lib/auth/server-session';
import { readTwoFactorRequirement } from '@lib/auth/two-factor-requirement';
import type { TwoFactorRequirement } from '@lib/two-factor-policy';
import { TwoFactorRequiredScreen } from './TwoFactorRequiredScreen';

/**
 * Route guard for workspaces that require two-factor (TFA-1.3, #5657).
 *
 * When a workspace the user is an active member of requires two-factor, they have not turned it
 * on, and their grace period there has ended, the guard renders {@link TwoFactorRequiredScreen}
 * *in place* of any `/ade` route — like `FirstTenantOnboardingGuard`, it swaps the content rather
 * than redirecting, so no deep link can route around it. Two-factor is per account, so the
 * earliest deadline across workspaces decides, and enrolling once satisfies them all.
 *
 * Renders `children` unchanged when there is no session, nothing is owed, or the grace period is
 * still running (the grace notice in the layout reminds them).
 *
 * **Fails closed (RCU-21, #7825).** When the lookup fails the error is thrown, so the route's error
 * boundary renders instead of the route: a database error must never show an overdue member their
 * workspace. This guard is the screen, not the enforcement — the session read marks the session
 * `twoFactorOverdue` and the server-action guard, the BFF tenant-context helper and apiome-rest
 * refuse it.
 *
 * @param children The protected route content.
 * @returns The route, or the blocking enrolment screen.
 * @throws When the requirement cannot be read.
 */
export default async function TwoFactorRequirementGuard({ children }: { children: ReactNode }) {
  const session = await getAuthSession();
  const user = session?.user as { user_id?: string; email?: string | null } | undefined;
  if (!user?.user_id) return <>{children}</>;

  let requirement: TwoFactorRequirement;
  try {
    requirement = await readTwoFactorRequirement(user.user_id);
  } catch (error) {
    console.error('[TwoFactorRequirementGuard] requirement lookup failed; refusing the route:', error);
    throw error;
  }
  if (requirement.overdue) {
    return <TwoFactorRequiredScreen tenants={requirement.tenants} email={user.email ?? null} />;
  }
  return <>{children}</>;
}
