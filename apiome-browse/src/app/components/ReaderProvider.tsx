'use client';

/**
 * The signed-in reader, read in the browser after a cached page loads (RCB-30, #7609).
 *
 * A public page is one cached copy for everybody, so it is rendered as for a visitor who is not signed
 * in. {@link useReaderEmail} then asks Browse who is; {@link ReaderProvider} asks once for a page that
 * shows it in several places (the sign-in chip and every plan card).
 */

import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';

import { fetchReaderEmail } from '../../../lib/portal/api';

/**
 * Ask who is signed in to a portal.
 *
 * @param tenantSlug - The portal.
 * @returns The reader's address, null when nobody is signed in to it, or undefined until known.
 */
export function useReaderEmail(tenantSlug: string): string | null | undefined {
  const [answer, setAnswer] = useState<{ tenantSlug: string; email: string | null }>();

  useEffect(() => {
    let cancelled = false;
    void fetchReaderEmail(tenantSlug).then((email) => {
      if (!cancelled) setAnswer({ tenantSlug, email });
    });
    return () => {
      cancelled = true;
    };
  }, [tenantSlug]);

  return answer?.tenantSlug === tenantSlug ? answer.email : undefined;
}

const ReaderContext = createContext<string | null>(null);

/**
 * Share one answer with everything below.
 *
 * @param props.tenantSlug - The portal the page belongs to.
 * @param props.children - The page content.
 */
export function ReaderProvider({ tenantSlug, children }: { tenantSlug: string; children: ReactNode }) {
  const email = useReaderEmail(tenantSlug);
  return <ReaderContext.Provider value={email ?? null}>{children}</ReaderContext.Provider>;
}

/**
 * The reader of the surrounding {@link ReaderProvider}.
 *
 * @returns The reader's address, or null when nobody is signed in or it is not known yet.
 */
export function useReader(): string | null {
  return useContext(ReaderContext);
}
