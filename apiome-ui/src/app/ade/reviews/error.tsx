'use client';

import type { ErrorInfo } from 'next/error';
import { ShellPageError } from '@/app/components/errors/ScreenError';

/** A failed review page; the rail stays (RCU-16, #7820). */
export default function ReviewsError({ error, retry }: ErrorInfo) {
  return <ShellPageError error={error} retry={retry} boundary="ade/reviews" />;
}
