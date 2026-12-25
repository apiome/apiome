'use client';

/**
 * Browser session layer (OLO-10.12 #5007; Better-Auth-only since the OLO-10.14 cutover #5009).
 *
 * The single entry point the UI uses in place of `next-auth/react` — no component imports
 * `next-auth/react`. It presents the legacy `{ data, status, update }` shape (so component bodies
 * barely change) while driving Better Auth's reactive client (`authClient.useSession()` for reads,
 * `authClient.*` for mutations, `better-auth-client-compat.ts`).
 *
 * Before the cutover this dispatched by engine (`NEXT_PUBLIC_AUTH_ENGINE`): Better Auth's client vs
 * plain fetches to NextAuth's HTTP endpoints. The NextAuth transport and the flag were removed with the
 * rest of the parallel-run scaffolding in OLO-10.14.
 *
 * `useAuthSession()` also exposes `signIn`/`signOut` helpers so callers never touch a transport
 * directly; `signIn`/`signOut` are also re-exported for the few non-hook call sites.
 */

import React, { useCallback, useContext, useEffect, useMemo } from 'react';
import { clearAllPreviewApiKeys } from '@/app/utils/preview-api-key-storage';
import type { AppSession } from './better-auth-session-shape';
import { setActiveTenant } from './last-active-tenant-actions';
import { AuthSessionContext, type AuthSessionContextValue, type AuthStatus } from './session-context';
import { TenantSwitchRefusedError } from './tenant-switch-error';
import { authClient } from './auth-client';
import {
  mapBetterAuthSession,
  signInBetterAuth,
  signOutBetterAuth,
  updateUserNameBetterAuth,
} from './better-auth-client-compat';

export type { AuthStatus } from './session-context';
export { useCurrentTenantId } from './session-context';

/** Options accepted by {@link useAuthSession}'s `signIn`. */
export interface AuthSignInOptions {
  /** Where to land after a successful sign-in. */
  callbackUrl?: string;
  /** Credentials `payload` JSON blob (`{email,password}` or `{oneTimeCode}`); credentials only. */
  payload?: string;
  /**
   * Accepted for drop-in compatibility with `next-auth/react`'s `signIn`. The compat `signIn` always
   * navigates on completion, so this is ignored — it exists only so existing `{ redirect: true }` call
   * sites keep type-checking.
   */
  redirect?: boolean;
}

/** The `update()` payload — the same NextAuth session-arg shape the call sites already pass. */
export interface AuthUpdatePayload {
  /** Tenant switch (passed top-level by the tenant switcher / onboarding wizard). */
  current_tenant_id?: string;
  /** Display-name change (profile passes it under `user.name`). */
  name?: string;
  user?: { name?: string | null } & Record<string, unknown>;
  [key: string]: unknown;
}

/**
 * Provider for the session — the replacement for NextAuth's `SessionProvider`.
 *
 * Reads the reactive `authClient.useSession()` store and shares it (with an on-demand refetch) through
 * the context {@link useAuthSession} consumes.
 *
 * Better Auth's store always starts pending — on the server, and in the browser until its first
 * `/get-session` answers — so a provider given no `initialSession` reports `loading` for the whole
 * server render. A layout that has already read the session on the server passes it as
 * `initialSession`: while the store is still pending that session is reported as `authenticated`,
 * so the subtree renders in the first HTML response instead of a placeholder. Once the store
 * settles its answer wins — including "no session", which reports `unauthenticated` even though
 * an initial session was given.
 *
 * On `unauthenticated` it also forgets the API keys remembered in this tab (RCU-61, #7865).
 * `sessionStorage` is separate for each tab, so the tab that signs out cannot clear the others:
 * each one does it when it learns that the session is gone. Better Auth's store re-reads the
 * session when another tab signs out, and when the tab gets the focus again.
 *
 * @param props.children The app subtree that consumes {@link useAuthSession}.
 * @param props.initialSession The session the server already resolved for this request, if any.
 *   Must be the request's own session (never a cached or shared one).
 */
export function AuthSessionProvider({
  children,
  initialSession = null,
}: {
  children: React.ReactNode;
  initialSession?: AppSession | null;
}): React.ReactElement {
  const { data, isPending, refetch } = authClient.useSession();
  const mapped = useMemo(() => mapBetterAuthSession(data as never), [data]);
  const session = isPending ? (mapped ?? initialSession) : mapped;
  const status: AuthStatus = session ? 'authenticated' : isPending ? 'loading' : 'unauthenticated';
  const value = useMemo<AuthSessionContextValue>(
    () => ({ data: session, status, refetch: async () => void (await refetch()) }),
    [session, status, refetch]
  );
  useEffect(() => {
    if (status === 'unauthenticated') clearAllPreviewApiKeys();
  }, [status]);
  return <AuthSessionContext.Provider value={value}>{children}</AuthSessionContext.Provider>;
}

/**
 * Sign in, navigating on completion (the `redirect: true` contract).
 *
 * @param provider `'credentials'` or an OAuth provider id.
 * @param options `callbackUrl` and, for credentials, the `payload` blob.
 */
export function signIn(provider: string, options: AuthSignInOptions = {}): Promise<void> {
  return signInBetterAuth(provider, options);
}

/**
 * Sign out and navigate to `callbackUrl`.
 *
 * @param callbackUrl Where to land after sign-out.
 */
export function signOut(callbackUrl: string): Promise<void> {
  return signOutBetterAuth(callbackUrl);
}

/**
 * The replacement for `next-auth/react`'s `useSession()`.
 *
 * @returns `{ data, status, update, signIn, signOut }` — `data`/`status` mirror NextAuth; `update`
 *   persists a tenant switch (validated) or a name change; `signIn`/`signOut` are the sign-in helpers.
 *   `update` rejects with a `TenantSwitchRefusedError` (`tenant-switch-error.ts`) when the server
 *   refuses the tenant switch; the session is then left on the workspace it was already in.
 */
export function useAuthSession(): {
  data: AppSession | null;
  status: AuthStatus;
  update: (payload: AuthUpdatePayload) => Promise<void>;
  signIn: typeof signIn;
  signOut: typeof signOut;
} {
  const ctx = useContext(AuthSessionContext);
  if (!ctx) {
    throw new Error('useAuthSession must be used within <AuthSessionProvider>');
  }
  const { data, status, refetch } = ctx;

  const update = useCallback(
    async (payload: AuthUpdatePayload): Promise<void> => {
      // Tenant switch: passed top-level by the switcher / onboarding wizard. Persist through the
      // validated server action; the cookie is the source of truth for the derived tenant.
      // A refusal (`null`: the membership was removed or suspended, or never existed) throws,
      // so no caller can show a refused switch as a successful one (RCU-60, #7864).
      const tenantId = typeof payload.current_tenant_id === 'string' ? payload.current_tenant_id : undefined;
      if (tenantId) {
        const activated = await setActiveTenant(tenantId);
        if (!activated) {
          throw new TenantSwitchRefusedError(tenantId);
        }
        // An API key remembered for private previews belongs to the workspace just left (RCU-61, #7865).
        clearAllPreviewApiKeys();
      }

      // Name change: profile passes it under `user.name` (the session reads `session.user.name`).
      const name =
        (typeof payload.user?.name === 'string' ? payload.user.name : undefined) ??
        (typeof payload.name === 'string' ? payload.name : undefined);
      if (name) {
        await updateUserNameBetterAuth(name);
      }

      await refetch();
    },
    [refetch]
  );

  return { data, status, update, signIn, signOut };
}
