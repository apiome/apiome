'use client';

import type { ErrorInfo } from 'next/error';
import { ShellPageError } from '@/app/components/errors/ScreenError';

/** A failed dashboard page; the rail stays (RCU-16, #7820). */
export default function DashboardError({ error, retry }: ErrorInfo) {
  return <ShellPageError error={error} retry={retry} boundary="ade/dashboard" />;
}
