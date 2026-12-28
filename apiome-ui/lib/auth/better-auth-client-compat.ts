'use client';

/**
 * Better Auth browser transport for the engine-aware session compat layer (OLO-10.12, #5007;
 * 2FA login branch OLO-9.13 #5014).
 *
 * The browser transport behind `session-client.tsx`: it drives `authClient.*` for `signIn` /
 * `signOut` / session-update. The session **read** is a React hook (`authClient.useSession`) consumed
 * directly in `session-client.tsx`; this module carries the pure session mapper plus the imperative
 * mutations. (Before the OLO-10.14 cutover this was the Better Auth half of an engine-dispatched pair
 * whose NextAuth counterpart, `next-auth-client-compat.ts`, was removed with the flag.)
 */

import { authClient } from './auth-client';
import type { AppSession } from './better-auth-session-shape';
import { browserNavigate } from './browser-navigate';
import {
  storeTwoFactorCallbackUrl,
  twoFactorLoginPath,
} from './two-factor-callback';

/** The `{ user, session }` payload `authClient.useSession()` exposes as `data` (or `null`). */
interface BetterAuthSessionData {
  user?: {
    id?: string;
    user_id?: string;
    email?: string;
    name?: string | null;
    image?: string | null;
    current_tenant_id?: string;
    twoFactorEnabled?: boolean | null;
  } | null;
  session?: { expiresAt?: string | Date } | null;
}

/**
 * Map a Better Auth session payload onto the app contract.
 *
 * The server `customSession` plugin already injects `user_id`/`current_tenant_id` onto the user, so
 * this is mostly a re-key; `user.id` is the fallback for `user_id`. `twoFactorEnabled` /
 * `twoFactorElevated` come from the twoFactor plugin user flag (OLO-9.13).
 *
 * @param data The `data` from `authClient.useSession()`.
 * @returns The app-shaped session, or `null` when signed out.
 */
export function mapBetterAuthSession(data: BetterAuthSessionData | null | undefined): AppSession | null {
  const user = data?.user;
  if (!user) {
    return null;
  }
  const userId = user.user_id ?? user.id;
  if (!userId) {
    return null;
  }
  const twoFactorEnabled = Boolean(user.twoFactorEnabled);
  return {
    user: {
      user_id: userId,
      email: user.email ?? '',
      name: user.name ?? null,
      image: user.image ?? null,
      twoFactorEnabled,
      ...(user.current_tenant_id ? { current_tenant_id: user.current_tenant_id } : {}),
    },
    expires: data?.session?.expiresAt
      ? new Date(data.session.expiresAt).toISOString()
      : '',
    twoFactorElevated: twoFactorEnabled,
  };
}

/**
 * Navigate after a sign-in answer, unless the Better Auth client already did.
 *
 * Its built-in redirect plugin sets `window.location` itself when an answer carries `redirect: true`
 * and a `url`. Navigating again would cancel that page load and start a second one.
 *
 * @param data The sign-in answer's `data`.
 * @param url Where to go when the client did not navigate.
 */
function navigateOnce(data: unknown, url: string): void {
  const answer = data as { redirect?: boolean; url?: string } | null | undefined;
  if (answer?.redirect && answer.url) return;
  browserNavigate(url);
}

/** What starting a single sign-on resolved to. */
export type SsoSignInStart = 'redirecting' | 'no-provider' | 'failed';

/**
 * Start an enterprise single sign-on (EID-1.1, #5011) for a work email.
 *
 * Better Auth's SSO plugin finds the enabled provider whose verified domain covers the email and
 * answers with the IdP's sign-in URL (an OIDC authorize request or a SAML AuthnRequest), which this
 * navigates to. Failures after the IdP returns land on `/login?error=<code>` (the plugin's
 * `errorCallbackURL`, retargeted to a stable `sso-*` code by the server).
 *
 * @param email The work email the user typed.
 * @param callbackUrl Where to go after signing in; defaults to the current page.
 * @returns `redirecting` when the browser is on its way to the IdP; `no-provider` when no enabled
 *   provider covers the domain (the page says so inline); `failed` for anything else.
 */
