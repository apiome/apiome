'use client';

import type { ErrorInfo } from 'next/error';
import { ShellPageError } from '@/app/components/errors/ScreenError';

/** A failed admin page; the admin sidebar stays (RCU-16, #7820). */
export default function AdminDashboardError({ error, retry }: ErrorInfo) {
  return <ShellPageError error={error} retry={retry} boundary="admin/dashboard" />;
}
