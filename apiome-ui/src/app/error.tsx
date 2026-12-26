'use client';

import type { ErrorInfo } from 'next/error';
import { FullPageError } from '@/app/components/errors/ScreenError';

/** A failed page with no closer `error.tsx`: sign-in, sign-up and the launcher (RCU-16, #7820). */
export default function RootError({ error, retry }: ErrorInfo) {
  return <FullPageError error={error} retry={retry} boundary="app" />;
}
