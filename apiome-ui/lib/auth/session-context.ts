'use client';

/**
 * The React context behind `useAuthSession()` (`session-client.tsx`), and a provider-optional
 * reader of the active workspace.
 *
 * It lives apart from `session-client.tsx` so a hook that only needs the active tenant —
 * `useMyPermissions`, which must re-read the grants after a workspace switch (RCU-60, #7864) —
 * can read it without requiring an `<AuthSessionProvider>`, and without being swapped out by a
 * test that mocks `session-client` wholesale.
 */

import { createContext, useContext } from 'react';
import type { AppSession } from './better-auth-session-shape';

/** Session status, mirroring NextAuth's `useSession().status`. */
export type AuthStatus = 'loading' | 'authenticated' | 'unauthenticated';

/** What `<AuthSessionProvider>` shares. */
export interface AuthSessionContextValue {
  /** The mapped session, or `null` when signed out (or not yet known). */
  data: AppSession | null;
  /** Where the session load stands. */
  status: AuthStatus;
  /** Re-read the session from the server. */
  refetch: () => Promise<void>;
}

/** The session context; `null` outside an `<AuthSessionProvider>`. */
export const AuthSessionContext = createContext<AuthSessionContextValue | null>(null);

/**
 * The active workspace id, or `null` when there is no provider, no session or no workspace.
 *
 * Unlike `useAuthSession()`, this never throws outside a provider: a component rendered in
 * isolation simply has no workspace.
 *
 * @returns The session's `current_tenant_id`, or `null`.
 */
export function useCurrentTenantId(): string | null {
  const ctx = useContext(AuthSessionContext);
  const user = ctx?.data?.user as { current_tenant_id?: unknown } | undefined;
  const tenantId = user?.current_tenant_id;
  return typeof tenantId === 'string' && tenantId !== '' ? tenantId : null;
}