export async function signInWithSso(email: string, callbackUrl?: string): Promise<SsoSignInStart> {
  const callbackURL = callbackUrl ?? window.location.href;
  try {
    const res = await authClient.signIn.sso({
      email: email.trim().toLowerCase(),
      callbackURL,
      errorCallbackURL: '/login',
    });
    const url = (res?.data as { url?: string } | undefined)?.url;
    if (url) {
      navigateOnce(res?.data, url);
      return 'redirecting';
    }
    const status = (res?.error as { status?: number } | undefined)?.status;
    return status === 404 || status === 400 ? 'no-provider' : 'failed';
  } catch {
    return 'failed';
  }
}

/**
 * Sign in via Better Auth and navigate on completion, matching the `signIn(provider, …)` contract.
 *
 * - OAuth provider → `authClient.signIn.social` initiates the redirect flow.
 * - credentials with a password → `authClient.signIn.email`; on `twoFactorRedirect` stop and let the
 *   `twoFactorClient` hook send the user to `/login/2fa` (OLO-9.13); otherwise navigate to
 *   `callbackUrl` on success or `/login?error=CredentialsSignin` on failure.
 * - credentials with only a `oneTimeCode` → redeemed through the `completeOneTimeCodeSignIn` server
 *   action (OLO-10.13), which drives the Better Auth `/one-time-code/verify` endpoint to establish the
 *   session and seed the active tenant. On success navigate to `callbackUrl`; on failure land on the
 *   login error contract, matching the password path.
 *
 * @param provider `'credentials'` or an OAuth provider id.
 * @param options `callbackUrl` and, for credentials, the `payload` JSON blob.
 */
export async function signInBetterAuth(
  provider: string,
  options: { callbackUrl?: string; payload?: string } = {}
): Promise<void> {
  const callbackUrl = options.callbackUrl ?? window.location.href;

  if (provider !== 'credentials') {
    const res = await authClient.signIn.social({ provider, callbackURL: callbackUrl });
    const url = (res?.data as { url?: string } | undefined)?.url;
    if (url) {
      navigateOnce(res?.data, url);
    }
    return;
  }

  const parsed = JSON.parse(options.payload ?? '{}') as {
    email?: string;
    password?: string;
    oneTimeCode?: string;
  };

  if (!parsed.password) {
    // One-time-code sign-in (OAuth-signup completion / invite): redeem the single-use code through the
    // server action, which drives the Better Auth `/one-time-code/verify` endpoint (OLO-10.13). A
    // missing/invalid code lands on the same login error contract as a bad password.
    const oneTimeCode = parsed.oneTimeCode?.trim();
    if (!oneTimeCode) {
      browserNavigate(`/login?error=CredentialsSignin&callbackUrl=${encodeURIComponent(callbackUrl)}`);
      return;
    }
    const { completeOneTimeCodeSignIn } = await import('./better-auth-one-time-code-actions');
    const result = await completeOneTimeCodeSignIn(oneTimeCode);
    if (!result.ok) {
      browserNavigate(`/login?error=CredentialsSignin&callbackUrl=${encodeURIComponent(callbackUrl)}`);
      return;
    }
    browserNavigate(callbackUrl);
    return;
  }

  // Stash callback before sign-in so onTwoFactorRedirect can build /login/2fa?callbackUrl=…
  storeTwoFactorCallbackUrl(callbackUrl);

  const res = await authClient.signIn.email({
    email: parsed.email ?? '',
    password: parsed.password,
    callbackURL: callbackUrl,
  });
  if (res?.error) {
    browserNavigate(`/login?error=CredentialsSignin&callbackUrl=${encodeURIComponent(callbackUrl)}`);
    return;
  }
  // Pending second factor: do not navigate to callbackUrl (no full session yet). The twoFactorClient
  // onTwoFactorRedirect hook navigates to /login/2fa; if it did not run (e.g. tests), fall through here.
  if ((res?.data as { twoFactorRedirect?: boolean } | null | undefined)?.twoFactorRedirect) {
    browserNavigate(twoFactorLoginPath(callbackUrl));
    return;
  }
  navigateOnce(res?.data, callbackUrl);
}

/**
 * Sign out via Better Auth and navigate to `callbackUrl`.
 *
 * @param callbackUrl Where to land after sign-out.
 */
export async function signOutBetterAuth(callbackUrl: string): Promise<void> {
  await authClient.signOut();
  browserNavigate(callbackUrl);
}

/**
 * Update the signed-in user's display name via Better Auth. The client refetches the session store
 * automatically after a successful `updateUser`.
 *
 * @param name The new display name.
 */
export async function updateUserNameBetterAuth(name: string): Promise<void> {
  await authClient.updateUser({ name });
}
