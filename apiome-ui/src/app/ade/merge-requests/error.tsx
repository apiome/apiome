'use client';

import type { ErrorInfo } from 'next/error';
import { ShellPageError } from '@/app/components/errors/ScreenError';

/** A failed merge request page; the rail stays (RCU-16, #7820). */
export default function MergeRequestsError({ error, retry }: ErrorInfo) {
  return <ShellPageError error={error} retry={retry} boundary="ade/merge-requests" />;
}
