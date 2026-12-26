'use client';

import Link from 'next/link';
import { useState, type ComponentProps } from 'react';

/**
 * A `<Link>` that prefetches when the visitor points at it or focuses it (RCB-30, #7609).
 *
 * Next prefetches a cached page in full as soon as a link to it scrolls into view, which would render
 * every card of a list the visitor never opens. Use this for links in lists and breadcrumbs.
 *
 * @param props - The props of `next/link`, except `prefetch`.
 */
export function IntentLink({ onMouseEnter, onFocus, ...props }: Omit<ComponentProps<typeof Link>, 'prefetch'>) {
  const [intent, setIntent] = useState(false);
  return (
    <Link
      {...props}
      prefetch={intent ? null : false}
      onMouseEnter={(event) => {
        setIntent(true);
        onMouseEnter?.(event);
      }}
      onFocus={(event) => {
        setIntent(true);
        onFocus?.(event);
      }}
    />
  );
}
