/**
 * Keep Apiome's provider sign-in as it was before Better Auth 1.7 (#8251).
 *
 * Better Auth 1.7 dropped the generic-OAuth plugin's own routes: its providers are now ordinary
 * social providers, started at `/sign-in/social` and finished at `/callback/:id`. Three things that
 * brings along do not fit Apiome, and this module settles each one on the provider objects:
 *
 * 1. **The callback address.** Every provider app is registered with
 *    `/api/auth/oauth2/callback/<id>`, and a provider refuses any other. Apiome keeps sending that
 *    address ({@link settleProvider}) and serves it by handing the request to the core route
 *    ({@link toCoreCallback}).
 * 2. **Client-submitted ID tokens.** A provider with OIDC discovery would accept an ID token posted
 *    to `/sign-in/social`. That is not a provider callback, so neither the session guard
 *    (`oauth-session-guard.ts`) nor the second-factor challenge (`two-factor-oauth-challenge.ts`)
 *    runs: it would be a way around two-factor. It is refused.
 * 3. **The account key.** Accounts are keyed on the id Apiome's account-resolution engine admitted
 *    (`getUserInfo`'s `id`), not on the `sub` Better Auth would now read for itself.
 *
 * With (2) goes 1.7's check of the callback's ID token against the discovery document. The token
 * comes straight from the provider's token endpoint over TLS, as it did before; the check would
 * refuse a multi-tenant Microsoft directory, whose published issuer is the template
 * `https://login.microsoftonline.com/{tenantid}/v2.0`.
 */

import { APIError, createAuthMiddleware } from 'better-auth/api';

/** Where providers send the browser back to, under `/api/auth`: the address their apps hold. */
export const REGISTERED_CALLBACK_PREFIX = '/oauth2/callback/';

/** The Better Auth base path the app is served under. */
const AUTH_BASE_PATH = '/api/auth';

/** Better Auth's core callback route. */
const CORE_CALLBACK_PREFIX = '/callback/';

/** The part of a Better Auth social provider this module changes. */
export interface SettledProvider {
  id: string;
  issuer?: string;
  callbackPath?: string;
  idToken?: unknown;
  requiresIdTokenNonce?: boolean;
  accountSubject: (context: { profile: unknown }) => unknown;
}

/**
 * Give one provider the registered callback address, no ID-token sign-in, and Apiome's account key.
 * Safe to apply twice.
 *
 * @param provider The provider object Better Auth holds; changed in place.
 */
export function settleProvider(provider: SettledProvider): void {
  provider.callbackPath = `${REGISTERED_CALLBACK_PREFIX}${provider.id}`;
  provider.idToken = undefined;
  provider.requiresIdTokenNonce = false;
  provider.accountSubject = ({ profile }) => (profile as { id?: unknown } | null)?.id ?? '';
  // A templated issuer can never equal the `iss` a provider returns.
  if (provider.issuer?.includes('{')) provider.issuer = undefined;
}

/** What the plugin's hook reads from the endpoint context. */
interface ProviderHookContext {
  path?: string;
  body?: unknown;
  context: { socialProviders: unknown[] };
}

/**
 * Whether a request starts or completes a provider sign-in.
 *
 * @param path The Better Auth request path.
 * @returns True for `/sign-in/social` and `/callback/<id>`.
 */
function isProviderRequest(path: string | undefined): boolean {
  return path === '/sign-in/social' || path?.startsWith(CORE_CALLBACK_PREFIX) === true;
}

/**
 * The Better Auth plugin that settles Apiome's providers. List it right after `genericOAuth`: both
 * its `init` and its hook must see the providers that plugin added.
 *
 * @param providerIds The ids of the providers given to `genericOAuth`.
 * @returns The plugin object for the Better Auth `plugins` array.
 */
export function oauthCallbackCompatPlugin(providerIds: readonly string[]) {
  const ids = new Set(providerIds);
  const settleAll = (providers: unknown[]) => {
    for (const provider of providers as SettledProvider[]) {
      if (ids.has(provider.id)) settleProvider(provider);
    }
  };
  return {
    id: 'apiome-oauth-callback-compat',
    init(ctx: { socialProviders: unknown[] }) {
      settleAll(ctx.socialProviders);
    },
    hooks: {
      before: [
        {
          matcher: (ctx: { path?: string }) => isProviderRequest(ctx.path),
          handler: createAuthMiddleware(async (rawCtx) => {
            const ctx = rawCtx as unknown as ProviderHookContext;
            // A provider whose discovery failed at start is added by `genericOAuth` on a later request.
            settleAll(ctx.context.socialProviders);
            if ((ctx.body as { idToken?: unknown } | undefined)?.idToken) {
              throw new APIError('NOT_FOUND', { message: 'Sign-in with an ID token is not available.' });
            }
          }),
        },
      ],
    },
  };
}

/**
 * Hand a request for the registered callback address to Better Auth's core callback route.
 *
 * Only the path changes, inside the server: the browser never sees another address.
 *
 * @param request The incoming `/api/auth/*` request.
 * @returns The same request on `/api/auth/callback/<id>`, or the request itself when it is not a GET
 *   of the registered address (Apple's POST is bridged to one before this, `apple-sign-in.ts`).
 */
export function toCoreCallback(request: Request): Request {
  if (request.method !== 'GET') return request;
  const url = new URL(request.url);
  const registered = `${AUTH_BASE_PATH}${REGISTERED_CALLBACK_PREFIX}`;
  if (!url.pathname.startsWith(registered)) return request;
  url.pathname = `${AUTH_BASE_PATH}${CORE_CALLBACK_PREFIX}${url.pathname.slice(registered.length)}`;
  return new Request(url, { headers: request.headers });
}
