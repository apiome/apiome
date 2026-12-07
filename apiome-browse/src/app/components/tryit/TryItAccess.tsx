'use client';

/**
 * What the version page tells its Try It panels about the relay — RCB-3 (#7582).
 *
 * The page (a server component) mints the relay token and reads the operator's custom-host
 * switch; {@link TryItAccessProvider} hands both to every `TryItPanel` below it, so the values do
 * not have to be threaded through the spec viewer.
 */

import { createContext, useContext, type ReactNode } from 'react';

/** The relay facts a Try It panel needs. */
export interface TryItAccess {
  /** The page token for this version, sent to the relay; null when none was minted. */
  relayToken: string | null;
  /** Whether the site lets visitors send to a URL of their own (`BROWSE_TRY_IT_CUSTOM_HOSTS`). */
  customHosts: boolean;
}

/** Without a provider: no token and no custom hosts — the relay would refuse anyway. */
const TryItAccessContext = createContext<TryItAccess>({ relayToken: null, customHosts: false });

/**
 * Provide the relay facts to the Try It panels of one version page.
 *
 * @param props.value - The token and custom-host switch, from the page.
 * @param props.children - The page content.
 */
export function TryItAccessProvider({
  value,
  children,
}: {
  value: TryItAccess;
  children: ReactNode;
}) {
  return <TryItAccessContext.Provider value={value}>{children}</TryItAccessContext.Provider>;
}

/**
 * The relay facts of the surrounding version page.
 *
 * @returns The token and custom-host switch (defaults when no provider is present).
 */
export function useTryItAccess(): TryItAccess {
  return useContext(TryItAccessContext);
}
