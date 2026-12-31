import { cookies } from 'next/headers';
import { MONITOR_SESSION_COOKIE, verifyMonitorSessionToken } from '@lib/auth/monitor-session';

/**
 * Whether the current request carries a valid monitor site session (OPS-1.26, #8383).
 *
 * Only the `monitor_session` cookie counts: an `admin_session` cookie never opens the monitor site.
 *
 * @returns `true` only when the cookie verifies by signature, expiry and the sign-out list.
 */
export async function isMonitorAuthenticated(): Promise<boolean> {
  try {
    const cookieStore = await cookies();
    return await verifyMonitorSessionToken(cookieStore.get(MONITOR_SESSION_COOKIE)?.value);
  } catch {
    return false;
  }
}
