'use client';

import { useRouter } from 'next/navigation';
import { ErrorPanel } from '../components/ErrorPanel';

/** What the search page shows when the visitor's address is over its search limit (REL-9, #8097). */
export function TooManySearches() {
  const router = useRouter();
  return (
    <ErrorPanel
      title="Too many searches."
      body="Your address has sent too many searches in a short time, so this one did not run. Wait a moment, then try again."
      onRetry={() => router.refresh()}
    />
  );
}
