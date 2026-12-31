import type { Metadata } from 'next';
import { notFound } from 'next/navigation';
import { isMonitorSiteEnabled } from '@lib/auth/monitor-config';
import { isMonitorAuthenticated } from '@/app/utils/monitorAuth';
import MonitorLoginClient from './MonitorLoginClient';

export const metadata: Metadata = {
  title: 'Monitor · Apiome',
  robots: { index: false, follow: false },
};

/** Read the settings and the cookie on every request: never prerender the gate. */
export const dynamic = 'force-dynamic';

/**
 * The monitor site's gate (OPS-1.26, #8383).
 *
 * With `MONITOR_PASSWORD` unset the site is off and every page under `/monitor` is a 404. Without a
 * valid `monitor_session` the password screen is shown instead of the page. An admin session does
 * not count.
 *
 * @param props.children The monitor page asked for.
 * @returns The page, the password screen, or a 404.
 */
export default async function MonitorLayout({ children }: { children: React.ReactNode }) {
  if (!isMonitorSiteEnabled()) {
    notFound();
  }
  if (!(await isMonitorAuthenticated())) {
    return <MonitorLoginClient />;
  }
  return <>{children}</>;
}
