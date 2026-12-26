/**
 * Better Auth OAuth provider construction (OLO-10.7, #5002).
 *
 * Re-expresses the live sign-in providers — github, gitlab, azure, google, okta, aws, keycloak,
 * oidc, auth0, line, vk, wechat, atlassian, bitbucket, slack, linkedin, discord, salesforce, notion, figma, linear, dropbox, zoom, huggingface, vercel, railway, hubspot, apple, facebook, twitter, reddit, spotify, twitch, tiktok, roblox, kick, paypal, polar, patreon, gumroad, paybin — on Better Auth's **generic OAuth2/OIDC** plugin, the Better Auth analogue of the
 * NextAuth factory map in `nextauth-oauth-providers.ts`. Every provider is driven from the shared
 * provider registry (`provider-registry.ts`) exactly as the NextAuth path is, so the registry stays
 * the single source of the enabled set and the mirror tests (`provider-registry-mirror.test.ts`,
 * `test_auth_provider_registry.py`) keep holding with no registry change.
 *
 * All use `genericOAuth` (not Better Auth's built-in `socialProviders`) for one decisive
 * reason: the built-in social providers hard-code their authorization/token endpoints, so they
 * cannot honour the OLO-7.4 endpoint/issuer overrides the mocked-provider e2e journey depends on.
 * The generic plugin exposes `authorizationUrl`/`tokenUrl`/`userInfoUrl`/`discoveryUrl`, so every
 * endpoint stays overridable via the same env vars the NextAuth path reads (`GITHUB_OAUTH_BASE_URL`,
 * `GITHUB_API_BASE_URL`, `GITLAB_BASE_URL`, `GOOGLE_ISSUER`, `OKTA_ISSUER`, `COGNITO_ISSUER`,
 * `KEYCLOAK_ISSUER`, `OIDC_ISSUER`, `AUTH0_ISSUER`, `SALESFORCE_ISSUER`, `PAYPAL_ENVIRONMENT`,
 * `AZURE_AD_AUTHORITY_BASE_URL`, `AZURE_AD_TENANT`). The generic callback path (`/oauth2/callback/:id`) is exactly the prefix the
 * OLO-10.6 resolution adapter already recognises.
 *
 * What each provider re-attaches (identical policy to the NextAuth engine, proven by tests):
 *  - **Verified-email parity (OLO-2.5):** GitHub `/user/emails` verified flags, GitLab `confirmed_at`,
 *    Google's / Okta's / Cognito's / Keycloak's native `email_verified` — normalized onto the profile
 *    as `email_verified` before the resolution engine sees it (`verified-email.ts` pure helpers,
 *    reused verbatim).
 *  - **Google Workspace `hd` gate (OLO-9.2):** `assertGoogleHostedDomain` throws before resolution,
 *    so an out-of-domain account never lands an identity (`google-workspace-domain.ts`).
 *  - **Okta issuer discovery (OLO-9.3):** `OKTA_ISSUER` drives OIDC discovery; PKCE on; native
 *    `email_verified` fail-closed via `resolveOAuthEmailVerified` (`okta-issuer.ts`).
 *  - **Cognito issuer discovery (OLO-9.4):** `COGNITO_ISSUER` (user-pool issuer) drives OIDC
 *    discovery; PKCE on; native `email_verified` fail-closed (`cognito-issuer.ts`).
 *  - **Keycloak issuer discovery (OLO-9.5):** `KEYCLOAK_ISSUER` (realm issuer) drives OIDC
 *    discovery; PKCE on; native `email_verified` fail-closed (`keycloak-issuer.ts`).
 *  - **Generic OIDC (OLO-9.6):** `OIDC_ISSUER` drives OIDC discovery; optional `OIDC_DISPLAY_NAME`
 *    / `OIDC_SCOPES`; PKCE on; native `email_verified` fail-closed (`oidc-issuer.ts`).
 *  - **Auth0 issuer discovery (OLO-9.7):** `AUTH0_ISSUER` (tenant issuer) drives OIDC discovery;
 *    PKCE on; native `email_verified` fail-closed (`auth0-issuer.ts`).
 *  - **LINE Login (OLO-9.41):** fixed LINE OIDC endpoints (`access.line.me` / `api.line.me`); email
 *    requires an approved channel permission — `email_verified` honored when present, otherwise
 *    fail-closed link-first.
 *  - **VK ID (OLO-9.42):** fixed VK ID endpoints (`id.vk.com`); email returned with grant but no
 *    verified claim (Better Auth `vk()` hard-codes `emailVerified: false`) → fail-closed link-first.
 *  - **WeChat Open Platform (OLO-9.43):** QR Website App flow (`open.weixin.qq.com/connect/qrconnect`);
 *    custom `getToken` (GET `appid`/`secret` exchange); identity keyed on `unionid`||`openid`;
 *    **no email** → link-only.
 *  - **Atlassian (OLO-9.8):** fixed Atlassian endpoints (`auth.atlassian.com` / `api.atlassian.com/me`),
 *    `audience=api.atlassian.com`; PKCE on; `email_verified` from `/me` honored when present,
 *    otherwise fail-closed link-first.
 *  - **Bitbucket (OLO-9.9):** fixed Bitbucket Cloud endpoints (`bitbucket.org/site/oauth2`,
 *    `api.bitbucket.org/2.0/user`); the profile has no email, so `/2.0/user/emails` supplies the
 *    primary address and its confirmed flag (the GitHub `/user/emails` pattern).
 *  - **Slack (OLO-9.17):** Sign in with Slack over Slack's fixed OIDC discovery document
 *    (`slack.com/.well-known/openid-configuration`), scopes `openid profile email`; native
 *    `email_verified` claim fail-closed via `resolveOAuthEmailVerified`.
 *  - **LinkedIn (OLO-9.18):** Sign In with LinkedIn over LinkedIn's fixed OIDC discovery document
 *    (`www.linkedin.com/oauth/.well-known/openid-configuration`), scopes `openid profile email`;
 *    native `email_verified` claim fail-closed via `resolveOAuthEmailVerified`.
 *  - **Discord (OLO-9.19):** fixed Discord endpoints (`discord.com/api/oauth2`,
 *    `discord.com/api/users/@me`), scopes `identify email`; the profile's `verified` flag is
 *    normalized to `email_verified`, so an unverified Discord address is refused.
 *  - **Salesforce (OLO-9.20):** OIDC discovery on `SALESFORCE_ISSUER` (optional; default
 *    `login.salesforce.com`, set for a My Domain or a sandbox); PKCE on; native `email_verified`
 *    claim from the id token or `<issuer>/services/oauth2/userinfo`, fail-closed via
 *    `resolveOAuthEmailVerified` (`salesforce-issuer.ts`).
 *  - **Notion (OLO-9.21):** fixed Notion endpoints (`api.notion.com/v1/oauth`,
 *    `api.notion.com/v1/users/me`), `owner=user`, HTTP Basic code exchange, no scopes; the owner
 *    user's email carries no verified claim (Better Auth `notion()` hard-codes
 *    `emailVerified: false`) → fail-closed link-first.
 *  - **Figma (OLO-9.22):** fixed Figma endpoints (`www.figma.com/oauth`,
 *    `api.figma.com/v1/oauth/token`, `api.figma.com/v1/me`), scope `current_user:read`, HTTP Basic
 *    code exchange, PKCE on; the `/v1/me` email carries no verified claim (Better Auth `figma()`
 *    hard-codes `emailVerified: false`) → fail-closed link-first.
 *  - **Linear (OLO-9.23):** fixed Linear endpoints (`linear.app/oauth/authorize`,
 *    `api.linear.app/oauth/token`), scope `read`, client credentials in the exchange body, no
 *    PKCE; the user comes from the GraphQL `viewer` query (`api.linear.app/graphql`), whose email
 *    carries no verified claim (Better Auth `linear()` hard-codes `emailVerified: false`) →
 *    fail-closed link-first.
 *  - **Dropbox (OLO-9.24):** fixed Dropbox endpoints (`www.dropbox.com/oauth2/authorize`,
 *    `api.dropboxapi.com/oauth2/token`), scope `account_info.read`, client credentials in the
 *    exchange body, PKCE on; the user comes from a body-less POST to
 *    `api.dropboxapi.com/2/users/get_current_account`, whose `email_verified` flag is normalized
 *    fail-closed (true only when exactly `true`), so an unverified Dropbox address is refused.
 *  - **Zoom (OLO-9.25):** fixed Zoom endpoints (`zoom.us/oauth/authorize`, `zoom.us/oauth/token`),
 *    no scope parameter (a Zoom app's scopes are set on the app), client credentials in the
 *    exchange body, PKCE on; the user comes from `api.zoom.us/v2/users/me`, whose integer
 *    `verified` flag (`1` = verified email) is normalized fail-closed to `email_verified`, so an
 *    unverified Zoom address is refused.
 *  - **Hugging Face (OLO-9.26):** Sign in with Hugging Face over Hugging Face's fixed OIDC
 *    discovery document (`huggingface.co/.well-known/openid-configuration`), scopes
 *    `openid profile email`, PKCE on; the claims come from `huggingface.co/oauth/userinfo`, and
 *    the native `email_verified` claim is fail-closed via `resolveOAuthEmailVerified`.
 *  - **Vercel (OLO-9.27):** Sign in with Vercel on fixed endpoints mirrored from Better Auth's
 *    `vercel` provider (`vercel.com/oauth/authorize`, `api.vercel.com/login/oauth/token`), scopes
 *    `openid email profile`, client credentials in the exchange body, PKCE on (Vercel requires
 *    it); the claims come from `api.vercel.com/login/oauth/userinfo`, whose `email_verified` flag
 *    is re-stamped fail-closed (true only when exactly `true`), so an unverified Vercel address is
 *    refused.
 *  - **Railway (OLO-9.28):** Login with Railway on fixed endpoints mirrored from Better Auth's
 *    `railway` provider (`backboard.railway.com/oauth/auth`, `backboard.railway.com/oauth/token`),
 *    scopes `openid email profile`, HTTP Basic code exchange, PKCE on; the claims come from
 *    `backboard.railway.com/oauth/me`, whose documented claims carry no verified flag (Better Auth
 *    `railway()` hard-codes `emailVerified: false`) → fail-closed link-first.
 *  - **HubSpot (OLO-9.29):** HubSpot OAuth on fixed endpoints mirrored from Better Auth's
 *    `hubspot` provider (`app.hubspot.com/oauth/authorize`, `api.hubapi.com/oauth/v1/token`),
 *    scope `oauth`, client credentials in the form body, PKCE off; the claims come from the
 *    token-info resource `api.hubapi.com/oauth/v1/access-tokens/{token}`, whose `user` email
 *    carries no verified flag (Better Auth `hubspot()` hard-codes `emailVerified: false`) →
 *    fail-closed link-first.
 *  - **Apple (OLO-9.30):** Sign in with Apple on the fixed `appleid.apple.com` endpoints, scopes
 *    `name email`, `response_mode=form_post` (bridged POST → GET in `apple-sign-in.ts`), no PKCE;
 *    a custom `getToken` mints the ES256 client-secret JWT from the `.p8` key for each exchange.
 *    The id token's `email_verified` is re-stamped fail-closed (trusted when verified);
 *    `is_private_email` relay addresses are kept on the profile; the name, sent on first consent
 *    only, rides the bridged callback.
 *  - **Facebook (OLO-9.31):** Facebook Login on fixed endpoints mirrored from Better Auth's
 *    `facebook` provider (`www.facebook.com/v24.0/dialog/oauth`,
 *    `graph.facebook.com/v24.0/oauth/access_token`), scopes `email public_profile`, client
 *    credentials in the form body, PKCE off; the access token is checked against the app with
 *    `graph.facebook.com/debug_token`, then the claims come from Graph
 *    `/me?fields=id,name,email,picture`, whose email carries no verified flag → fail-closed
 *    link-first.
 *  - **X / Twitter (OLO-9.32):** X OAuth 2.0 on fixed endpoints mirrored from Better Auth's
 *    `twitter` provider (`x.com/i/oauth2/authorize`, `api.x.com/2/oauth2/token`), scopes
 *    `users.read tweet.read users.email`, HTTP Basic client authentication, PKCE on; the claims
 *    come from `api.x.com/2/users/me`. The email (`confirmed_email`) is often missing and Apiome
 *    does not trust it → fail-closed link-first; with no email, an explicit link and the
 *    subsequent sign-in still work, and a fresh sign-in is refused with `OAuthEmailRequired`.
 *  - **Reddit (OLO-9.33):** Reddit OAuth 2.0 on fixed endpoints mirrored from Better Auth's
 *    `reddit` provider (`www.reddit.com/api/v1/authorize`, `www.reddit.com/api/v1/access_token`),
 *    scope `identity`, HTTP Basic client authentication, no PKCE; the claims come from
 *    `oauth.reddit.com/api/v1/me`. Reddit exposes `has_verified_email` but **no email address**
 *    → link-only: an explicit link and the subsequent sign-in work, and a fresh sign-in is
 *    refused with `OAuthEmailRequired`.
 *  - **Spotify (OLO-9.34):** Spotify OAuth 2.0 on fixed endpoints mirrored from Better Auth's
 *    `spotify` provider (`accounts.spotify.com/authorize`, `accounts.spotify.com/api/token`),
 *    scope `user-read-email`, client credentials in the form body, PKCE on; the claims come from
 *    `api.spotify.com/v1/me`, whose email Spotify documents as **unverified** (Better Auth
 *    `spotify()` hard-codes `emailVerified: false`) → fail-closed link-first: an explicit link
 *    and the subsequent sign-in work, and the email never joins or creates an account.
 *  - **Twitch (OLO-9.35):** Twitch OIDC over Twitch's fixed discovery document
 *    (`id.twitch.tv/oauth2/.well-known/openid-configuration`), scopes `openid user:read:email`,
 *    a `claims` request for `email` / `email_verified` / `preferred_username` / `picture` in the
 *    id token (as Better Auth's `twitch` provider asks), client credentials in the form body, PKCE
 *    off; the claims come from the id token, whose issuer and audience are checked, and the
 *    native `email_verified` claim is fail-closed via `resolveOAuthEmailVerified` → trusted.
 *  - **TikTok (OLO-9.36):** TikTok Login Kit on fixed endpoints mirrored from Better Auth's
 *    `tiktok` provider (`www.tiktok.com/v2/auth/authorize`, `open.tiktokapis.com/v2/oauth/token/`),
 *    scope `user.info.profile`, PKCE off. TikTok names its client credential `client_key`, not
 *    `client_id`: the authorize request carries it as an extra parameter and a custom `getToken`
 *    performs the form-body `client_key` / `client_secret` exchange. The claims come from
 *    `open.tiktokapis.com/v2/user/info/`, which exposes **no email address** → link-only: an
 *    explicit link and the subsequent sign-in work, and a fresh sign-in is refused with
 *    `OAuthEmailRequired`.
 *  - **Roblox (OLO-9.37):** Roblox OIDC over Roblox's fixed discovery document
 *    (`apis.roblox.com/oauth/.well-known/openid-configuration`), scopes `openid profile`,
 *    `prompt=select_account consent`, client credentials in the form body, PKCE off — as Better
 *    Auth's `roblox` provider does. The claims come from `apis.roblox.com/oauth/v1/userinfo`;
 *    only profile claims are asked for, so there is **no email claim** → link-only: an explicit
 *    link and the subsequent sign-in work, and a fresh sign-in is refused with
 *    `OAuthEmailRequired`.
 *  - **Kick (OLO-9.38):** Kick OAuth 2.1 on fixed endpoints mirrored from Better Auth's `kick`
 *    provider (`id.kick.com/oauth/authorize`, `id.kick.com/oauth/token`), scope `user:read`,
 *    client credentials in the form body, PKCE on (Kick requires it). The claims come from
 *    `api.kick.com/public/v1/users`, which returns an email with **no verified claim** (Better
 *    Auth `kick()` hard-codes `emailVerified: false`) → fail-closed link-first: an explicit link
 *    and the subsequent sign-in work, and the email never joins or creates an account.
 *  - **PayPal (OLO-9.45):** Log in with PayPal on OIDC discovery
 *    (`www.paypal.com/.well-known/openid-configuration`, or `www.sandbox.paypal.com` when the
 *    optional `PAYPAL_ENVIRONMENT` is `sandbox`), scopes `openid email profile`, client credentials
 *    in an HTTP Basic header (PayPal's token endpoint requires it), PKCE off — as Better Auth's
 *    `paypal` provider does. The claims come from the Identity API userinfo
 *    (`api-m[.sandbox].paypal.com/v1/identity/oauth2/userinfo?schema=paypalv1.1`), bound to the
 *    id token's `sub`; PayPal's native `email_verified` claim → **trusted** when true, fail-closed
 *    via `resolveOAuthEmailVerified` otherwise (`paypal-environment.ts`).
 *  - **Polar (OLO-9.46):** Polar OAuth 2.0 / OIDC on fixed endpoints mirrored from Better Auth's
 *    `polar` provider (`polar.sh/oauth2/authorize`, `api.polar.sh/v1/oauth2/token`), scopes
 *    `openid profile email`, client credentials in the form body, PKCE on — as the helper does.
 *    The claims come from `api.polar.sh/v1/oauth2/userinfo`, keyed on `sub` (or the helper's
 *    `id`) and bound to the id token's `sub`; Polar's native `email_verified` claim → **trusted**
 *    when true, fail-closed via `resolveOAuthEmailVerified` otherwise.
 *  - **Patreon (OLO-9.47):** Patreon OAuth 2.0 on fixed endpoints mirrored from Better Auth's
 *    `patreon` provider (`www.patreon.com/oauth2/authorize`, `www.patreon.com/api/oauth2/token`),
 *    scope `identity[email]`, client credentials in the form body, no PKCE — as the helper does.
 *    The claims come from the API v2 identity resource, keyed on `data.id`; its
 *    `is_email_verified` attribute is normalized to `email_verified` → **trusted** only when
 *    exactly true, fail-closed otherwise.
 *  - **Gumroad (OLO-9.48):** Gumroad OAuth 2.0 on fixed endpoints mirrored from Better Auth's
 *    `gumroad` provider (`gumroad.com/oauth/authorize`, `api.gumroad.com/oauth/token`), scope
 *    `view_profile`, client credentials in the form body, no PKCE — as the helper does. The claims
 *    come from `api.gumroad.com/v2/user`, keyed on `user.user_id`; the user's email carries **no
 *    verified claim** (Better Auth `gumroad()` hard-codes `emailVerified: false`) → fail-closed
 *    link-first: an explicit link and the subsequent sign-in work, the email never joins or
 *    creates an account.
 *  - **Paybin (OLO-9.49):** Paybin OIDC on fixed endpoints mirrored from Better Auth's `paybin`
 *    provider (`idp.paybin.io/oauth2/authorize`, `idp.paybin.io/oauth2/token`), scopes
 *    `openid email profile`, client credentials in the form body, PKCE (`S256`) — as the helper
 *    does. The claims come from the id token, which must name the Paybin issuer and this client as
 *    its audience, keyed on `sub`; its native `email_verified` claim → **trusted** only when true,
 *    fail-closed otherwise.
 *  - **nOAuth hardening (OLO-1.4):** azure id-token claims (`oid`/`upn`/`xms_edov`/…) pass through
 *    untouched so the engine's `resolveEntraEmailVerified` still rejects a forged token.
 *  - **The account-resolution decision (OLO-1.x):** every callback runs through
 *    `resolveBetterAuthOAuthSignIn` (OLO-10.6). Admit → Better Auth establishes the session; any
 *    non-admit outcome (login error, onboarding, link) is steered to the engine's exact redirect
 *    path via the request-scoped {@link oauthRedirectOverrideStore} (see below).
 *
 * **Lifecycle placement (the piece OLO-10.6 deferred to this ticket).** Better Auth's generic
 * callback fetches the profile through `getUserInfo(tokens)` *before* it creates or links any user
 * (`api/routes/callback.mjs`); a custom `getUserInfo` therefore fully owns the decision. On
 * a non-admit it returns `null`, which makes Better Auth redirect to its OAuth error URL — and the
 * handler wrapper in `auth.ts` rewrites that redirect's `Location` to the engine's byte-identical
 * `/login?error=<code>` / `/signup/oauth?…` / linked-accounts path (OLO-1.5 contract). The override
 * travels on an {@link AsyncLocalStorage} scoped to the single callback request, so it is race-free.
 *
 * Scope note (OLO-10.7): this module wires the providers, the normalization, the `hd` gate, and the
 * resolution invocation, proven by `tests/better-auth-oauth-providers.test.ts`. Per-request
 * DB-over-env provider resolution is now implemented (OLO-10.8): `auth.ts` feeds the resolver's merged
 * env into {@link buildGenericOAuthConfigs} and rebuilds the instance when {@link providerConfigSignature}
 * changes. Account/identity-table parity (10.9) and the live mock-provider e2e journey (10.13) are
 * sequenced after this ticket.
 */

import { AsyncLocalStorage } from 'node:async_hooks';
import { createHash } from 'node:crypto';

import type { GenericOAuthConfig, GenericOAuthUserInfo } from 'better-auth/plugins/generic-oauth';
import type { OAuth2Tokens } from 'better-auth/oauth2';

import {
  AUTH_ERROR_CODES,
  canonicalizeEmail,
  resolveEntraEmailVerified,
  resolveOAuthEmailVerified,
  loginErrorRedirect,
  type ResolutionStore,
} from './account-resolution';
import {
  resolveBetterAuthOAuthSignInDetailed,
  type BetterAuthOAuthContext,
} from './better-auth-account-resolution';
import { resolutionStore } from './resolution-store';
import { enabledProviders, readEnvString } from './provider-registry';
import {
  BITBUCKET_OAUTH_SCOPE,
  GITHUB_OAUTH_SCOPE,
  GITLAB_OAUTH_SCOPE,
  githubApiBaseUrl,
  gitlabBaseUrl,
  resolveGithubVerifiedEmail,
  resolveGitlabEmailVerified,
  type GithubEmailEntry,
  resolveBitbucketVerifiedEmail,
} from './verified-email';
import {
  assertGoogleHostedDomain,
  googleIssuerBaseUrl,
  googleWorkspaceDomain,
  type GoogleProfile,
} from './google-workspace-domain';
import { oktaIssuerBaseUrl } from './okta-issuer';
import { cognitoIssuerBaseUrl } from './cognito-issuer';
import { keycloakIssuerBaseUrl } from './keycloak-issuer';
import { oidcIssuerBaseUrl, oidcScopes } from './oidc-issuer';
import { auth0IssuerBaseUrl } from './auth0-issuer';
import { salesforceIssuerBaseUrl, salesforceUserInfoUrl } from './salesforce-issuer';
import { paypalDiscoveryUrl, paypalUserInfoUrl } from './paypal-environment';
import { entraAuthorityBaseUrl, entraIdProfile, type EntraIdProfile } from './entra-provider';
import {
  APPLE_AUTHORIZE_URL,
  APPLE_ISSUER,
  APPLE_SCOPES,
  APPLE_TOKEN_URL,
  appleCredentials,
  createAppleClientSecret,
  currentAppleFirstConsentName,
} from './apple-sign-in';

/* ── Request-scoped redirect override ──────────────────────────────────────────────────────── */

/**
 * Per-request carrier that lets a provider's `getUserInfo` steer the callback's final redirect to
 * the account-resolution engine's exact path. `auth.ts` runs `auth.handler` inside this async
 * context (`runWithOauthRedirectOverride`); `getUserInfo` writes the path on a non-admit
 * (`setOauthRedirectOverride`); the handler wrapper then rewrites the redirect `Location`
 * (`applyOauthRedirectOverride`). Scoped to the single callback request, so concurrent sign-ins
 * never see each other's override.
 */
export const oauthRedirectOverrideStore = new AsyncLocalStorage<{
  redirect: string | null;
  /**
   * The user the account-resolution engine admitted in this request's `getUserInfo` (#7823). The
   * OAuth session guard (`oauth-session-guard.ts`) refuses a session for anyone else.
   */
  resolvedUserId?: string | null;
}>();

/**
 * Run `fn` inside a fresh redirect-override scope. `auth.ts`'s `betterAuthHandler` wraps every
 * Better Auth request in this so `getUserInfo` (deep inside the generic-OAuth callback) can publish
 * a redirect back out to the handler boundary.
 *
 * @param fn The work to run (typically `auth.handler(request)`).
 * @returns Whatever `fn` resolves to.
 */
export function runWithOauthRedirectOverride<T>(fn: () => Promise<T>): Promise<T> {
  return oauthRedirectOverrideStore.run({ redirect: null, resolvedUserId: null }, fn);
}

/**
 * Record the user the engine admitted for this callback (#7823). No-ops outside a scope.
 *
 * @param userId The admitted apiome user id.
 */
export function setOauthResolvedUserId(userId: string): void {
  const scope = oauthRedirectOverrideStore.getStore();
  if (scope) scope.resolvedUserId = userId;
}

/**
 * The user the engine admitted in this request's provider callback, or null when it admitted no
 * one (or no scope is active).
 *
 * @returns The admitted user id, or null.
 */
export function getOauthResolvedUserId(): string | null {
  return oauthRedirectOverrideStore.getStore()?.resolvedUserId ?? null;
}

/**
 * Record the exact path the callback should redirect to instead of completing the sign-in. No-ops
 * when called outside a redirect-override scope (e.g. a unit test driving `getUserInfo` directly),
 * so the resolution outcome is still returned to the caller.
 *
 * @param path The engine's redirect path (`/login?error=…`, `/signup/oauth?…`, linked-accounts).
 */
export function setOauthRedirectOverride(path: string): void {
  const scope = oauthRedirectOverrideStore.getStore();
  if (scope) scope.redirect = path;
}

/**
 * The redirect path a provider's `getUserInfo` published for the current request, or null when the
 * sign-in was admitted (or no scope is active).
 *
 * @returns The override path, or null.
 */
export function getOauthRedirectOverride(): string | null {
  return oauthRedirectOverrideStore.getStore()?.redirect ?? null;
}

/**
 * Rewrite a Better Auth redirect `Response`'s `Location` to the engine's override path when one was
 * published for this request. Leaves non-redirect responses and un-overridden redirects untouched,
 * so an admitted sign-in flows to Better Auth's own callback URL exactly as normal.
 *
 * @param response The response Better Auth's handler produced.
 * @returns The response, with `Location` swapped to the engine's path when an override is set.
 */
export function applyOauthRedirectOverride(response: Response): Response {
  const override = getOauthRedirectOverride();
  if (!override) return response;
  if (response.status < 300 || response.status >= 400) return response;
  const headers = new Headers(response.headers);
  headers.set('Location', override);
  return new Response(response.body, {
    status: response.status,
    statusText: response.statusText,
    headers,
  });
}

/* ── Token / profile helpers ───────────────────────────────────────────────────────────────── */

/** Minimal fetch shape, injectable so tests never touch the network. */
export type FetchLike = (
  url: string,
  init: {
    headers: Record<string, string>;
    method?: string;
    body?: string;
  }
) => Promise<{ ok: boolean; json: () => Promise<unknown> }>;

/** Remove a single trailing slash so `${base}/path` never doubles the separator. */
function stripTrailingSlash(url: string): string {
  return url.endsWith('/') ? url.slice(0, -1) : url;
}

/**
 * Base URL of GitHub's OAuth **web** endpoints (`/login/oauth/authorize`, `…/access_token`).
 * Overridable via `GITHUB_OAUTH_BASE_URL` for the mocked-provider e2e journey (OLO-7.4); defaults
 * to the real host. (This was the sole GitHub base-URL helper once NextAuth and its provider factory
 * were removed at the OLO-10.14 cutover.)
 *
 * @param env Environment to read (injectable for tests; defaults to `process.env`).
 * @returns The base URL without a trailing slash.
 */
export function githubOauthWebBaseUrl(
  env: Record<string, string | undefined> = process.env
): string {
  return stripTrailingSlash(readEnvString(env, 'GITHUB_OAUTH_BASE_URL') ?? 'https://github.com');
}

/**
 * Fetch a JSON resource with the OAuth bearer token, failing **soft**: any transport error, non-2xx
 * response, or malformed body yields null (the caller then resolves to unverified rather than
 * crashing the whole sign-in round trip — the same fail-closed posture as `verified-email.ts`).
 *
 * @param url Absolute URL to fetch.
 * @param accessToken The OAuth access token from the code exchange.
 * @param fetchImpl Fetch implementation (injectable for tests; defaults to global fetch).
 * @param extraHeaders Extra request headers a provider's API requires (e.g. `Notion-Version`).
 * @returns The parsed JSON body, or null when it could not be retrieved.
 */
async function fetchJsonWithToken(
  url: string,
  accessToken: string,
  fetchImpl: FetchLike,
  extraHeaders: Record<string, string> = {}
): Promise<unknown> {
  try {
    const res = await fetchImpl(url, {
      headers: {
        Authorization: `Bearer ${accessToken}`,
        Accept: 'application/json',
        'User-Agent': 'apiome',
        ...extraHeaders,
      },
    });
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

/**
 * Decode the claim set from a JWT (an OIDC id token) without verifying its signature: split off the
 * payload segment, base64url-decode it, and JSON-parse. Signature verification is Better Auth's job
 * during the code exchange; this only reads the already-validated claims. Fail-soft to null on any
 * malformed input.
 *
 * @param idToken The compact-serialization JWT, or null/undefined.
 * @returns The decoded claim object, or null when the token is absent or unparseable.
 */
export function decodeJwtClaims(idToken: string | null | undefined): Record<string, unknown> | null {
  if (typeof idToken !== 'string') return null;
  const segments = idToken.split('.');
  if (segments.length < 2) return null;
  try {
    const json = Buffer.from(segments[1], 'base64url').toString('utf8');
    const claims = JSON.parse(json);
    return claims && typeof claims === 'object' ? (claims as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

/* ── Per-provider profile normalization ────────────────────────────────────────────────────── */

/**
 * The facts a provider's `getUserInfo` gathers before the resolution engine runs: the stable
 * provider-side account id, the raw profile (with `email_verified` normalized onto it where the
 * provider does not carry it natively), and the display fields Better Auth stores on the user.
 */
export interface NormalizedOAuthProfile {
  /** Stable provider-side id → `account.providerAccountId` (github/gitlab `id`, `sub`, azure `oid`). */
  accountId: string;
  /** Raw provider profile / id-token claims, with `email_verified` stamped for github/gitlab. */
  profile: Record<string, unknown>;
  /** The resolved sign-in email (github may adopt the primary address from `/user/emails`). */
  email: string | null;
  /** Display name for the Better Auth user record. */
  name: string | null;
  /** Avatar URL for the Better Auth user record (null for azure — no Graph photo fetch). */
  image: string | null;
}

/**
 * Normalize a GitHub sign-in: fetch `/user`, consult `/user/emails`, and stamp the resolved
 * address + `email_verified` onto the profile (OLO-2.5 parity). Both endpoints honour the
 * `GITHUB_API_BASE_URL` override (OLO-7.4).
 */
async function normalizeGithub(
  tokens: OAuth2Tokens,
  env: Record<string, string | undefined>,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const accessToken = tokens.accessToken ?? '';
  const apiBase = githubApiBaseUrl(env);
  const profileBody = await fetchJsonWithToken(`${apiBase}/user`, accessToken, fetchImpl);
  const profile: Record<string, unknown> =
    profileBody && typeof profileBody === 'object' ? { ...(profileBody as object) } : {};
  const emailsBody = await fetchJsonWithToken(`${apiBase}/user/emails`, accessToken, fetchImpl);
  const entries = Array.isArray(emailsBody) ? (emailsBody as GithubEmailEntry[]) : null;

  const resolution = resolveGithubVerifiedEmail(
    typeof profile.email === 'string' ? profile.email : null,
    entries
  );
  profile.email = resolution.email;
  profile.email_verified = resolution.emailVerified;

  return {
    accountId: profile.id != null ? String(profile.id) : '',
    profile,
    email: resolution.email,
    name:
      (typeof profile.name === 'string' && profile.name) ||
      (typeof profile.login === 'string' && profile.login) ||
      null,
    image: typeof profile.avatar_url === 'string' ? profile.avatar_url : null,
  };
}

/**
 * Normalize a GitLab sign-in: fetch `/api/v4/user` and stamp `email_verified` from the
 * `confirmed_at` evidence (OLO-2.5 parity). The endpoint honours the `GITLAB_BASE_URL` override.
 */
async function normalizeGitlab(
  tokens: OAuth2Tokens,
  env: Record<string, string | undefined>,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const accessToken = tokens.accessToken ?? '';
  const body = await fetchJsonWithToken(`${gitlabBaseUrl(env)}/api/v4/user`, accessToken, fetchImpl);
  const profile: Record<string, unknown> =
    body && typeof body === 'object' ? { ...(body as object) } : {};
  profile.email_verified = resolveGitlabEmailVerified(profile);

  const accountId = profile.id != null ? String(profile.id) : profile.sub != null ? String(profile.sub) : '';
  return {
    accountId,
    profile,
    email: typeof profile.email === 'string' ? profile.email : null,
    name:
      (typeof profile.name === 'string' && profile.name) ||
      (typeof profile.username === 'string' && profile.username) ||
      null,
    image: typeof profile.avatar_url === 'string' ? profile.avatar_url : null,
  };
}

/**
 * Normalize a Google sign-in: decode the id-token claims (native `email_verified` + `hd`) and
 * enforce the Workspace-domain gate before anything else, so an out-of-domain account is rejected
 * (OLO-9.2). Discovery is pointed at `googleIssuerBaseUrl`, so the e2e journey can substitute a mock
 * issuer (OLO-7.4).
 *
 * @throws Error (via {@link assertGoogleHostedDomain}) when the domain gate rejects the account.
 */
function normalizeGoogle(
  tokens: OAuth2Tokens,
  env: Record<string, string | undefined>
): NormalizedOAuthProfile {
  const claims = (decodeJwtClaims(tokens.idToken) ?? {}) as GoogleProfile;
  assertGoogleHostedDomain(claims, googleWorkspaceDomain(env));
  return {
    accountId: typeof claims.sub === 'string' ? claims.sub : '',
    profile: claims,
    email: typeof claims.email === 'string' ? claims.email : null,
    name: typeof claims.name === 'string' ? claims.name : null,
    image: typeof claims.picture === 'string' ? claims.picture : null,
  };
}

/**
 * Normalize an azure (Microsoft Entra ID) sign-in: decode the id-token claims and pass them through
 * untouched — the engine's `resolveEntraEmailVerified` reads `oid`/`upn`/`xms_edov`/`email_verified`
 * for the nOAuth hardening (OLO-1.4). `oid` (falling back to `sub`) is the stable provider id.
 */
function normalizeAzure(tokens: OAuth2Tokens): NormalizedOAuthProfile {
  const claims = (decodeJwtClaims(tokens.idToken) ?? {}) as EntraIdProfile;
  const mapped = entraIdProfile(claims);
  return {
    accountId: mapped.id ? String(mapped.id) : '',
    profile: claims as Record<string, unknown>,
    email: mapped.email,
    name: mapped.name,
    image: null,
  };
}

/**
 * Normalize an Okta sign-in: decode the id-token claims (native `email_verified`) and pass them
 * through so `resolveOAuthEmailVerified` fail-closes when the claim is absent/false (OLO-9.3).
 * Discovery is pointed at `oktaIssuerBaseUrl` (`OKTA_ISSUER`).
 */
function normalizeOkta(tokens: OAuth2Tokens): NormalizedOAuthProfile {
  const claims = (decodeJwtClaims(tokens.idToken) ?? {}) as Record<string, unknown>;
  return {
    accountId: typeof claims.sub === 'string' ? claims.sub : '',
    profile: claims,
    email: typeof claims.email === 'string' ? claims.email : null,
    name: typeof claims.name === 'string' ? claims.name : null,
    image: typeof claims.picture === 'string' ? claims.picture : null,
  };
}

/**
 * Normalize an Amazon Cognito (`aws`) sign-in: decode the id-token claims (native
 * `email_verified`) and pass them through so `resolveOAuthEmailVerified` fail-closes when the
 * claim is absent/false (OLO-9.4). Discovery is pointed at `cognitoIssuerBaseUrl`
 * (`COGNITO_ISSUER` = user-pool issuer). Cognito does not emit a picture claim by default.
 */
function normalizeAws(tokens: OAuth2Tokens): NormalizedOAuthProfile {
  const claims = (decodeJwtClaims(tokens.idToken) ?? {}) as Record<string, unknown>;
  return {
    accountId: typeof claims.sub === 'string' ? claims.sub : '',
    profile: claims,
    email: typeof claims.email === 'string' ? claims.email : null,
    name:
      (typeof claims.name === 'string' && claims.name) ||
      (typeof claims['cognito:username'] === 'string' && claims['cognito:username']) ||
      null,
    image: typeof claims.picture === 'string' ? claims.picture : null,
  };
}

/**
 * Normalize a Keycloak sign-in: decode the id-token claims (native `email_verified`) and pass
 * them through so `resolveOAuthEmailVerified` fail-closes when the claim is absent/false
 * (OLO-9.5). Discovery is pointed at `keycloakIssuerBaseUrl` (`KEYCLOAK_ISSUER` = realm issuer).
 * Falls back to `preferred_username` when `name` is absent (common Keycloak default mapper set).
 */
function normalizeKeycloak(tokens: OAuth2Tokens): NormalizedOAuthProfile {
  const claims = (decodeJwtClaims(tokens.idToken) ?? {}) as Record<string, unknown>;
  return {
    accountId: typeof claims.sub === 'string' ? claims.sub : '',
    profile: claims,
    email: typeof claims.email === 'string' ? claims.email : null,
    name:
      (typeof claims.name === 'string' && claims.name) ||
      (typeof claims.preferred_username === 'string' && claims.preferred_username) ||
      null,
    image: typeof claims.picture === 'string' ? claims.picture : null,
  };
}

/**
 * Normalize a generic OIDC sign-in: decode the id-token claims (native `email_verified`) and
 * pass them through so `resolveOAuthEmailVerified` fail-closes when the claim is absent/false
 * (OLO-9.6). Discovery is pointed at `oidcIssuerBaseUrl` (`OIDC_ISSUER`). Falls back to
 * `preferred_username` when `name` is absent (common default mapper set across IdPs).
 */
function normalizeOidc(tokens: OAuth2Tokens): NormalizedOAuthProfile {
  const claims = (decodeJwtClaims(tokens.idToken) ?? {}) as Record<string, unknown>;
  return {
    accountId: typeof claims.sub === 'string' ? claims.sub : '',
    profile: claims,
    email: typeof claims.email === 'string' ? claims.email : null,
    name:
      (typeof claims.name === 'string' && claims.name) ||
      (typeof claims.preferred_username === 'string' && claims.preferred_username) ||
      null,
    image: typeof claims.picture === 'string' ? claims.picture : null,
  };
}

/**
 * Normalize an Auth0 sign-in: decode the id-token claims (native `email_verified`) and pass
 * them through so `resolveOAuthEmailVerified` fail-closes when the claim is absent/false
 * (OLO-9.7). Discovery is pointed at `auth0IssuerBaseUrl` (`AUTH0_ISSUER` = tenant issuer,
 * e.g. `https://acme.auth0.com`). Falls back to `nickname` when `name` is absent (common Auth0
 * default).
 */
function normalizeAuth0(tokens: OAuth2Tokens): NormalizedOAuthProfile {
  const claims = (decodeJwtClaims(tokens.idToken) ?? {}) as Record<string, unknown>;
  return {
    accountId: typeof claims.sub === 'string' ? claims.sub : '',
    profile: claims,
    email: typeof claims.email === 'string' ? claims.email : null,
    name:
      (typeof claims.name === 'string' && claims.name) ||
      (typeof claims.nickname === 'string' && claims.nickname) ||
      null,
    image: typeof claims.picture === 'string' ? claims.picture : null,
  };
}

/** LINE Login v2.1 userinfo endpoint (Better Auth `line()` helper). */
const LINE_USERINFO_URL = 'https://api.line.me/oauth2/v2.1/userinfo';

/** VK ID endpoints (Better Auth `vk()` helper). */
const VK_AUTHORIZE_URL = 'https://id.vk.com/authorize';
const VK_TOKEN_URL = 'https://id.vk.com/oauth2/auth';
const VK_USERINFO_URL = 'https://id.vk.com/oauth2/user_info';

/** WeChat Open Platform Website App endpoints (Better Auth `wechat()` helper). */
const WECHAT_AUTHORIZE_URL = 'https://open.weixin.qq.com/connect/qrconnect#wechat_redirect';
const WECHAT_TOKEN_URL = 'https://api.weixin.qq.com/sns/oauth2/access_token';
const WECHAT_USERINFO_URL = 'https://api.weixin.qq.com/sns/userinfo';

/** Atlassian OAuth 2.0 (3LO) endpoints and the User Identity API profile resource (OLO-9.8). */
const ATLASSIAN_AUTHORIZE_URL = 'https://auth.atlassian.com/authorize';
const ATLASSIAN_TOKEN_URL = 'https://auth.atlassian.com/oauth/token';
const ATLASSIAN_USERINFO_URL = 'https://api.atlassian.com/me';
/** The `audience` Atlassian's authorize endpoint requires for tokens that call `api.atlassian.com`. */
const ATLASSIAN_AUDIENCE = 'api.atlassian.com';

/** Bitbucket Cloud OAuth 2.0 endpoints and the 2.0 REST API user resources (OLO-9.9). */
const BITBUCKET_AUTHORIZE_URL = 'https://bitbucket.org/site/oauth2/authorize';
const BITBUCKET_TOKEN_URL = 'https://bitbucket.org/site/oauth2/access_token';
const BITBUCKET_USERINFO_URL = 'https://api.bitbucket.org/2.0/user';
/** The emails list, asked for at the API's largest page so the primary address is on page one. */
const BITBUCKET_EMAILS_URL = 'https://api.bitbucket.org/2.0/user/emails?pagelen=100';

/** Sign in with Slack: the fixed OIDC discovery document and its userinfo resource (OLO-9.17). */
const SLACK_DISCOVERY_URL = 'https://slack.com/.well-known/openid-configuration';
const SLACK_USERINFO_URL = 'https://slack.com/api/openid.connect.userInfo';
/** Slack's namespaced claim carrying the Slack user id (the same value as `sub`). */
const SLACK_USER_ID_CLAIM = 'https://slack.com/user_id';

/** Sign In with LinkedIn: the fixed OIDC discovery document and its userinfo resource (OLO-9.18). */
const LINKEDIN_DISCOVERY_URL = 'https://www.linkedin.com/oauth/.well-known/openid-configuration';
const LINKEDIN_USERINFO_URL = 'https://api.linkedin.com/v2/userinfo';

/** Discord OAuth 2.0: fixed endpoints, mirrored from Better Auth's `discord` provider (OLO-9.19). */
const DISCORD_AUTHORIZE_URL = 'https://discord.com/api/oauth2/authorize';
const DISCORD_TOKEN_URL = 'https://discord.com/api/oauth2/token';
const DISCORD_USERINFO_URL = 'https://discord.com/api/users/@me';
/** Discord's image CDN, which serves user avatars and the default (embed) avatars. */
const DISCORD_CDN_URL = 'https://cdn.discordapp.com';

/** Notion OAuth 2.0: fixed endpoints, mirrored from Better Auth's `notion` provider (OLO-9.21). */
const NOTION_AUTHORIZE_URL = 'https://api.notion.com/v1/oauth/authorize';
const NOTION_TOKEN_URL = 'https://api.notion.com/v1/oauth/token';
const NOTION_USERINFO_URL = 'https://api.notion.com/v1/users/me';
/** The Notion API version sent as `Notion-Version` (required on every API call but the exchange). */
const NOTION_API_VERSION = '2022-06-28';

/** Figma OAuth 2.0: fixed endpoints, mirrored from Better Auth's `figma` provider (OLO-9.22). */
const FIGMA_AUTHORIZE_URL = 'https://www.figma.com/oauth';
const FIGMA_TOKEN_URL = 'https://api.figma.com/v1/oauth/token';
const FIGMA_USERINFO_URL = 'https://api.figma.com/v1/me';

/** Linear OAuth 2.0: fixed endpoints, mirrored from Better Auth's `linear` provider (OLO-9.23). */
const LINEAR_AUTHORIZE_URL = 'https://linear.app/oauth/authorize';
const LINEAR_TOKEN_URL = 'https://api.linear.app/oauth/token';
/** Linear has no REST userinfo endpoint: the signed-in user is the GraphQL `viewer`. */
const LINEAR_GRAPHQL_URL = 'https://api.linear.app/graphql';
/** The `viewer` fields the normalizer maps — the identity subset of Better Auth's `linear()` query. */
const LINEAR_VIEWER_QUERY = 'query { viewer { id name email avatarUrl } }';

/** Dropbox OAuth 2.0: fixed endpoints, mirrored from Better Auth's `dropbox` provider (OLO-9.24). */
const DROPBOX_AUTHORIZE_URL = 'https://www.dropbox.com/oauth2/authorize';
const DROPBOX_TOKEN_URL = 'https://api.dropboxapi.com/oauth2/token';
/** Dropbox's user resource is an RPC endpoint: a POST with no body, not a GET. */
const DROPBOX_USERINFO_URL = 'https://api.dropboxapi.com/2/users/get_current_account';

/** Zoom OAuth 2.0: fixed endpoints, mirrored from Better Auth's `zoom` provider (OLO-9.25). */
const ZOOM_AUTHORIZE_URL = 'https://zoom.us/oauth/authorize';
const ZOOM_TOKEN_URL = 'https://zoom.us/oauth/token';
const ZOOM_USERINFO_URL = 'https://api.zoom.us/v2/users/me';

/**
 * Sign in with Hugging Face: the fixed OIDC discovery document and its userinfo resource
 * (OLO-9.26).
 */
const HUGGINGFACE_DISCOVERY_URL = 'https://huggingface.co/.well-known/openid-configuration';
const HUGGINGFACE_USERINFO_URL = 'https://huggingface.co/oauth/userinfo';

/** Sign in with Vercel: fixed endpoints, mirrored from Better Auth's `vercel` provider (OLO-9.27). */
const VERCEL_AUTHORIZE_URL = 'https://vercel.com/oauth/authorize';
const VERCEL_TOKEN_URL = 'https://api.vercel.com/login/oauth/token';
const VERCEL_USERINFO_URL = 'https://api.vercel.com/login/oauth/userinfo';

/** Login with Railway: fixed endpoints, mirrored from Better Auth's `railway` provider (OLO-9.28). */
const RAILWAY_AUTHORIZE_URL = 'https://backboard.railway.com/oauth/auth';
const RAILWAY_TOKEN_URL = 'https://backboard.railway.com/oauth/token';
const RAILWAY_USERINFO_URL = 'https://backboard.railway.com/oauth/me';

/** HubSpot OAuth: fixed endpoints, mirrored from Better Auth's `hubspot` provider (OLO-9.29). */
const HUBSPOT_AUTHORIZE_URL = 'https://app.hubspot.com/oauth/authorize';
const HUBSPOT_TOKEN_URL = 'https://api.hubapi.com/oauth/v1/token';
/** HubSpot has no userinfo endpoint: the token-info resource takes the access token in its path. */
const HUBSPOT_TOKEN_INFO_URL = 'https://api.hubapi.com/oauth/v1/access-tokens';

/** Facebook Login: fixed Graph v24.0 endpoints, mirrored from Better Auth's `facebook` provider (OLO-9.31). */
const FACEBOOK_AUTHORIZE_URL = 'https://www.facebook.com/v24.0/dialog/oauth';
const FACEBOOK_TOKEN_URL = 'https://graph.facebook.com/v24.0/oauth/access_token';
/** Graph token inspection: proves an access token was issued to this app, and for which user. */
const FACEBOOK_DEBUG_TOKEN_URL = 'https://graph.facebook.com/debug_token';
/** Graph profile resource with the helper's default field list. */
const FACEBOOK_PROFILE_URL = 'https://graph.facebook.com/me?fields=id,name,email,picture';

/** X / Twitter OAuth 2.0: fixed endpoints, mirrored from Better Auth's `twitter` provider (OLO-9.32). */
const TWITTER_AUTHORIZE_URL = 'https://x.com/i/oauth2/authorize';
const TWITTER_TOKEN_URL = 'https://api.x.com/2/oauth2/token';
/** The authenticated user (`id`, `name`, `username`) plus the avatar, as the helper reads it. */
const TWITTER_PROFILE_URL = 'https://api.x.com/2/users/me?user.fields=profile_image_url';
/**
 * The authenticated user's email, requested apart from the profile as the helper does: X answers
 * it only with the `users.email` scope, so a refusal here must not cost the identity.
 */
const TWITTER_EMAIL_URL = 'https://api.x.com/2/users/me?user.fields=confirmed_email';

/** Reddit OAuth 2.0: fixed endpoints, mirrored from Better Auth's `reddit` provider (OLO-9.33). */
const REDDIT_AUTHORIZE_URL = 'https://www.reddit.com/api/v1/authorize';
const REDDIT_TOKEN_URL = 'https://www.reddit.com/api/v1/access_token';
/** The authenticated account (`id`, `name`, `icon_img`, `has_verified_email`), as the helper reads it. */
const REDDIT_ME_URL = 'https://oauth.reddit.com/api/v1/me';

/** Spotify OAuth 2.0: fixed endpoints, mirrored from Better Auth's `spotify` provider (OLO-9.34). */
const SPOTIFY_AUTHORIZE_URL = 'https://accounts.spotify.com/authorize';
const SPOTIFY_TOKEN_URL = 'https://accounts.spotify.com/api/token';
/** The current user's profile (`id`, `display_name`, `email`, `images`), as the helper reads it. */
const SPOTIFY_ME_URL = 'https://api.spotify.com/v1/me';

/** Twitch OIDC: the fixed discovery document and the issuer its id tokens carry (OLO-9.35). */
const TWITCH_DISCOVERY_URL = 'https://id.twitch.tv/oauth2/.well-known/openid-configuration';
const TWITCH_ISSUER = 'https://id.twitch.tv/oauth2';
/**
 * The OIDC `claims` request Twitch needs before it puts the email in the id token: Twitch's id
 * token carries only `sub` / `preferred_username` and the standard claims unless the authorize
 * request names the others. The same set Better Auth's `twitch` provider requests.
 */
const TWITCH_ID_TOKEN_CLAIMS = JSON.stringify({
  id_token: { email: null, email_verified: null, preferred_username: null, picture: null },
});

/** TikTok Login Kit: fixed endpoints, mirrored from Better Auth's `tiktok` provider (OLO-9.36). */
const TIKTOK_AUTHORIZE_URL = 'https://www.tiktok.com/v2/auth/authorize';
const TIKTOK_TOKEN_URL = 'https://open.tiktokapis.com/v2/oauth/token/';
/** The authenticated user (`open_id`, `display_name`, `username`, `avatar_large_url`), as the helper reads it. */
const TIKTOK_USER_INFO_URL =
  'https://open.tiktokapis.com/v2/user/info/?fields=open_id,avatar_large_url,display_name,username';

/** Roblox OIDC: the fixed discovery document (OLO-9.37). */
const ROBLOX_DISCOVERY_URL = 'https://apis.roblox.com/oauth/.well-known/openid-configuration';
/** The OIDC userinfo endpoint (`sub`, `name`, `nickname`, `preferred_username`, `picture`), as the helper reads it. */
const ROBLOX_USER_INFO_URL = 'https://apis.roblox.com/oauth/v1/userinfo';

/** Kick OAuth 2.1: fixed endpoints, mirrored from Better Auth's `kick` provider (OLO-9.38). */
const KICK_AUTHORIZE_URL = 'https://id.kick.com/oauth/authorize';
const KICK_TOKEN_URL = 'https://id.kick.com/oauth/token';
/** The authorized user (`data[0]`: `user_id`, `name`, `email`, `profile_picture`), as the helper reads it. */
const KICK_USERS_URL = 'https://api.kick.com/public/v1/users';

/** Polar OAuth 2.0 / OIDC: fixed endpoints, mirrored from Better Auth's `polar` provider (OLO-9.46). */
const POLAR_AUTHORIZE_URL = 'https://polar.sh/oauth2/authorize';
const POLAR_TOKEN_URL = 'https://api.polar.sh/v1/oauth2/token';
/** The userinfo endpoint (`sub`, `name`, `email`, `email_verified`), as the helper reads it. */
const POLAR_USER_INFO_URL = 'https://api.polar.sh/v1/oauth2/userinfo';

/** Patreon OAuth 2.0: fixed endpoints, mirrored from Better Auth's `patreon` provider (OLO-9.47). */
const PATREON_AUTHORIZE_URL = 'https://www.patreon.com/oauth2/authorize';
const PATREON_TOKEN_URL = 'https://www.patreon.com/api/oauth2/token';
/** The API v2 identity resource with the user fields the helper requests (incl. `is_email_verified`). */
const PATREON_IDENTITY_URL =
  'https://www.patreon.com/api/oauth2/v2/identity?fields[user]=email,full_name,image_url,is_email_verified';

/** Gumroad OAuth 2.0: fixed endpoints, mirrored from Better Auth's `gumroad` provider (OLO-9.48). */
const GUMROAD_AUTHORIZE_URL = 'https://gumroad.com/oauth/authorize';
const GUMROAD_TOKEN_URL = 'https://api.gumroad.com/oauth/token';
/** The user resource (`success`, `user.user_id` / `name` / `email` / `profile_url`), as the helper reads it. */
const GUMROAD_USER_URL = 'https://api.gumroad.com/v2/user';

/** Paybin OIDC: fixed endpoints, mirrored from Better Auth's `paybin` provider (OLO-9.49). */
const PAYBIN_ISSUER = 'https://idp.paybin.io';
const PAYBIN_AUTHORIZE_URL = `${PAYBIN_ISSUER}/oauth2/authorize`;
const PAYBIN_TOKEN_URL = `${PAYBIN_ISSUER}/oauth2/token`;

/**
 * Normalize a LINE sign-in (OLO-9.41): prefer id-token claims (email arrives only when the
 * channel has approved email permission and the `email` scope was granted); fall back to the
 * LINE userinfo endpoint when the id token is absent. `email_verified` is honored when the claim
 * arrives; otherwise `resolveOAuthEmailVerified` fail-closes to link-first.
 */
async function normalizeLine(
  tokens: OAuth2Tokens,
  _env: Record<string, string | undefined>,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  let claims = (decodeJwtClaims(tokens.idToken) ?? null) as Record<string, unknown> | null;
  if (!claims && tokens.accessToken) {
    const body = await fetchJsonWithToken(LINE_USERINFO_URL, tokens.accessToken, fetchImpl);
    if (body && typeof body === 'object') {
      claims = body as Record<string, unknown>;
    }
  }
  const profile = claims ?? {};
  return {
    accountId: typeof profile.sub === 'string' ? profile.sub : '',
    profile,
    email: typeof profile.email === 'string' ? profile.email : null,
    name: typeof profile.name === 'string' ? profile.name : null,
    image: typeof profile.picture === 'string' ? profile.picture : null,
  };
}

/**
 * Fetch VK ID user_info via POST form body (`access_token` + `client_id`), matching Better Auth's
 * `vk()` helper. Fail-soft to null on any transport/parse error.
 */
async function fetchVkUserInfo(
  accessToken: string,
  clientId: string,
  fetchImpl: FetchLike
): Promise<Record<string, unknown> | null> {
  try {
    const formBody = new URLSearchParams({
      access_token: accessToken,
      client_id: clientId,
    }).toString();
    const res = await fetchImpl(VK_USERINFO_URL, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/x-www-form-urlencoded',
        Accept: 'application/json',
        'User-Agent': 'apiome',
      },
      body: formBody,
    });
    if (!res.ok) return null;
    const body = await res.json();
    return body && typeof body === 'object' ? (body as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

/**
 * Normalize a VK ID sign-in (OLO-9.42): POST `user_info` with the access token and client id,
 * then map the nested `user` object. VK returns email with the grant but does **not** assert a
 * verified claim (Better Auth hard-codes `emailVerified: false`) — leave `email_verified` unset
 * so `resolveOAuthEmailVerified` fail-closes to link-first. Do not treat `user.verified` (VK
 * account badge) as email verification.
 */
async function normalizeVk(
  tokens: OAuth2Tokens,
  env: Record<string, string | undefined>,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const accessToken = tokens.accessToken ?? '';
  const clientId = readEnvString(env, 'VK_CLIENT_ID') ?? '';
  const body = accessToken ? await fetchVkUserInfo(accessToken, clientId, fetchImpl) : null;
  const user =
    body && typeof body.user === 'object' && body.user !== null
      ? (body.user as Record<string, unknown>)
      : {};
  const first = typeof user.first_name === 'string' ? user.first_name : '';
  const last = typeof user.last_name === 'string' ? user.last_name : '';
  const name = `${first} ${last}`.trim() || null;
  return {
    accountId: typeof user.user_id === 'string' ? user.user_id : '',
    profile: user,
    email: typeof user.email === 'string' ? user.email : null,
    name,
    image: typeof user.avatar === 'string' ? user.avatar : null,
  };
}

/**
 * Exchange a WeChat authorization code for tokens via GET query params (`appid`/`secret`/`code`),
 * matching Better Auth's `wechat()` helper. WeChat is non-standard (no POST body, no `client_id`).
 * Stashes `openid`/`unionid` on `tokens.raw` for {@link normalizeWechat}.
 *
 * @param data Code-exchange inputs from Better Auth's generic-OAuth callback.
 * @param env Environment carrying `WECHAT_CLIENT_ID` / `WECHAT_CLIENT_SECRET`.
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns OAuth2 tokens plus `raw.openid` / `raw.unionid`.
 */
export async function exchangeWechatAuthorizationCode(
  data: { code: string; redirectURI: string; codeVerifier?: string; deviceId?: string },
  env: Record<string, string | undefined> = process.env,
  fetchImpl: FetchLike = fetch as unknown as FetchLike
): Promise<OAuth2Tokens> {
  const appid = readEnvString(env, 'WECHAT_CLIENT_ID') ?? '';
  const secret = readEnvString(env, 'WECHAT_CLIENT_SECRET') ?? '';
  const url =
    WECHAT_TOKEN_URL +
    '?' +
    new URLSearchParams({
      appid,
      secret,
      code: data.code,
      grant_type: 'authorization_code',
    }).toString();
  const res = await fetchImpl(url, {
    method: 'GET',
    headers: { Accept: 'application/json', 'User-Agent': 'apiome' },
  });
  if (!res.ok) {
    throw new Error('WeChat token exchange failed with a non-2xx response');
  }
  const body = (await res.json()) as Record<string, unknown>;
  if (body.errcode != null) {
    throw new Error(
      `WeChat token exchange failed: ${typeof body.errmsg === 'string' ? body.errmsg : 'unknown error'}`
    );
  }
  const accessToken = typeof body.access_token === 'string' ? body.access_token : undefined;
  const refreshToken = typeof body.refresh_token === 'string' ? body.refresh_token : undefined;
  const expiresIn = typeof body.expires_in === 'number' ? body.expires_in : undefined;
  const scopeStr = typeof body.scope === 'string' ? body.scope : '';
  return {
    tokenType: 'Bearer',
    accessToken,
    refreshToken,
    accessTokenExpiresAt:
      typeof expiresIn === 'number' ? new Date(Date.now() + expiresIn * 1000) : undefined,
    scopes: scopeStr ? scopeStr.split(',') : undefined,
    raw: {
      openid: typeof body.openid === 'string' ? body.openid : undefined,
      unionid: typeof body.unionid === 'string' ? body.unionid : undefined,
    },
  };
}

/**
 * Exchange a TikTok authorization code for tokens (OLO-9.36), matching Better Auth's `tiktok()`
 * helper: a form-encoded POST to `open.tiktokapis.com/v2/oauth/token/` carrying `client_key` (not
 * `client_id`), `client_secret`, `code`, `grant_type` and `redirect_uri`. The generic plugin's own
 * exchange always sends `client_id`, which TikTok does not accept, hence this custom `getToken`.
 * TikTok reports a failed exchange either as a non-2xx response or as an `error` field in a 200
 * body; both throw, so the callback ends in Better Auth's OAuth error redirect.
 *
 * @param data Code-exchange inputs from Better Auth's generic-OAuth callback.
 * @param env Environment carrying `TIKTOK_CLIENT_KEY` / `TIKTOK_CLIENT_SECRET`.
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns OAuth2 tokens (access token, optional refresh token, expiry and scopes).
 */
export async function exchangeTiktokAuthorizationCode(
  data: { code: string; redirectURI: string; codeVerifier?: string; deviceId?: string },
  env: Record<string, string | undefined> = process.env,
  fetchImpl: FetchLike = fetch as unknown as FetchLike
): Promise<OAuth2Tokens> {
  const body = new URLSearchParams({
    client_key: readEnvString(env, 'TIKTOK_CLIENT_KEY') ?? '',
    client_secret: readEnvString(env, 'TIKTOK_CLIENT_SECRET') ?? '',
    code: data.code,
    grant_type: 'authorization_code',
    redirect_uri: data.redirectURI,
  }).toString();
  const res = await fetchImpl(TIKTOK_TOKEN_URL, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/x-www-form-urlencoded',
      Accept: 'application/json',
      'User-Agent': 'apiome',
    },
    body,
  });
  if (!res.ok) {
    throw new Error('TikTok token exchange failed with a non-2xx response');
  }
  const json = (await res.json()) as Record<string, unknown> | null;
  if (!json || typeof json !== 'object' || json.error != null) {
    const description =
      json && typeof json.error_description === 'string' ? json.error_description : 'unknown error';
    throw new Error(`TikTok token exchange failed: ${description}`);
  }
  const accessToken = typeof json.access_token === 'string' ? json.access_token : undefined;
  const refreshToken = typeof json.refresh_token === 'string' ? json.refresh_token : undefined;
  const expiresIn = typeof json.expires_in === 'number' ? json.expires_in : undefined;
  const scopeStr = typeof json.scope === 'string' ? json.scope : '';
  return {
    tokenType: 'Bearer',
    accessToken,
    refreshToken,
    accessTokenExpiresAt:
      typeof expiresIn === 'number' ? new Date(Date.now() + expiresIn * 1000) : undefined,
    scopes: scopeStr ? scopeStr.split(',') : undefined,
  };
}

/**
 * Normalize a WeChat Open Platform sign-in (OLO-9.43): fetch `/sns/userinfo` with
 * `access_token` + `openid` from the custom token exchange. Identity is keyed on
 * `unionid` when present (stable across apps under the same open-platform account), else
 * `openid`. WeChat exposes **no email** → leave email null so the engine fail-closes to
 * link-only (`OAuthEmailRequired` on fresh sign-in).
 */
async function normalizeWechat(
  tokens: OAuth2Tokens,
  _env: Record<string, string | undefined>,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const accessToken = tokens.accessToken ?? '';
  const raw = tokens.raw && typeof tokens.raw === 'object' ? tokens.raw : {};
  const openid = typeof raw.openid === 'string' ? raw.openid : '';
  let profile: Record<string, unknown> = {};
  if (accessToken && openid) {
    const url =
      WECHAT_USERINFO_URL +
      '?' +
      new URLSearchParams({
        access_token: accessToken,
        openid,
        lang: 'zh_CN',
      }).toString();
    try {
      const res = await fetchImpl(url, {
        method: 'GET',
        headers: { Accept: 'application/json', 'User-Agent': 'apiome' },
      });
      if (res.ok) {
        const body = await res.json();
        if (body && typeof body === 'object' && (body as Record<string, unknown>).errcode == null) {
          profile = body as Record<string, unknown>;
        }
      }
    } catch {
      // Fail-soft: keep empty profile; identity still keys on token openid/unionid below.
    }
  }
  const profileOpenid = typeof profile.openid === 'string' ? profile.openid : openid;
  const unionid =
    typeof profile.unionid === 'string'
      ? profile.unionid
      : typeof raw.unionid === 'string'
        ? raw.unionid
        : '';
  // Prefer unionid (cross-app) when the open-platform account has bound multiple apps.
  const accountId = unionid || profileOpenid;
  return {
    accountId,
    profile: {
      ...profile,
      openid: profileOpenid || undefined,
      unionid: unionid || undefined,
    },
    email: null,
    name: typeof profile.nickname === 'string' ? profile.nickname : null,
    image: typeof profile.headimgurl === 'string' ? profile.headimgurl : null,
  };
}

/**
 * Normalize an Atlassian sign-in (OLO-9.8): fetch the User Identity API `/me` resource with the
 * access token and map `account_id` / `email` / `name` / `picture`. The profile is passed through
 * untouched, so `resolveOAuthEmailVerified` honors `email_verified` only when Atlassian sends it
 * as true; an absent or false claim fail-closes to link-first. A failed fetch yields an empty
 * profile (no account id, no email), which the engine refuses.
 *
 * @param tokens The tokens from the code exchange (only `accessToken` is read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizeAtlassian(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const accessToken = tokens.accessToken ?? '';
  const body = accessToken
    ? await fetchJsonWithToken(ATLASSIAN_USERINFO_URL, accessToken, fetchImpl)
    : null;
  const profile: Record<string, unknown> =
    body && typeof body === 'object' ? { ...(body as object) } : {};
  return {
    accountId: typeof profile.account_id === 'string' ? profile.account_id : '',
    profile,
    email: typeof profile.email === 'string' ? profile.email : null,
    name:
      (typeof profile.name === 'string' && profile.name) ||
      (typeof profile.nickname === 'string' && profile.nickname) ||
      null,
    image: typeof profile.picture === 'string' ? profile.picture : null,
  };
}

/**
 * Normalize a Bitbucket sign-in (OLO-9.9): fetch `/2.0/user`, then `/2.0/user/emails` — the profile
 * itself carries no email — and stamp the primary address + `email_verified` (its confirmed flag)
 * onto the profile before the resolution engine runs. The identity is keyed on the Bitbucket
 * `uuid` (falling back to the Atlassian `account_id`); the mutable `username` is never the key.
 * A failed fetch yields no account id / no email, which the engine refuses.
 *
 * @param tokens The tokens from the code exchange (only `accessToken` is read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizeBitbucket(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const accessToken = tokens.accessToken ?? '';
  const body = accessToken
    ? await fetchJsonWithToken(BITBUCKET_USERINFO_URL, accessToken, fetchImpl)
    : null;
  const profile: Record<string, unknown> =
    body && typeof body === 'object' ? { ...(body as object) } : {};
  const emailsBody = accessToken
    ? await fetchJsonWithToken(BITBUCKET_EMAILS_URL, accessToken, fetchImpl)
    : null;

  const resolution = resolveBitbucketVerifiedEmail(emailsBody);
  profile.email = resolution.email;
  profile.email_verified = resolution.emailVerified;

  const links = profile.links as { avatar?: { href?: unknown } } | null | undefined;
  const avatar = links?.avatar?.href;
  return {
    accountId:
      (typeof profile.uuid === 'string' && profile.uuid) ||
      (typeof profile.account_id === 'string' && profile.account_id) ||
      '',
    profile,
    email: resolution.email,
    name:
      (typeof profile.display_name === 'string' && profile.display_name) ||
      (typeof profile.nickname === 'string' && profile.nickname) ||
      (typeof profile.username === 'string' && profile.username) ||
      null,
    image: typeof avatar === 'string' ? avatar : null,
  };
}

/**
 * Normalize a Sign in with Slack callback (OLO-9.17): prefer the id-token claims; fall back to
 * Slack's `openid.connect.userInfo` resource when the id token is absent. Slack answers that
 * resource with HTTP 200 and `ok: false` on a bad token, so such a body is discarded. The claims
 * pass through untouched, so `resolveOAuthEmailVerified` honors `email_verified` only when Slack
 * sends it as true; an absent or false claim fail-closes to link-first. The identity is keyed on
 * `sub` (the Slack user id), falling back to the namespaced `https://slack.com/user_id` claim.
 *
 * @param tokens The tokens from the code exchange (`idToken`, then `accessToken`, are read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine; empty (no account id, no email) when
 *   neither source yields claims, which the engine refuses.
 */
async function normalizeSlack(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  let claims = decodeJwtClaims(tokens.idToken);
  if (!claims && tokens.accessToken) {
    const body = await fetchJsonWithToken(SLACK_USERINFO_URL, tokens.accessToken, fetchImpl);
    if (body && typeof body === 'object' && (body as Record<string, unknown>).ok !== false) {
      claims = body as Record<string, unknown>;
    }
  }
  const profile = claims ?? {};
  const slackUserId = profile[SLACK_USER_ID_CLAIM];
  return {
    accountId:
      (typeof profile.sub === 'string' && profile.sub) ||
      (typeof slackUserId === 'string' && slackUserId) ||
      '',
    profile,
    email: typeof profile.email === 'string' ? profile.email : null,
    name: typeof profile.name === 'string' && profile.name ? profile.name : null,
    image: typeof profile.picture === 'string' ? profile.picture : null,
  };
}

/**
 * Normalize a Sign In with LinkedIn callback (OLO-9.18): prefer the id-token claims; fall back to
 * LinkedIn's OIDC userinfo resource when the id token is absent. The claims pass through
 * untouched, so `resolveOAuthEmailVerified` honors `email_verified` only when LinkedIn sends it as
 * true; an absent or false claim fail-closes to link-first. The identity is keyed on `sub`, the
 * member identifier LinkedIn issues to this application.
 *
 * @param tokens The tokens from the code exchange (`idToken`, then `accessToken`, are read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine; empty (no account id, no email) when
 *   neither source yields claims, which the engine refuses.
 */
async function normalizeLinkedin(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  let claims = decodeJwtClaims(tokens.idToken);
  if (!claims && tokens.accessToken) {
    const body = await fetchJsonWithToken(LINKEDIN_USERINFO_URL, tokens.accessToken, fetchImpl);
    if (body && typeof body === 'object') claims = body as Record<string, unknown>;
  }
  const profile = claims ?? {};
  return {
    accountId: typeof profile.sub === 'string' ? profile.sub : '',
    profile,
    email: typeof profile.email === 'string' ? profile.email : null,
    name: typeof profile.name === 'string' && profile.name ? profile.name : null,
    image: typeof profile.picture === 'string' ? profile.picture : null,
  };
}

/**
 * Build a Discord user's avatar URL the way Better Auth's `discord` provider does: the uploaded
 * avatar (`a_`-prefixed hashes are animated, so `.gif`) or, when none is set, one of Discord's
 * default avatars — indexed by the user id for the current username system (discriminator `0`)
 * and by the discriminator for legacy accounts.
 *
 * @param profile The `/users/@me` body.
 * @returns The avatar URL, or null when the profile has no usable id.
 */
function discordAvatarUrl(profile: Record<string, unknown>): string | null {
  const id = typeof profile.id === 'string' ? profile.id : '';
  if (!/^\d+$/.test(id)) return null;
  if (typeof profile.avatar === 'string' && profile.avatar) {
    const format = profile.avatar.startsWith('a_') ? 'gif' : 'png';
    return `${DISCORD_CDN_URL}/avatars/${id}/${profile.avatar}.${format}`;
  }
  const discriminator = typeof profile.discriminator === 'string' ? profile.discriminator : '0';
  const legacyIndex = Number.parseInt(discriminator, 10) % 5;
  const index =
    discriminator === '0' || Number.isNaN(legacyIndex)
      ? Number((BigInt(id) >> BigInt(22)) % BigInt(6))
      : legacyIndex;
  return `${DISCORD_CDN_URL}/embed/avatars/${index}.png`;
}

/**
 * Normalize a Discord sign-in (OLO-9.19): fetch `/users/@me` with the access token and map `id`
 * / `email` / `global_name` / avatar. Discord reports whether the account's email is verified as
 * the boolean `verified`; it is stamped onto the profile as `email_verified` — true only when
 * `verified` is exactly `true` — so `resolveOAuthEmailVerified` refuses an unverified address
 * (`unverified-email`). Any `email_verified` field in the body itself is overwritten, never
 * trusted. The identity is keyed on the user id (a snowflake); the mutable `username` is never
 * the key. A failed fetch yields an empty profile (no account id, no email), which the engine
 * refuses.
 *
 * @param tokens The tokens from the code exchange (only `accessToken` is read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizeDiscord(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const accessToken = tokens.accessToken ?? '';
  const body = accessToken
    ? await fetchJsonWithToken(DISCORD_USERINFO_URL, accessToken, fetchImpl)
    : null;
  const profile: Record<string, unknown> =
    body && typeof body === 'object' ? { ...(body as object) } : {};
  profile.email_verified = profile.verified === true;
  return {
    accountId: typeof profile.id === 'string' ? profile.id : '',
    profile,
    email: typeof profile.email === 'string' ? profile.email : null,
    name:
      (typeof profile.global_name === 'string' && profile.global_name) ||
      (typeof profile.username === 'string' && profile.username) ||
      null,
    image: discordAvatarUrl(profile),
  };
}

/**
 * Normalize a Salesforce sign-in (OLO-9.20): prefer the id-token claims; when they carry no
 * `email` (Salesforce puts the standard claims on the id token only when the app is configured
 * to), read the OIDC userinfo resource under the configured issuer instead. The claims pass
 * through untouched, so `resolveOAuthEmailVerified` honors `email_verified` only when Salesforce
 * sends it as true; an absent or false claim fail-closes to link-first.
 *
 * The identity is keyed on `sub` — the user's identity URL, which names the org and the user. A
 * userinfo body whose `sub` differs from the id token's is discarded (OIDC Core §5.3.2): it does
 * not describe the person who signed in.
 *
 * @param tokens The tokens from the code exchange (`idToken`, then `accessToken`, are read).
 * @param env Resolved environment (`SALESFORCE_ISSUER` selects the userinfo host).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine; empty (no account id, no email) when
 *   neither source yields claims, which the engine refuses.
 */
async function normalizeSalesforce(
  tokens: OAuth2Tokens,
  env: Record<string, string | undefined>,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  let profile: Record<string, unknown> = decodeJwtClaims(tokens.idToken) ?? {};
  if (typeof profile.email !== 'string' && tokens.accessToken) {
    const body = await fetchJsonWithToken(salesforceUserInfoUrl(env), tokens.accessToken, fetchImpl);
    if (body && typeof body === 'object') {
      const userInfo = body as Record<string, unknown>;
      const idTokenSub = typeof profile.sub === 'string' ? profile.sub : null;
      if (!idTokenSub || userInfo.sub === idTokenSub) profile = userInfo;
    }
  }
  return {
    accountId: typeof profile.sub === 'string' ? profile.sub : '',
    profile,
    email: typeof profile.email === 'string' ? profile.email : null,
    name: typeof profile.name === 'string' && profile.name ? profile.name : null,
    image: typeof profile.picture === 'string' ? profile.picture : null,
  };
}

/**
 * Read a Notion **person** user object, or null when the value is not one. A bot owner, a
 * workspace-level owner (`{ workspace: true }`) and a user object without an id are all refused:
 * only a person can sign in.
 *
 * @param value A candidate Notion user object (the token response's `owner.user`, or
 *   `bot.owner.user` from `/v1/users/me`).
 * @returns The user object, or null.
 */
function readNotionPerson(value: unknown): Record<string, unknown> | null {
  if (!value || typeof value !== 'object') return null;
  const user = value as Record<string, unknown>;
  if (typeof user.id !== 'string' || !user.id) return null;
  return user.type === 'person' ? user : null;
}

/**
 * The email address of a Notion person (`person.email`), or null when Notion shared none.
 *
 * @param user A Notion user object.
 * @returns The address, or null.
 */
function notionPersonEmail(user: Record<string, unknown>): string | null {
  const person = user.person;
  if (!person || typeof person !== 'object') return null;
  const email = (person as Record<string, unknown>).email;
  return typeof email === 'string' && email ? email : null;
}

/**
 * Normalize a Notion sign-in (OLO-9.21). The person who authorized the integration is its
 * **owner user**: Notion returns it with the code exchange (`owner.user` on the token response,
 * kept on `tokens.raw`), and again as `bot.owner.user` from `/v1/users/me` — the resource Better
 * Auth's `notion()` helper reads. The token response is used when it names a person and an email;
 * otherwise (a partial user object, or a custom exchange that kept no raw response) `/v1/users/me`
 * is fetched with the access token.
 *
 * Notion asserts **nothing** about whether that email is verified (Better Auth hard-codes
 * `emailVerified: false`), so the profile never carries `email_verified` — any such field in a
 * Notion body is dropped, not trusted — and `resolveOAuthEmailVerified` fail-closes to link-first:
 * the address can neither join nor create an account. The identity is keyed on the user id (a
 * UUID). A failed fetch, a bot owner or a workspace-level token yields an empty profile (no
 * account id, no email), which the engine refuses.
 *
 * @param tokens The tokens from the code exchange (`raw.owner` and `accessToken` are read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizeNotion(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const raw = tokens.raw && typeof tokens.raw === 'object' ? tokens.raw : {};
  const owner =
    raw.owner && typeof raw.owner === 'object' ? (raw.owner as Record<string, unknown>) : {};
  let user = readNotionPerson(owner.user);
  if ((!user || !notionPersonEmail(user)) && tokens.accessToken) {
    const body = await fetchJsonWithToken(NOTION_USERINFO_URL, tokens.accessToken, fetchImpl, {
      'Notion-Version': NOTION_API_VERSION,
    });
    const bot =
      body && typeof body === 'object' ? (body as Record<string, unknown>).bot : undefined;
    const botOwner =
      bot && typeof bot === 'object' ? (bot as Record<string, unknown>).owner : undefined;
    const fetched = readNotionPerson(
      botOwner && typeof botOwner === 'object'
        ? (botOwner as Record<string, unknown>).user
        : undefined
    );
    // Never swap in a different person than the one the code exchange named.
    if (fetched && (!user || fetched.id === user.id)) user = fetched;
  }
  const profile: Record<string, unknown> = user ? { ...user } : {};
  delete profile.email_verified;
  const email = user ? notionPersonEmail(user) : null;
  if (email) profile.email = email;
  return {
    accountId: typeof profile.id === 'string' ? profile.id : '',
    profile,
    email,
    name: typeof profile.name === 'string' && profile.name ? profile.name : null,
    image: typeof profile.avatar_url === 'string' && profile.avatar_url ? profile.avatar_url : null,
  };
}

/**
 * Normalize a Figma sign-in (OLO-9.22): fetch `/v1/me` with the access token and map `id` /
 * `email` / `handle` / `img_url` — the resource and mapping of Better Auth's `figma()` helper.
 *
 * Figma asserts **nothing** about whether that email is verified (Better Auth hard-codes
 * `emailVerified: false`), so the profile never carries `email_verified` — any such field in a
 * Figma body is dropped, not trusted — and `resolveOAuthEmailVerified` fail-closes to link-first:
 * the address can neither join nor create an account. The identity is keyed on the user id; the
 * mutable `handle` is never the key. A failed fetch yields an empty profile (no account id, no
 * email), which the engine refuses.
 *
 * @param tokens The tokens from the code exchange (only `accessToken` is read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizeFigma(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const accessToken = tokens.accessToken ?? '';
  const body = accessToken
    ? await fetchJsonWithToken(FIGMA_USERINFO_URL, accessToken, fetchImpl)
    : null;
  const profile: Record<string, unknown> =
    body && typeof body === 'object' ? { ...(body as object) } : {};
  delete profile.email_verified;
  return {
    accountId: typeof profile.id === 'string' ? profile.id : '',
    profile,
    email: typeof profile.email === 'string' && profile.email ? profile.email : null,
    name: typeof profile.handle === 'string' && profile.handle ? profile.handle : null,
    image: typeof profile.img_url === 'string' && profile.img_url ? profile.img_url : null,
  };
}

/**
 * Fetch the Linear `viewer` (OLO-9.23): POST the GraphQL query with the access token, matching
 * Better Auth's `linear()` helper. Fail-soft to null on a transport or parse error, a non-2xx
 * response, or a body without a `data.viewer` object (a GraphQL error answers 200 with `errors`).
 *
 * @param accessToken The Linear access token from the code exchange.
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The `viewer` object, or null when Linear returned none.
 */
async function fetchLinearViewer(
  accessToken: string,
  fetchImpl: FetchLike
): Promise<Record<string, unknown> | null> {
  try {
    const res = await fetchImpl(LINEAR_GRAPHQL_URL, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${accessToken}`,
        'Content-Type': 'application/json',
        Accept: 'application/json',
        'User-Agent': 'apiome',
      },
      body: JSON.stringify({ query: LINEAR_VIEWER_QUERY }),
    });
    if (!res.ok) return null;
    const body = (await res.json()) as { data?: { viewer?: unknown } } | null;
    const viewer = body && typeof body === 'object' ? body.data?.viewer : null;
    return viewer && typeof viewer === 'object' ? (viewer as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

/**
 * Normalize a Linear sign-in (OLO-9.23): fetch the GraphQL `viewer` with the access token and map
 * `id` / `email` / `name` / `avatarUrl` — the resource and mapping of Better Auth's `linear()`
 * helper.
 *
 * Linear asserts **nothing** about whether that email is verified (Better Auth hard-codes
 * `emailVerified: false`), so the profile never carries `email_verified` — any such field in a
 * Linear body is dropped, not trusted — and `resolveOAuthEmailVerified` fail-closes to
 * link-first: the address can neither join nor create an account. The identity is keyed on the
 * user id; the mutable name is never the key. A failed fetch yields an empty profile (no account
 * id, no email), which the engine refuses.
 *
 * @param tokens The tokens from the code exchange (only `accessToken` is read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizeLinear(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const accessToken = tokens.accessToken ?? '';
  const viewer = accessToken ? await fetchLinearViewer(accessToken, fetchImpl) : null;
  const profile: Record<string, unknown> = viewer ? { ...viewer } : {};
  delete profile.email_verified;
  return {
    accountId: typeof profile.id === 'string' ? profile.id : '',
    profile,
    email: typeof profile.email === 'string' && profile.email ? profile.email : null,
    name: typeof profile.name === 'string' && profile.name ? profile.name : null,
    image: typeof profile.avatarUrl === 'string' && profile.avatarUrl ? profile.avatarUrl : null,
  };
}

/**
 * Fetch the signed-in Dropbox account (OLO-9.24): POST `get_current_account` with the access
 * token and **no body**, matching Better Auth's `dropbox()` helper. No `Content-Type` is sent —
 * Dropbox rejects an empty body declared as JSON. Fail-soft to null on a transport or parse
 * error, a non-2xx response, or a body that is not an object.
 *
 * @param accessToken The Dropbox access token from the code exchange.
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The account object, or null when Dropbox returned none.
 */
async function fetchDropboxAccount(
  accessToken: string,
  fetchImpl: FetchLike
): Promise<Record<string, unknown> | null> {
  try {
    const res = await fetchImpl(DROPBOX_USERINFO_URL, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${accessToken}`,
        Accept: 'application/json',
        'User-Agent': 'apiome',
      },
    });
    if (!res.ok) return null;
    const body = await res.json();
    return body && typeof body === 'object' && !Array.isArray(body)
      ? (body as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

/**
 * Normalize a Dropbox sign-in (OLO-9.24): fetch `get_current_account` with the access token and
 * map `account_id` / `email` / `name.display_name` / `profile_photo_url` — the resource and
 * mapping of Better Auth's `dropbox()` helper.
 *
 * Dropbox reports whether the account's email is verified as the boolean `email_verified`. It is
 * re-stamped onto the profile fail-closed — true only when the field is exactly `true` — so a
 * missing, null or non-boolean value (the string `"true"`, the number `1`) is unverified and
 * `resolveOAuthEmailVerified` refuses the address (`unverified-email`). The identity is keyed on
 * the account id (`dbid:…`); the mutable display name is never the key. A failed fetch yields an
 * empty profile (no account id, no email), which the engine refuses.
 *
 * @param tokens The tokens from the code exchange (only `accessToken` is read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizeDropbox(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const accessToken = tokens.accessToken ?? '';
  const account = accessToken ? await fetchDropboxAccount(accessToken, fetchImpl) : null;
  const profile: Record<string, unknown> = account ? { ...account } : {};
  profile.email_verified = profile.email_verified === true;
  const names =
    profile.name && typeof profile.name === 'object'
      ? (profile.name as Record<string, unknown>)
      : {};
  return {
    accountId: typeof profile.account_id === 'string' ? profile.account_id : '',
    profile,
    email: typeof profile.email === 'string' && profile.email ? profile.email : null,
    name: typeof names.display_name === 'string' && names.display_name ? names.display_name : null,
    image:
      typeof profile.profile_photo_url === 'string' && profile.profile_photo_url
        ? profile.profile_photo_url
        : null,
  };
}

/**
 * Normalize a Zoom sign-in (OLO-9.25): fetch `/v2/users/me` with the access token and map `id` /
 * `email` / `display_name` / `pic_url` — the resource and mapping of Better Auth's `zoom()`
 * helper.
 *
 * Zoom reports whether the account's email is verified as the integer `verified` (`1` verified,
 * `0` not). It is normalized onto the profile as the boolean `email_verified`, fail-closed: true
 * only when `verified` is exactly the number `1` — Better Auth's `Boolean(verified)` would also
 * accept `2`, `"0"` or `"false"`. A missing, null, boolean or string value is unverified, any
 * `email_verified` field in the Zoom body is overwritten, never trusted, and
 * `resolveOAuthEmailVerified` then refuses the address (`unverified-email`). The identity is keyed
 * on the user id; the mutable display name is never the key. A failed fetch, or a body whose `id`
 * is not a non-empty string, yields an empty profile (no account id, no email), which the engine
 * refuses.
 *
 * @param tokens The tokens from the code exchange (only `accessToken` is read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizeZoom(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const accessToken = tokens.accessToken ?? '';
  const body = accessToken
    ? await fetchJsonWithToken(ZOOM_USERINFO_URL, accessToken, fetchImpl)
    : null;
  const user =
    body && typeof body === 'object' && !Array.isArray(body)
      ? (body as Record<string, unknown>)
      : {};
  // A body without a string user id is no identity at all: drop it whole, so the engine cannot
  // fall back to keying on a malformed `id` (or a stray `sub`) from the raw profile.
  const accountId = typeof user.id === 'string' ? user.id : '';
  const profile: Record<string, unknown> = accountId ? { ...user } : {};
  profile.email_verified = profile.verified === 1;
  return {
    accountId,
    profile,
    email: typeof profile.email === 'string' && profile.email ? profile.email : null,
    name:
      typeof profile.display_name === 'string' && profile.display_name
        ? profile.display_name
        : null,
    image: typeof profile.pic_url === 'string' && profile.pic_url ? profile.pic_url : null,
  };
}

/**
 * Normalize a Sign in with Hugging Face callback (OLO-9.26): fetch the OIDC userinfo resource
 * with the access token and map `sub` / `email` / `name` / `picture` — the resource and mapping
 * of Better Auth's `huggingface()` helper. The display name falls back to `preferred_username`
 * (the Hugging Face username) when the account has no full name.
 *
 * The claims pass through untouched, so `resolveOAuthEmailVerified` honors `email_verified` only
 * when Hugging Face sends it as true; an absent or false claim fail-closes to link-first
 * (`unverified-email`). The identity is keyed on `sub`, the Hugging Face user id; the mutable
 * username is never the key. A failed fetch, or a body whose `sub` is not a non-empty string,
 * yields an empty profile (no account id, no email), which the engine refuses.
 *
 * @param tokens The tokens from the code exchange (only `accessToken` is read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizeHuggingface(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const accessToken = tokens.accessToken ?? '';
  const body = accessToken
    ? await fetchJsonWithToken(HUGGINGFACE_USERINFO_URL, accessToken, fetchImpl)
    : null;
  const claims =
    body && typeof body === 'object' && !Array.isArray(body)
      ? (body as Record<string, unknown>)
      : {};
  // A body without a string `sub` is no identity at all: drop it whole, so the engine cannot
  // fall back to keying on a malformed `sub` (or a stray `id`) from the raw profile.
  const accountId = typeof claims.sub === 'string' ? claims.sub : '';
  const profile: Record<string, unknown> = accountId ? claims : {};
  const name =
    (typeof profile.name === 'string' && profile.name) ||
    (typeof profile.preferred_username === 'string' && profile.preferred_username) ||
    null;
  return {
    accountId,
    profile,
    email: typeof profile.email === 'string' && profile.email ? profile.email : null,
    name,
    image: typeof profile.picture === 'string' && profile.picture ? profile.picture : null,
  };
}

/**
 * Normalize a Sign in with Vercel callback (OLO-9.27): fetch the userinfo resource with the access
 * token and map `sub` / `email` / `name` / `picture` — the resource and mapping of Better Auth's
 * `vercel()` helper. The display name falls back to `preferred_username` (the Vercel username)
 * when the account has no full name.
 *
 * Vercel's userinfo resource reports whether the email is verified as the boolean
 * `email_verified`. It is re-stamped onto the profile fail-closed: true only when it is exactly
 * `true` — a missing, null, numeric or string value (even `"true"`, which
 * `resolveOAuthEmailVerified` would otherwise accept) is unverified, so the engine refuses the
 * address (`unverified-email`). The identity is keyed on `sub`, the Vercel user id; the mutable
 * username is never the key. A failed fetch, or a body whose `sub` is not a non-empty string,
 * yields an empty profile (no account id, no email), which the engine refuses.
 *
 * @param tokens The tokens from the code exchange (only `accessToken` is read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizeVercel(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const accessToken = tokens.accessToken ?? '';
  const body = accessToken
    ? await fetchJsonWithToken(VERCEL_USERINFO_URL, accessToken, fetchImpl)
    : null;
  const claims =
    body && typeof body === 'object' && !Array.isArray(body)
      ? (body as Record<string, unknown>)
      : {};
  // A body without a string `sub` is no identity at all: drop it whole, so the engine cannot
  // fall back to keying on a malformed `sub` (or a stray `id`) from the raw profile.
  const accountId = typeof claims.sub === 'string' ? claims.sub : '';
  const profile: Record<string, unknown> = accountId ? { ...claims } : {};
  profile.email_verified = profile.email_verified === true;
  const name =
    (typeof profile.name === 'string' && profile.name) ||
    (typeof profile.preferred_username === 'string' && profile.preferred_username) ||
    null;
  return {
    accountId,
    profile,
    email: typeof profile.email === 'string' && profile.email ? profile.email : null,
    name,
    image: typeof profile.picture === 'string' && profile.picture ? profile.picture : null,
  };
}

/**
 * Normalize a Login with Railway callback (OLO-9.28): fetch the `/oauth/me` resource with the
 * access token and map `sub` / `email` / `name` / `picture` — the resource and mapping of Better
 * Auth's `railway()` helper. Railway puts no claims in the id token, so `/oauth/me` is the only
 * source.
 *
 * Railway documents no verified flag for that email: its claims table lists only `sub`, `email`,
 * `name` and `picture`, and Better Auth hard-codes `emailVerified: false`. The discovery document
 * names `email_verified` among `claims_supported`, but Railway does not document it on `/oauth/me`,
 * so the profile never carries it — any such field in a Railway body is dropped, not trusted —
 * and `resolveOAuthEmailVerified` fail-closes to link-first: the address can neither join nor
 * create an account. The identity is keyed on `sub`, the Railway user id. A failed fetch, or a
 * body whose `sub` is not a non-empty string, yields an empty profile (no account id, no email),
 * which the engine refuses.
 *
 * @param tokens The tokens from the code exchange (only `accessToken` is read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizeRailway(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const accessToken = tokens.accessToken ?? '';
  const body = accessToken
    ? await fetchJsonWithToken(RAILWAY_USERINFO_URL, accessToken, fetchImpl)
    : null;
  const claims =
    body && typeof body === 'object' && !Array.isArray(body)
      ? (body as Record<string, unknown>)
      : {};
  // A body without a string `sub` is no identity at all: drop it whole, so the engine cannot
  // fall back to keying on a malformed `sub` (or a stray `id`) from the raw profile.
  const accountId = typeof claims.sub === 'string' ? claims.sub : '';
  const profile: Record<string, unknown> = accountId ? { ...claims } : {};
  delete profile.email_verified;
  return {
    accountId,
    profile,
    email: typeof profile.email === 'string' && profile.email ? profile.email : null,
    name: typeof profile.name === 'string' && profile.name ? profile.name : null,
    image: typeof profile.picture === 'string' && profile.picture ? profile.picture : null,
  };
}

/**
 * Read a HubSpot user id from a token-info field: a positive integer (what HubSpot returns) or a
 * non-empty string, rendered as a string. Anything else — a missing value, zero, a negative,
 * fractional or non-finite number, a boolean, an object — is no id.
 *
 * @param value The raw `user_id` (or `signed_access_token.userId`) value.
 * @returns The id as a string, or '' when the value is not a usable id.
 */
function hubspotUserId(value: unknown): string {
  if (typeof value === 'number') {
    return Number.isSafeInteger(value) && value > 0 ? String(value) : '';
  }
  return typeof value === 'string' ? value.trim() : '';
}

/**
 * Fetch HubSpot's token-info resource (OLO-9.29): GET `/oauth/v1/access-tokens/{token}`, matching
 * Better Auth's `hubspot()` helper. The access token is the path segment (URL-encoded) and no
 * `Authorization` header is sent. Fail-soft to null on a transport or parse error, a non-2xx
 * response, or a body that is not an object.
 *
 * @param accessToken The HubSpot access token from the code exchange.
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The token-info object, or null when HubSpot returned none.
 */
async function fetchHubspotTokenInfo(
  accessToken: string,
  fetchImpl: FetchLike
): Promise<Record<string, unknown> | null> {
  try {
    const res = await fetchImpl(`${HUBSPOT_TOKEN_INFO_URL}/${encodeURIComponent(accessToken)}`, {
      headers: { Accept: 'application/json', 'User-Agent': 'apiome' },
    });
    if (!res.ok) return null;
    const body = await res.json();
    return body && typeof body === 'object' && !Array.isArray(body)
      ? (body as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

/**
 * Normalize a HubSpot sign-in (OLO-9.29): fetch the token-info resource for the access token and
 * map `user_id` (falling back to `signed_access_token.userId`) / `user` — the resource and mapping
 * of Better Auth's `hubspot()` helper. `user` is the email address of the HubSpot user who
 * authorized the app; it is also the display name, as in the helper, because token info carries
 * no name and no picture.
 *
 * HubSpot asserts **nothing** about whether that email is verified (Better Auth hard-codes
 * `emailVerified: false`), so the profile never carries `email_verified` and
 * `resolveOAuthEmailVerified` fail-closes to link-first: the address can neither join nor create
 * an account. The profile is built from the identity fields only (`user_id`, `email`, `hub_id`,
 * `hub_domain`): the token-info body echoes the access token (`token`, `signed_access_token`), and
 * no part of it — nor any `email_verified` field — travels further. The identity is keyed on the
 * HubSpot user id, which is the same across the HubSpot accounts (hubs) a person belongs to. A
 * failed fetch, or a body without a usable user id, yields an empty profile (no account id, no
 * email), which the engine refuses.
 *
 * @param tokens The tokens from the code exchange (only `accessToken` is read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizeHubspot(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const accessToken = tokens.accessToken ?? '';
  const info = accessToken ? await fetchHubspotTokenInfo(accessToken, fetchImpl) : null;
  const signed =
    info && info.signed_access_token && typeof info.signed_access_token === 'object'
      ? (info.signed_access_token as Record<string, unknown>)
      : {};
  const accountId = info ? hubspotUserId(info.user_id) || hubspotUserId(signed.userId) : '';
  if (!info || !accountId) {
    return { accountId: '', profile: {}, email: null, name: null, image: null };
  }
  const email = typeof info.user === 'string' && info.user ? info.user : null;
  const profile: Record<string, unknown> = { user_id: accountId, email };
  if (info.hub_id !== undefined) profile.hub_id = info.hub_id;
  if (typeof info.hub_domain === 'string') profile.hub_domain = info.hub_domain;
  return { accountId, profile, email, name: email, image: null };
}

/**
 * Exchange an Apple authorization code for tokens (OLO-9.30): POST the code to Apple's token
 * endpoint with a client secret minted for this exchange (`createAppleClientSecret` — an ES256 JWT
 * signed with the `.p8` key), as a form body. A key that cannot be used is logged by its reason
 * (never its material) and rethrown, so Better Auth aborts the callback.
 *
 * @param data Code-exchange inputs from Better Auth's generic-OAuth callback.
 * @param env Environment carrying the four `APPLE_*` values.
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @param nowSeconds Issue time of the client secret, in epoch seconds (injectable for tests).
 * @returns The OAuth2 tokens, including Apple's `id_token`.
 * @throws Error when the client secret cannot be minted or Apple refuses the exchange.
 */
export async function exchangeAppleAuthorizationCode(
  data: { code: string; redirectURI: string; codeVerifier?: string; deviceId?: string },
  env: Record<string, string | undefined> = process.env,
  fetchImpl: FetchLike = fetch as unknown as FetchLike,
  nowSeconds?: number
): Promise<OAuth2Tokens> {
  const credentials = appleCredentials(env);
  let clientSecret: string;
  try {
    clientSecret = createAppleClientSecret(credentials, nowSeconds);
  } catch (error) {
    console.error(
      '[betterAuthOAuthProviders] apple client secret could not be minted:',
      error instanceof Error ? error.message : 'unknown error'
    );
    throw error;
  }
  const body = new URLSearchParams({
    client_id: credentials.clientId,
    client_secret: clientSecret,
    code: data.code,
    grant_type: 'authorization_code',
    redirect_uri: data.redirectURI,
  });
  if (data.codeVerifier) body.set('code_verifier', data.codeVerifier);
  const res = await fetchImpl(APPLE_TOKEN_URL, {
    method: 'POST',
    headers: {
      Accept: 'application/json',
      'Content-Type': 'application/x-www-form-urlencoded',
      'User-Agent': 'apiome',
    },
    body: body.toString(),
  });
  const json = (await res.json().catch(() => null)) as Record<string, unknown> | null;
  if (!res.ok || !json || typeof json !== 'object') {
    const reason = json && typeof json.error === 'string' ? json.error : 'non-2xx response';
    throw new Error(`Apple token exchange failed: ${reason}`);
  }
  const expiresIn = typeof json.expires_in === 'number' ? json.expires_in : undefined;
  return {
    tokenType: typeof json.token_type === 'string' ? json.token_type : 'Bearer',
    accessToken: typeof json.access_token === 'string' ? json.access_token : undefined,
    refreshToken: typeof json.refresh_token === 'string' ? json.refresh_token : undefined,
    idToken: typeof json.id_token === 'string' ? json.id_token : undefined,
    accessTokenExpiresAt:
      typeof expiresIn === 'number' ? new Date(Date.now() + expiresIn * 1000) : undefined,
  };
}

/**
 * Read one of Apple's boolean claims, which Apple sends as a boolean or as `"true"`/`"false"`.
 * Fail-closed: anything but `true` / `"true"` is false.
 *
 * @param value The raw claim.
 * @returns True only for an explicit true.
 */
function appleClaimFlag(value: unknown): boolean {
  return value === true || (typeof value === 'string' && value.trim().toLowerCase() === 'true');
}

/**
 * Normalize a Sign in with Apple sign-in (OLO-9.30): decode the id token from the code exchange
 * and key the identity on `sub`, Apple's stable per-team user id.
 *
 * The id token comes straight from Apple's token endpoint (TLS, authenticated by the client
 * secret); its `iss` must be Apple's issuer and its `aud` the configured Services ID, or there is
 * no identity. `email_verified` is re-stamped fail-closed (true only when Apple sends `true` /
 * `"true"`), so a verified Apple address is trusted and anything else is refused with
 * `unverified-email`. `is_private_email` marks a Hide My Email relay address
 * (`…@privaterelay.appleid.com`): it is kept on the profile so the linked identity records it, and
 * it is still a verified, deliverable address — but it never matches an existing account's real
 * address, so a person who already has an account links Apple from **Linked accounts** first.
 *
 * The name is never in the id token: Apple sends it once, on first consent, in the `form_post`
 * `user` field, which `apple-sign-in.ts` carries to this request; on a repeat sign-in it is absent
 * and the runner falls back to the bound account's name. The profile is built from these fields
 * only, so no other id-token claim (`nonce`, `at_hash`, …) travels further.
 *
 * @param tokens The tokens from the code exchange (only `idToken` is read).
 * @param env Environment carrying `APPLE_CLIENT_ID` (the expected audience).
 * @returns The normalized profile for the resolution engine.
 */
function normalizeApple(
  tokens: OAuth2Tokens,
  env: Record<string, string | undefined>
): NormalizedOAuthProfile {
  const claims = decodeJwtClaims(tokens.idToken) ?? {};
  const clientId = appleCredentials(env).clientId;
  const audience = Array.isArray(claims.aud) ? claims.aud : [claims.aud];
  const accountId = typeof claims.sub === 'string' ? claims.sub : '';
  if (claims.iss !== APPLE_ISSUER || !clientId || !audience.includes(clientId) || !accountId) {
    return { accountId: '', profile: {}, email: null, name: null, image: null };
  }
  const email = typeof claims.email === 'string' && claims.email ? claims.email : null;
  const name = currentAppleFirstConsentName();
  const profile: Record<string, unknown> = {
    sub: accountId,
    email_verified: appleClaimFlag(claims.email_verified),
    is_private_email: appleClaimFlag(claims.is_private_email),
  };
  if (email) profile.email = email;
  if (name) profile.name = name;
  return { accountId, profile, email, name, image: null };
}

/**
 * Read a non-empty string field from a Graph response, trimmed; anything else is ''.
 *
 * @param value The raw field value.
 * @returns The trimmed string, or '' when the value is not a non-empty string.
 */
function facebookString(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

/**
 * Check a Facebook access token with Graph's `debug_token` (OLO-9.31), as Better Auth's
 * `facebook()` helper does before it trusts `/me`: Graph `/me` answers for a token minted to *any*
 * Facebook app, so the token must be valid, issued to this app (`app_id` = the configured client
 * id) and tied to a user. The inspection is authenticated with the app access token
 * `<client id>|<client secret>`, which Graph takes as the `access_token` query parameter. Fail-soft
 * to '' on missing credentials, a transport or parse error, a non-2xx response, or any failed
 * check.
 *
 * @param accessToken The user access token from the code exchange.
 * @param env Environment carrying `FACEBOOK_CLIENT_ID` and `FACEBOOK_CLIENT_SECRET`.
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The Facebook user id the token belongs to, or '' when it is not proven.
 */
async function verifyFacebookAccessToken(
  accessToken: string,
  env: Record<string, string | undefined>,
  fetchImpl: FetchLike
): Promise<string> {
  const clientId = readEnvString(env, 'FACEBOOK_CLIENT_ID') ?? '';
  const clientSecret = readEnvString(env, 'FACEBOOK_CLIENT_SECRET') ?? '';
  if (!clientId || !clientSecret) return '';
  const query = new URLSearchParams({
    input_token: accessToken,
    access_token: `${clientId}|${clientSecret}`,
  });
  try {
    const res = await fetchImpl(`${FACEBOOK_DEBUG_TOKEN_URL}?${query.toString()}`, {
      headers: { Accept: 'application/json', 'User-Agent': 'apiome' },
    });
    if (!res.ok) return '';
    const body = (await res.json()) as { data?: Record<string, unknown> } | null;
    const data = body && typeof body === 'object' ? body.data : null;
    if (!data || typeof data !== 'object') return '';
    if (data.is_valid !== true || facebookString(data.app_id) !== clientId) return '';
    return facebookString(data.user_id);
  } catch {
    return '';
  }
}

/**
 * Normalize a Facebook Login sign-in (OLO-9.31): prove the access token belongs to this app with
 * {@link verifyFacebookAccessToken}, then fetch Graph `/me?fields=id,name,email,picture` with it and
 * map `id` / `name` / `email` / `picture.data.url` — the resources and mapping of Better Auth's
 * `facebook()` helper. The `/me` `id` must be the user the token was issued for, or there is no
 * identity. The identity is keyed on that id, the app-scoped Facebook user id.
 *
 * Graph asserts **nothing** about whether that email is verified — `email` arrives only when the
 * person granted the `email` permission and has an address on file, and no verified flag comes
 * with it — so the profile never carries `email_verified` (the helper would honor one; Apiome
 * drops it rather than trust it) and `resolveOAuthEmailVerified` fail-closes to link-first: the
 * address can neither join nor create an account. The profile is built from those fields only.
 * A failed or unproven token, a failed `/me` request, or a body whose `id` is not the token's user
 * yields an empty profile (no account id, no email), which the engine refuses.
 *
 * @param tokens The tokens from the code exchange (only `accessToken` is read).
 * @param env Environment carrying the Facebook app's client id and secret.
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizeFacebook(
  tokens: OAuth2Tokens,
  env: Record<string, string | undefined>,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const none: NormalizedOAuthProfile = { accountId: '', profile: {}, email: null, name: null, image: null };
  const accessToken = tokens.accessToken ?? '';
  if (!accessToken) return none;
  const tokenUserId = await verifyFacebookAccessToken(accessToken, env, fetchImpl);
  if (!tokenUserId) return none;
  const body = await fetchJsonWithToken(FACEBOOK_PROFILE_URL, accessToken, fetchImpl);
  const me =
    body && typeof body === 'object' && !Array.isArray(body)
      ? (body as Record<string, unknown>)
      : {};
  // Bind the inspected token to the profile it returned, exactly as the helper does.
  if (facebookString(me.id) !== tokenUserId) return none;
  const email = facebookString(me.email) || null;
  const name = facebookString(me.name) || null;
  const picture = me.picture as { data?: { url?: unknown } } | undefined;
  const image = facebookString(picture?.data?.url) || null;
  const profile: Record<string, unknown> = { id: tokenUserId };
  if (email) profile.email = email;
  if (name) profile.name = name;
  if (image) profile.picture = image;
  return { accountId: tokenUserId, profile, email, name, image };
}

/**
 * Read the `data` object of an X API v2 `/2/users/me` response.
 *
 * @param body The parsed JSON body, or null after a failed request.
 * @returns The `data` object, or null when the body has none.
 */
function twitterUserData(body: unknown): Record<string, unknown> | null {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return null;
  const data = (body as { data?: unknown }).data;
  return data && typeof data === 'object' && !Array.isArray(data)
    ? (data as Record<string, unknown>)
    : null;
}

/**
 * Read a non-empty string field from an X API response, trimmed; anything else is ''.
 *
 * @param value The raw field value.
 * @returns The trimmed string, or '' when the value is not a non-empty string.
 */
function twitterString(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

/**
 * Normalize an X / Twitter sign-in (OLO-9.32): fetch `/2/users/me?user.fields=profile_image_url`
 * with the access token and map `data.id` / `data.name` / `data.profile_image_url`, then fetch
 * `/2/users/me?user.fields=confirmed_email` for the email — the two resources of Better Auth's
 * `twitter()` helper. The identity is keyed on `data.id`, the numeric X user id rendered as a
 * string, which stays the same when the person changes their `@username`.
 *
 * X shares the email only when the app has **Request email from users** turned on and the
 * `users.email` scope was granted, so it is often missing; the second request failing, or
 * answering for a different user, leaves the email out rather than refusing the identity. Apiome
 * does **not** trust that email: the profile never carries `email_verified` (the helper marks a
 * `confirmed_email` as verified; Apiome does not), so `resolveOAuthEmailVerified` fail-closes to
 * link-first. Unlike the helper, the `@username` is never used in place of a missing email — with
 * no email, the engine signs in an already-linked identity, links on an explicit link, and refuses
 * anything else with `OAuthEmailRequired`. A failed profile request, or a body without a string
 * `data.id`, yields an empty profile (no account id, no email), which the engine refuses.
 *
 * @param tokens The tokens from the code exchange (only `accessToken` is read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizeTwitter(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const none: NormalizedOAuthProfile = { accountId: '', profile: {}, email: null, name: null, image: null };
  const accessToken = tokens.accessToken ?? '';
  if (!accessToken) return none;
  const user = twitterUserData(await fetchJsonWithToken(TWITTER_PROFILE_URL, accessToken, fetchImpl));
  const accountId = twitterString(user?.id);
  if (!user || !accountId) return none;
  const emailData = twitterUserData(
    await fetchJsonWithToken(TWITTER_EMAIL_URL, accessToken, fetchImpl)
  );
  // Take the email only from a response about the same user the profile named.
  const email =
    emailData && twitterString(emailData.id) === accountId
      ? twitterString(emailData.confirmed_email) || null
      : null;
  const username = twitterString(user.username) || null;
  const name = twitterString(user.name) || username;
  const image = twitterString(user.profile_image_url) || null;
  const profile: Record<string, unknown> = { id: accountId };
  if (username) profile.username = username;
  if (email) profile.email = email;
  if (name) profile.name = name;
  if (image) profile.picture = image;
  return { accountId, profile, email, name, image };
}

/**
 * Read a non-empty string field from a Reddit API response, trimmed; anything else is ''.
 *
 * @param value The raw field value.
 * @returns The trimmed string, or '' when the value is not a non-empty string.
 */
function redditString(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

/**
 * Normalize a Reddit sign-in (OLO-9.33): fetch `oauth.reddit.com/api/v1/me` with the access token
 * and map `id` / `name` / `icon_img` — the resource Better Auth's `reddit()` helper reads. The
 * identity is keyed on `id`, Reddit's base-36 account id, which never changes; `name` is the
 * username. The avatar's query string is dropped, as the helper does (Reddit HTML-escapes it).
 *
 * Reddit exposes **no email address** — `has_verified_email` only says whether the account has
 * one — so the email is always null and the engine fail-closes to **link-only**: an already-linked
 * identity signs in, an explicit link binds it, and anything else is refused with
 * `OAuthEmailRequired`. Unlike the helper, which puts `oauth_client_id` in the email slot and
 * `has_verified_email` in `emailVerified`, neither is ever used: the profile carries no `email`
 * and no `email_verified`. A failed request, or a body without a string `id`, yields an empty
 * profile (no account id), which the engine refuses.
 *
 * @param tokens The tokens from the code exchange (only `accessToken` is read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizeReddit(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const none: NormalizedOAuthProfile = { accountId: '', profile: {}, email: null, name: null, image: null };
  const accessToken = tokens.accessToken ?? '';
  if (!accessToken) return none;
  const body = await fetchJsonWithToken(REDDIT_ME_URL, accessToken, fetchImpl);
  if (!body || typeof body !== 'object' || Array.isArray(body)) return none;
  const me = body as Record<string, unknown>;
  const accountId = redditString(me.id);
  if (!accountId) return none;
  const name = redditString(me.name) || null;
  const image = redditString(me.icon_img).split('?')[0] || null;
  const profile: Record<string, unknown> = { id: accountId };
  if (name) profile.name = name;
  if (image) profile.picture = image;
  return { accountId, profile, email: null, name, image };
}

/**
 * Read a non-empty string field from a Spotify Web API response, trimmed; anything else is ''.
 *
 * @param value The raw field value.
 * @returns The trimmed string, or '' when the value is not a non-empty string.
 */
function spotifyString(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

/**
 * Read the first image URL of a Spotify profile's `images` array, as Better Auth's helper does.
 *
 * @param images The raw `images` field (an array of `{ url, height, width }` objects).
 * @returns The first image's URL, or null when there is none.
 */
function spotifyImage(images: unknown): string | null {
  if (!Array.isArray(images) || images.length === 0) return null;
  const first = images[0] as { url?: unknown } | null;
  return spotifyString(first?.url) || null;
}

/**
 * Normalize a Spotify sign-in (OLO-9.34): fetch `api.spotify.com/v1/me` with the access token and
 * map `id` / `display_name` / `email` / `images[0].url` — the resource and fields Better Auth's
 * `spotify()` helper reads. The identity is keyed on `id`, the Spotify user ID, which never
 * changes; `display_name` may be missing.
 *
 * Spotify documents the `/v1/me` email as **unverified** (the helper hard-codes
 * `emailVerified: false`), so the profile never carries `email_verified` — any such field in the
 * body is dropped rather than trusted — and `resolveOAuthEmailVerified` fail-closes to
 * **link-first**: the address can neither join nor create an account, an already-linked identity
 * signs in, and an explicit link binds it. A failed request, or a body without a string `id`,
 * yields an empty profile (no account id, no email), which the engine refuses.
 *
 * @param tokens The tokens from the code exchange (only `accessToken` is read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizeSpotify(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const none: NormalizedOAuthProfile = { accountId: '', profile: {}, email: null, name: null, image: null };
  const accessToken = tokens.accessToken ?? '';
  if (!accessToken) return none;
  const body = await fetchJsonWithToken(SPOTIFY_ME_URL, accessToken, fetchImpl);
  if (!body || typeof body !== 'object' || Array.isArray(body)) return none;
  const me = body as Record<string, unknown>;
  const accountId = spotifyString(me.id);
  if (!accountId) return none;
  const email = spotifyString(me.email) || null;
  const name = spotifyString(me.display_name) || null;
  const image = spotifyImage(me.images);
  const profile: Record<string, unknown> = { id: accountId };
  if (email) profile.email = email;
  if (name) profile.name = name;
  if (image) profile.picture = image;
  return { accountId, profile, email, name, image };
}

/**
 * Read a non-empty string claim from a Twitch id token, trimmed; anything else is ''.
 *
 * @param value The raw claim value.
 * @returns The trimmed string, or '' when the value is not a non-empty string.
 */
function twitchString(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

/**
 * Normalize a Twitch sign-in (OLO-9.35): decode the id token from the code exchange and map
 * `sub` / `email` / `preferred_username` / `picture` — the claims Better Auth's `twitch()` helper
 * reads. The identity is keyed on `sub`, the Twitch user id; the login name can change and is
 * never the key.
 *
 * The token must be issued by Twitch (`iss` = `https://id.twitch.tv/oauth2`) to this app (`aud`
 * includes `TWITCH_CLIENT_ID`); a token that fails either check, an absent or unparseable token,
 * or one without a string `sub` yields an empty profile (no account id, no email), which the
 * engine refuses. `email_verified` passes through untouched, so `resolveOAuthEmailVerified`
 * honors it only when Twitch sends it as true — Twitch is **trusted** on that claim; an absent or
 * false claim fail-closes to link-first (`unverified-email`).
 *
 * @param tokens The tokens from the code exchange (only `idToken` is read).
 * @param env Environment carrying `TWITCH_CLIENT_ID` (the expected audience).
 * @returns The normalized profile for the resolution engine.
 */
function normalizeTwitch(
  tokens: OAuth2Tokens,
  env: Record<string, string | undefined>
): NormalizedOAuthProfile {
  const none: NormalizedOAuthProfile = { accountId: '', profile: {}, email: null, name: null, image: null };
  const claims = decodeJwtClaims(tokens.idToken);
  if (!claims) return none;
  const clientId = readEnvString(env, 'TWITCH_CLIENT_ID') ?? '';
  const audience = Array.isArray(claims.aud) ? claims.aud : [claims.aud];
  const accountId = twitchString(claims.sub);
  if (claims.iss !== TWITCH_ISSUER || !clientId || !audience.includes(clientId) || !accountId) {
    return none;
  }
  const email = twitchString(claims.email) || null;
  const name = twitchString(claims.preferred_username) || null;
  const image = twitchString(claims.picture) || null;
  const profile: Record<string, unknown> = { sub: accountId };
  if ('email_verified' in claims) profile.email_verified = claims.email_verified;
  if (email) profile.email = email;
  if (name) profile.name = name;
  if (image) profile.picture = image;
  return { accountId, profile, email, name, image };
}

/**
 * Read a non-empty string field from a TikTok API response, trimmed; anything else is ''.
 *
 * @param value The raw field value.
 * @returns The trimmed string, or '' when the value is not a non-empty string.
 */
function tiktokString(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

/**
 * Normalize a TikTok sign-in (OLO-9.36): fetch `open.tiktokapis.com/v2/user/info/` with the access
 * token and map `open_id` / `display_name` / `username` / `avatar_large_url` from `data.user` — the
 * fields Better Auth's `tiktok()` helper requests. The identity is keyed on `open_id`, the user's
 * stable id within this TikTok app; the name is the display name, else the username.
 *
 * TikTok exposes **no email address**, so the email is always null and the engine fail-closes to
 * **link-only**: an already-linked identity signs in, an explicit link binds it, and anything else
 * is refused with `OAuthEmailRequired`. Unlike the helper, which puts the `username` in the email
 * slot when there is no email, the username is never used as an address, and an `email` field in
 * the body is ignored. A failed request, a body whose `error.code` is not `ok`, or a user without a
 * string `open_id` yields an empty profile (no account id), which the engine refuses.
 *
 * @param tokens The tokens from the code exchange (only `accessToken` is read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizeTiktok(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const none: NormalizedOAuthProfile = { accountId: '', profile: {}, email: null, name: null, image: null };
  const accessToken = tokens.accessToken ?? '';
  if (!accessToken) return none;
  const body = await fetchJsonWithToken(TIKTOK_USER_INFO_URL, accessToken, fetchImpl);
  if (!body || typeof body !== 'object' || Array.isArray(body)) return none;
  const { data, error } = body as { data?: unknown; error?: unknown };
  if (error && typeof error === 'object' && (error as Record<string, unknown>).code !== 'ok') {
    return none;
  }
  const user =
    data && typeof data === 'object' ? (data as Record<string, unknown>).user : undefined;
  if (!user || typeof user !== 'object' || Array.isArray(user)) return none;
  const fields = user as Record<string, unknown>;
  const accountId = tiktokString(fields.open_id);
  if (!accountId) return none;
  const name = tiktokString(fields.display_name) || tiktokString(fields.username) || null;
  const image = tiktokString(fields.avatar_large_url) || null;
  const profile: Record<string, unknown> = { open_id: accountId };
  if (name) profile.name = name;
  if (image) profile.picture = image;
  return { accountId, profile, email: null, name, image };
}

/**
 * Read a non-empty string claim from a Roblox userinfo response, trimmed; anything else is ''.
 *
 * @param value The raw claim value.
 * @returns The trimmed string, or '' when the value is not a non-empty string.
 */
function robloxString(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

/**
 * Normalize a Roblox sign-in (OLO-9.37): fetch `apis.roblox.com/oauth/v1/userinfo` with the access
 * token and map `sub` / `nickname` / `preferred_username` / `picture` — the claims Better Auth's
 * `roblox()` helper reads. The identity is keyed on `sub`, the Roblox user id; the username can
 * change and is never the key. The name is the display name (`nickname`), else the username
 * (`preferred_username`), else `name`.
 *
 * Apiome asks for profile claims only, so there is **no email claim**: the email is always null
 * and the engine fail-closes to **link-only** — an already-linked identity signs in, an explicit
 * link binds it, and anything else is refused with `OAuthEmailRequired`. Unlike the helper, which
 * puts the `preferred_username` in the email slot, the username is never used as an address, and
 * an `email` claim in the body is ignored. A failed request or a body without a string `sub`
 * yields an empty profile (no account id), which the engine refuses.
 *
 * @param tokens The tokens from the code exchange (only `accessToken` is read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizeRoblox(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const none: NormalizedOAuthProfile = { accountId: '', profile: {}, email: null, name: null, image: null };
  const accessToken = tokens.accessToken ?? '';
  if (!accessToken) return none;
  const body = await fetchJsonWithToken(ROBLOX_USER_INFO_URL, accessToken, fetchImpl);
  if (!body || typeof body !== 'object' || Array.isArray(body)) return none;
  const claims = body as Record<string, unknown>;
  const accountId = robloxString(claims.sub);
  if (!accountId) return none;
  const name =
    robloxString(claims.nickname) ||
    robloxString(claims.preferred_username) ||
    robloxString(claims.name) ||
    null;
  const image = robloxString(claims.picture) || null;
  const profile: Record<string, unknown> = { sub: accountId };
  if (name) profile.name = name;
  if (image) profile.picture = image;
  return { accountId, profile, email: null, name, image };
}

/**
 * Read a non-empty string field from a Kick public API response, trimmed; anything else is ''.
 *
 * @param value The raw field value.
 * @returns The trimmed string, or '' when the value is not a non-empty string.
 */
function kickString(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

/**
 * Read a Kick `user_id` as the stable account id. Kick's public API returns it as an integer;
 * a non-empty string is accepted too. Anything else — a fraction, a negative or unsafe number,
 * a boolean, an object — is no id.
 *
 * @param value The raw `user_id` field.
 * @returns The user id as a decimal string, or '' when it is not a usable id.
 */
function kickUserId(value: unknown): string {
  if (typeof value === 'number') {
    return Number.isSafeInteger(value) && value >= 0 ? String(value) : '';
  }
  return kickString(value);
}

/**
 * Normalize a Kick sign-in (OLO-9.38): fetch `api.kick.com/public/v1/users` with the access token
 * (no `id` query, so Kick returns the authorizing user alone) and map the first `data` entry's
 * `user_id` / `name` / `email` / `profile_picture` — the resource and fields Better Auth's
 * `kick()` helper reads. The identity is keyed on `user_id`, the Kick user id; the username
 * (`name`) can change and is never the key.
 *
 * Kick returns the email with **no verified claim** (the helper hard-codes
 * `emailVerified: false`), so the profile never carries `email_verified` — any such field in the
 * body is dropped rather than trusted — and `resolveOAuthEmailVerified` fail-closes to
 * **link-first**: the address can neither join nor create an account, an already-linked identity
 * signs in, and an explicit link binds it. A failed request, a body without a `data` array, or a
 * first entry without a usable `user_id` yields an empty profile (no account id, no email), which
 * the engine refuses.
 *
 * @param tokens The tokens from the code exchange (only `accessToken` is read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizeKick(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const none: NormalizedOAuthProfile = { accountId: '', profile: {}, email: null, name: null, image: null };
  const accessToken = tokens.accessToken ?? '';
  if (!accessToken) return none;
  const body = await fetchJsonWithToken(KICK_USERS_URL, accessToken, fetchImpl);
  if (!body || typeof body !== 'object' || Array.isArray(body)) return none;
  const data = (body as { data?: unknown }).data;
  if (!Array.isArray(data) || data.length === 0) return none;
  const first = data[0];
  if (!first || typeof first !== 'object' || Array.isArray(first)) return none;
  const user = first as Record<string, unknown>;
  const accountId = kickUserId(user.user_id);
  if (!accountId) return none;
  const email = kickString(user.email) || null;
  const name = kickString(user.name) || null;
  const image = kickString(user.profile_picture) || null;
  const profile: Record<string, unknown> = { user_id: accountId };
  if (email) profile.email = email;
  if (name) profile.name = name;
  if (image) profile.picture = image;
  return { accountId, profile, email, name, image };
}

/**
 * Read a non-empty string field from a PayPal userinfo body, trimmed; anything else is ''.
 *
 * @param value The raw field value.
 * @returns The trimmed string, or '' when the value is not a non-empty string.
 */
function paypalString(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

/**
 * Normalize a Log in with PayPal sign-in (OLO-9.45): fetch the Identity API userinfo for the
 * configured environment (`paypalv1.1` schema) with the access token and map `user_id` / `email` /
 * `email_verified` / `name` / `picture` — the resource and fields Better Auth's `paypal()` helper
 * reads. The identity is keyed on `user_id` (PayPal's stable identity URL), as the helper keys it.
 *
 * When the code exchange returned an id token, the userinfo body must describe the same person:
 * its `sub` (or, absent that, `user_id`) has to equal the id token's `sub` (OIDC Core §5.3.2). A
 * mismatched body, an id token without a readable `sub`, a failed request or a body without a
 * `user_id` yields an empty profile (no account id, no email), which the engine refuses.
 *
 * `email_verified` passes through untouched, so `resolveOAuthEmailVerified` treats the address as
 * verified only when PayPal sends the claim as true; absent or false fail-closes to link-first.
 *
 * @param tokens The tokens from the code exchange (`accessToken` and `idToken` are read).
 * @param env Resolved environment (`PAYPAL_ENVIRONMENT` selects the live or sandbox host).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizePaypal(
  tokens: OAuth2Tokens,
  env: Record<string, string | undefined>,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const none: NormalizedOAuthProfile = { accountId: '', profile: {}, email: null, name: null, image: null };
  const accessToken = tokens.accessToken ?? '';
  if (!accessToken) return none;
  const body = await fetchJsonWithToken(paypalUserInfoUrl(env), accessToken, fetchImpl);
  if (!body || typeof body !== 'object' || Array.isArray(body)) return none;
  const info = body as Record<string, unknown>;
  const accountId = paypalString(info.user_id);
  if (!accountId) return none;
  if (tokens.idToken) {
    const idTokenSub = paypalString(decodeJwtClaims(tokens.idToken)?.sub);
    const userInfoSub = paypalString(info.sub) || accountId;
    if (!idTokenSub || userInfoSub !== idTokenSub) return none;
  }
  const email = paypalString(info.email) || null;
  const name = paypalString(info.name) || null;
  const image = paypalString(info.picture) || null;
  const profile: Record<string, unknown> = { user_id: accountId };
  if (email) {
    profile.email = email;
    if (info.email_verified !== undefined) profile.email_verified = info.email_verified;
  }
  if (name) profile.name = name;
  if (image) profile.picture = image;
  return { accountId, profile, email, name, image };
}

/**
 * Read a non-empty string field from a Polar userinfo body, trimmed; anything else is ''.
 *
 * @param value The raw field value.
 * @returns The trimmed string, or '' when the value is not a non-empty string.
 */
function polarString(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

/**
 * Normalize a Polar sign-in (OLO-9.46): fetch `api.polar.sh/v1/oauth2/userinfo` with the access
 * token — the resource Better Auth's `polar()` helper reads — and map its claims. The identity is
 * keyed on `sub`, the Polar user id the OIDC userinfo returns; Better Auth's `PolarProfile` names
 * the same id `id`, so `id` is read when `sub` is absent. The name is `name`, else the helper's
 * `public_name` / `username`; the image is `picture`, else the helper's `avatar_url`.
 *
 * When the code exchange returned an id token, the userinfo body must describe the same person:
 * its account id has to equal the id token's `sub` (OIDC Core §5.3.2). A mismatched body, an id
 * token without a readable `sub`, a failed request or a body without a usable id yields an empty
 * profile (no account id, no email), which the engine refuses.
 *
 * `email_verified` passes through untouched, so `resolveOAuthEmailVerified` treats the address as
 * verified only when Polar sends the claim as true (the helper's `email_verified ?? false`); absent
 * or false fail-closes to link-first.
 *
 * @param tokens The tokens from the code exchange (`accessToken` and `idToken` are read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizePolar(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const none: NormalizedOAuthProfile = { accountId: '', profile: {}, email: null, name: null, image: null };
  const accessToken = tokens.accessToken ?? '';
  if (!accessToken) return none;
  const body = await fetchJsonWithToken(POLAR_USER_INFO_URL, accessToken, fetchImpl);
  if (!body || typeof body !== 'object' || Array.isArray(body)) return none;
  const info = body as Record<string, unknown>;
  const accountId = polarString(info.sub) || polarString(info.id);
  if (!accountId) return none;
  if (tokens.idToken) {
    const idTokenSub = polarString(decodeJwtClaims(tokens.idToken)?.sub);
    if (!idTokenSub || accountId !== idTokenSub) return none;
  }
  const email = polarString(info.email) || null;
  const name =
    polarString(info.name) || polarString(info.public_name) || polarString(info.username) || null;
  const image = polarString(info.picture) || polarString(info.avatar_url) || null;
  const profile: Record<string, unknown> = { sub: accountId };
  if (email) {
    profile.email = email;
    if (info.email_verified !== undefined) profile.email_verified = info.email_verified;
  }
  if (name) profile.name = name;
  if (image) profile.picture = image;
  return { accountId, profile, email, name, image };
}

/**
 * Read a non-empty string field from a Patreon identity body, trimmed; anything else is ''.
 *
 * @param value The raw field value.
 * @returns The trimmed string, or '' when the value is not a non-empty string.
 */
function patreonString(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

/**
 * Normalize a Patreon sign-in (OLO-9.47): fetch the API v2 identity resource with the access token
 * — the resource and fields Better Auth's `patreon()` helper reads — and map its JSON:API body.
 * The identity is keyed on `data.id`, the Patreon user id; `data.attributes.full_name` is the
 * display name and `image_url` the avatar.
 *
 * Patreon reports whether the email address is verified as the boolean attribute
 * `is_email_verified`. It is normalized onto the profile as `email_verified`, fail-closed — true
 * only when the attribute is exactly `true` — so a missing, null or non-boolean value (the string
 * `"true"`, the number `1`) is unverified and `resolveOAuthEmailVerified` refuses the address
 * (`unverified-email`). Patreon issues no id token. A failed request, a body that is not a JSON:API
 * user document or a user without a usable id yields an empty profile (no account id, no email),
 * which the engine refuses.
 *
 * @param tokens The tokens from the code exchange (only `accessToken` is read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizePatreon(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const none: NormalizedOAuthProfile = { accountId: '', profile: {}, email: null, name: null, image: null };
  const accessToken = tokens.accessToken ?? '';
  if (!accessToken) return none;
  const body = await fetchJsonWithToken(PATREON_IDENTITY_URL, accessToken, fetchImpl);
  if (!body || typeof body !== 'object' || Array.isArray(body)) return none;
  const data = (body as Record<string, unknown>).data;
  if (!data || typeof data !== 'object' || Array.isArray(data)) return none;
  const user = data as Record<string, unknown>;
  const accountId = patreonString(user.id);
  if (!accountId) return none;
  const attributes =
    user.attributes && typeof user.attributes === 'object' && !Array.isArray(user.attributes)
      ? (user.attributes as Record<string, unknown>)
      : {};
  const email = patreonString(attributes.email) || null;
  const name = patreonString(attributes.full_name) || null;
  const image = patreonString(attributes.image_url) || null;
  const profile: Record<string, unknown> = { id: accountId };
  if (email) profile.email = email;
  profile.email_verified = attributes.is_email_verified === true;
  if (name) profile.name = name;
  if (image) profile.picture = image;
  return { accountId, profile, email, name, image };
}

/**
 * Read a non-empty string field from a Gumroad user body, trimmed; anything else is ''.
 *
 * @param value The raw field value.
 * @returns The trimmed string, or '' when the value is not a non-empty string.
 */
function gumroadString(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

/**
 * Normalize a Gumroad sign-in (OLO-9.48): fetch `api.gumroad.com/v2/user` with the access token —
 * the resource Better Auth's `gumroad()` helper reads — and map its `user` object. The identity is
 * keyed on `user.user_id`, the Gumroad user id; `name` is the display name and `profile_url` the
 * avatar, as the helper maps them.
 *
 * Gumroad returns the user's email with **no verified claim** (the helper hard-codes
 * `emailVerified: false`), so the profile never carries `email_verified` — any such field in the
 * body is dropped rather than trusted — and `resolveOAuthEmailVerified` fail-closes to
 * **link-first**: the address can neither join nor create an account, an already-linked identity
 * signs in, and an explicit link binds it. A failed request, a body whose `success` is not exactly
 * `true`, a body without a `user` object, or a user without a usable `user_id` yields an empty
 * profile (no account id, no email), which the engine refuses.
 *
 * @param tokens The tokens from the code exchange (only `accessToken` is read).
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns The normalized profile for the resolution engine.
 */
async function normalizeGumroad(
  tokens: OAuth2Tokens,
  fetchImpl: FetchLike
): Promise<NormalizedOAuthProfile> {
  const none: NormalizedOAuthProfile = { accountId: '', profile: {}, email: null, name: null, image: null };
  const accessToken = tokens.accessToken ?? '';
  if (!accessToken) return none;
  const body = await fetchJsonWithToken(GUMROAD_USER_URL, accessToken, fetchImpl);
  if (!body || typeof body !== 'object' || Array.isArray(body)) return none;
  const { success, user: rawUser } = body as { success?: unknown; user?: unknown };
  if (success !== true) return none;
  if (!rawUser || typeof rawUser !== 'object' || Array.isArray(rawUser)) return none;
  const user = rawUser as Record<string, unknown>;
  const accountId = gumroadString(user.user_id);
  if (!accountId) return none;
  const email = gumroadString(user.email) || null;
  const name = gumroadString(user.name) || null;
  const image = gumroadString(user.profile_url) || null;
  const profile: Record<string, unknown> = { user_id: accountId };
  if (email) profile.email = email;
  if (name) profile.name = name;
  if (image) profile.picture = image;
  return { accountId, profile, email, name, image };
}

/**
 * Read a non-empty string claim from a Paybin id token, trimmed; anything else is ''.
 *
 * @param value The raw claim value.
 * @returns The trimmed string, or '' when the value is not a non-empty string.
 */
function paybinString(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

/**
 * Normalize a Paybin sign-in (OLO-9.49): decode the id token from the code exchange — the claims
 * Better Auth's `paybin()` helper reads (Paybin has no userinfo call in the helper). The token must
 * name the Paybin issuer (`https://idp.paybin.io`, a trailing slash tolerated) and this client as
 * an audience, and carry a usable `sub`, which keys the identity. The name is `name`, else
 * `preferred_username`, else `given_name` + `family_name`; `picture` is the avatar.
 *
 * `email_verified` passes through untouched, so `resolveOAuthEmailVerified` treats the address as
 * verified only when Paybin sends the claim as true (the helper's `email_verified || false`);
 * absent or false fail-closes to link-first. A missing or unreadable id token, a foreign issuer or
 * audience, or a token without a `sub` yields an empty profile (no account id, no email), which the
 * engine refuses.
 *
 * @param tokens The tokens from the code exchange (only `idToken` is read).
 * @param env Environment to read `PAYBIN_CLIENT_ID` from (the expected audience).
 * @returns The normalized profile for the resolution engine.
 */
function normalizePaybin(
  tokens: OAuth2Tokens,
  env: Record<string, string | undefined>
): NormalizedOAuthProfile {
  const none: NormalizedOAuthProfile = { accountId: '', profile: {}, email: null, name: null, image: null };
  const claims = decodeJwtClaims(tokens.idToken);
  if (!claims) return none;
  const clientId = readEnvString(env, 'PAYBIN_CLIENT_ID') ?? '';
  const audience = Array.isArray(claims.aud) ? claims.aud : [claims.aud];
  const issuer = paybinString(claims.iss).replace(/\/$/, '');
  const accountId = paybinString(claims.sub);
  if (issuer !== PAYBIN_ISSUER || !clientId || !audience.includes(clientId) || !accountId) {
    return none;
  }
  const email = paybinString(claims.email) || null;
  const fullName = [paybinString(claims.given_name), paybinString(claims.family_name)]
    .filter(Boolean)
    .join(' ');
  const name =
    paybinString(claims.name) || paybinString(claims.preferred_username) || fullName || null;
  const image = paybinString(claims.picture) || null;
  const profile: Record<string, unknown> = { sub: accountId };
  if (email) {
    profile.email = email;
    if ('email_verified' in claims) profile.email_verified = claims.email_verified;
  }
  if (name) profile.name = name;
  if (image) profile.picture = image;
  return { accountId, profile, email, name, image };
}

/* ── getUserInfo runner: normalize → resolve → admit or override ────────────────────────────── */

/**
 * Dependencies a provider's `getUserInfo` runner needs, all injectable so the whole flow is testable
 * without a database, network, or request context.
 */
export interface OAuthRunnerDeps {
  /** Persistence for the resolution engine; defaults to the shared production store. */
  store?: ResolutionStore;
  /** Fetch implementation for the GitHub/GitLab userinfo calls; defaults to global fetch. */
  fetchImpl?: FetchLike;
  /**
   * Resolve the "link another provider" session user id from apiome's one-shot link-intent cookie,
   * or null for a normal sign-in. Defaults to {@link resolveLinkIntentUserId}.
   */
  resolveLinkToUserId?: (provider: string) => Promise<string | null>;
  /** Environment to read (injectable for tests; defaults to `process.env`). */
  env?: Record<string, string | undefined>;
}

/** The providers this module builds, mapped to their normalizer. */
const NORMALIZERS: Record<
  string,
  (tokens: OAuth2Tokens, env: Record<string, string | undefined>, fetchImpl: FetchLike) => Promise<NormalizedOAuthProfile> | NormalizedOAuthProfile
> = {
  github: normalizeGithub,
  gitlab: normalizeGitlab,
  google: (tokens, env) => normalizeGoogle(tokens, env),
  azure: (tokens) => normalizeAzure(tokens),
  okta: (tokens) => normalizeOkta(tokens),
  aws: (tokens) => normalizeAws(tokens),
  keycloak: (tokens) => normalizeKeycloak(tokens),
  oidc: (tokens) => normalizeOidc(tokens),
  auth0: (tokens) => normalizeAuth0(tokens),
  line: (tokens, env, fetchImpl) => normalizeLine(tokens, env, fetchImpl),
  vk: (tokens, env, fetchImpl) => normalizeVk(tokens, env, fetchImpl),
  wechat: (tokens, env, fetchImpl) => normalizeWechat(tokens, env, fetchImpl),
  atlassian: (tokens, _env, fetchImpl) => normalizeAtlassian(tokens, fetchImpl),
  bitbucket: (tokens, _env, fetchImpl) => normalizeBitbucket(tokens, fetchImpl),
  slack: (tokens, _env, fetchImpl) => normalizeSlack(tokens, fetchImpl),
  linkedin: (tokens, _env, fetchImpl) => normalizeLinkedin(tokens, fetchImpl),
  discord: (tokens, _env, fetchImpl) => normalizeDiscord(tokens, fetchImpl),
  salesforce: (tokens, env, fetchImpl) => normalizeSalesforce(tokens, env, fetchImpl),
  notion: (tokens, _env, fetchImpl) => normalizeNotion(tokens, fetchImpl),
  figma: (tokens, _env, fetchImpl) => normalizeFigma(tokens, fetchImpl),
  linear: (tokens, _env, fetchImpl) => normalizeLinear(tokens, fetchImpl),
  dropbox: (tokens, _env, fetchImpl) => normalizeDropbox(tokens, fetchImpl),
  zoom: (tokens, _env, fetchImpl) => normalizeZoom(tokens, fetchImpl),
  huggingface: (tokens, _env, fetchImpl) => normalizeHuggingface(tokens, fetchImpl),
  vercel: (tokens, _env, fetchImpl) => normalizeVercel(tokens, fetchImpl),
  railway: (tokens, _env, fetchImpl) => normalizeRailway(tokens, fetchImpl),
  hubspot: (tokens, _env, fetchImpl) => normalizeHubspot(tokens, fetchImpl),
  apple: (tokens, env) => normalizeApple(tokens, env),
  facebook: (tokens, env, fetchImpl) => normalizeFacebook(tokens, env, fetchImpl),
  twitter: (tokens, _env, fetchImpl) => normalizeTwitter(tokens, fetchImpl),
  reddit: (tokens, _env, fetchImpl) => normalizeReddit(tokens, fetchImpl),
  spotify: (tokens, _env, fetchImpl) => normalizeSpotify(tokens, fetchImpl),
  twitch: (tokens, env) => normalizeTwitch(tokens, env),
  tiktok: (tokens, _env, fetchImpl) => normalizeTiktok(tokens, fetchImpl),
  roblox: (tokens, _env, fetchImpl) => normalizeRoblox(tokens, fetchImpl),
  kick: (tokens, _env, fetchImpl) => normalizeKick(tokens, fetchImpl),
  paypal: (tokens, env, fetchImpl) => normalizePaypal(tokens, env, fetchImpl),
  polar: (tokens, _env, fetchImpl) => normalizePolar(tokens, fetchImpl),
  patreon: (tokens, _env, fetchImpl) => normalizePatreon(tokens, fetchImpl),
  gumroad: (tokens, _env, fetchImpl) => normalizeGumroad(tokens, fetchImpl),
  paybin: (tokens, env) => normalizePaybin(tokens, env),
};

/**
 * Decide whether this callback is an explicit "link another provider" action for `provider`, and if
 * so which user to link to. Delegates to `oauth-link-intent.resolveSessionLinkTarget` via a lazy
 * import so this module's static graph stays free of `next/headers`.
 *
 * The target is the **current session's** user: the signed `oauth_link_intent` cookie is only an
 * intent flag, and a link is refused unless the callback is signed in as the user who started it
 * (#7822). Fail-soft: any error yields null (a normal sign-in).
 *
 * @param provider The provider slug reported by the callback.
 * @returns The session user id to link to, or null.
 */
export async function resolveLinkIntentUserId(provider: string): Promise<string | null> {
  try {
    const { resolveSessionLinkTarget } = await import('./oauth-link-intent');
    return await resolveSessionLinkTarget(provider);
  } catch {
    return null;
  }
}

/**
 * Build the `getUserInfo(tokens)` hook for a provider: normalize the profile, run the shared
 * account-resolution engine, and either admit the sign-in (return the Better Auth user info) or
 * publish the engine's redirect path and return null (Better Auth then redirects, and the handler
 * wrapper rewrites the `Location`).
 *
 * On admit the returned `email` is the **resolved user's own** address and the identity's
 * `apiome.account` row is synced to that user first (#7823), so Better Auth signs in exactly the
 * user the engine chose. The returned `emailVerified` is computed with the **same** readers the engine uses
 * (`resolveEntraEmailVerified` for azure, `resolveOAuthEmailVerified` otherwise), so Better Auth's
 * own account handling sees the identical verified signal the engine decided over.
 *
 * @param provider The provider slug (github | gitlab | azure | google | okta | aws | keycloak |
 *   oidc | auth0 | line | vk | wechat | atlassian | bitbucket | slack | linkedin |
 *   discord | salesforce | notion | figma | linear | dropbox | zoom | huggingface | vercel |
 *   railway | hubspot | apple | facebook | twitter | reddit | spotify | twitch | tiktok |
 *   roblox | kick | paypal | polar | patreon | gumroad | paybin).
 * @param deps Injectable dependencies (store, fetch, link-intent resolver, env).
 * @returns A `getUserInfo` function returning the Better Auth user info on admit, or null otherwise.
 */
export function makeOAuthGetUserInfo(
  provider: string,
  deps: OAuthRunnerDeps = {}
): (tokens: OAuth2Tokens) => Promise<GenericOAuthUserInfo | null> {
  const store = deps.store ?? resolutionStore;
  const fetchImpl = deps.fetchImpl ?? (fetch as unknown as FetchLike);
  const resolveLink = deps.resolveLinkToUserId ?? resolveLinkIntentUserId;
  const envForRun = deps.env ?? process.env;
  const normalize = NORMALIZERS[provider];

  return async (tokens: OAuth2Tokens): Promise<GenericOAuthUserInfo | null> => {
    if (!normalize) {
      // A provider without a normalizer can never sign in — refuse on the stable code rather than
      // letting Better Auth fall through to its own handling.
      setOauthRedirectOverride(loginErrorRedirect(AUTH_ERROR_CODES.PROVIDER_NOT_CONFIGURED));
      return null;
    }

    let normalized: NormalizedOAuthProfile;
    try {
      normalized = await normalize(tokens, envForRun, fetchImpl);
    } catch (error) {
      // A normalizer only throws for a hard rejection — today the Google Workspace-domain gate
      // (OLO-9.2). Refuse the sign-in with the generic on-contract code so it neither leaks whether
      // the domain matched nor drifts from the error contract.
      console.error(`[betterAuthOAuthProviders] ${provider} profile normalization rejected:`, error);
      setOauthRedirectOverride(loginErrorRedirect(AUTH_ERROR_CODES.SIGN_IN_FAILED));
      return null;
    }

    const linkToUserId = await resolveLink(provider);

    const ctx: BetterAuthOAuthContext = {
      accountId: normalized.accountId || null,
      profile: normalized.profile,
      tokens: {
        accessToken: tokens.accessToken ?? null,
        refreshToken: tokens.refreshToken ?? null,
        accessTokenExpiresAt: tokens.accessTokenExpiresAt ?? null,
      },
    };

    const { result, resolved } = await resolveBetterAuthOAuthSignInDetailed(
      provider,
      ctx,
      linkToUserId,
      store
    );

    if (result === true) {
      // Admitted. Hand Better Auth the engine's answer to "which user" and nothing it could
      // re-resolve (#7823): the resolved user's own e-mail — never the provider's, which Better Auth
      // would otherwise look up and could match a different account — and an `account` row keyed
      // on this identity that points at that user, so Better Auth finds it by `(providerId,
      // accountId)` and never reaches its e-mail lookup. The session guard
      // (`oauth-session-guard.ts`) then refuses a session for anyone but this user.
      if (!resolved || !resolved.email) {
        setOauthRedirectOverride(loginErrorRedirect(AUTH_ERROR_CODES.SIGN_IN_FAILED));
        return null;
      }
      if (
        store.syncSignInAccount &&
        !(await store.syncSignInAccount(resolved.userId, provider, resolved.accountId))
      ) {
        setOauthRedirectOverride(loginErrorRedirect(AUTH_ERROR_CODES.SIGN_IN_FAILED));
        return null;
      }
      setOauthResolvedUserId(resolved.userId);

      // The verified flag is computed exactly as the engine computed it, so Better Auth's own
      // account handling never sees a different signal than the engine decided over.
      const account = { email_verified: normalized.profile.email_verified };
      const emailVerified =
        provider === 'azure'
          ? resolveEntraEmailVerified(normalized.profile, account, canonicalizeEmail(normalized.email))
          : resolveOAuthEmailVerified(normalized.profile, account);

      // Apple sends the name on first consent only, and link-only providers may send none: fall
      // back to the resolved user's name rather than the opaque account id.
      return {
        id: resolved.accountId,
        email: resolved.email,
        emailVerified,
        name: normalized.name ?? resolved.name ?? resolved.accountId,
        image: normalized.image ?? undefined,
      };
    }

    // Any non-admit outcome is either a redirect path (login error, onboarding, or linked-accounts)
    // or a contained `false` (a store/provider fault the engine swallowed rather than admitting).
    // Map the bare `false` to the generic on-contract failure code so a fault never leaks and never
    // falls through to a sign-in. Publish the path and return null so Better Auth aborts before
    // creating any user.
    setOauthRedirectOverride(
      typeof result === 'string' ? result : loginErrorRedirect(AUTH_ERROR_CODES.SIGN_IN_FAILED)
    );
    return null;
  };
}

/* ── Config builder ────────────────────────────────────────────────────────────────────────── */

/**
 * Build one {@link GenericOAuthConfig} for a provider id, or null when the id is not one this
 * module implements. Wires the client credentials (from the resolved env), the endpoint/issuer
 * overrides (OLO-7.4), the scopes and PKCE posture that match the NextAuth providers, and the
 * `getUserInfo` hook that carries verified-email normalization + the `hd` gate + the resolution
 * decision.
 *
 * @param providerId The registry provider slug.
 * @param env Environment to read (injectable for tests; defaults to `process.env`).
 * @param deps Injectable runner dependencies forwarded to {@link makeOAuthGetUserInfo}.
 * @returns The generic-OAuth config, or null for an unknown/unsupported id.
 */
export function buildGenericOAuthConfig(
  providerId: string,
  env: Record<string, string | undefined> = process.env,
  deps: OAuthRunnerDeps = {}
): GenericOAuthConfig | null {
  const runnerDeps: OAuthRunnerDeps = { ...deps, env };
  const getUserInfo = makeOAuthGetUserInfo(providerId, runnerDeps);

  switch (providerId) {
    case 'github': {
      const web = githubOauthWebBaseUrl(env);
      return {
        providerId: 'github',
        clientId: readEnvString(env, 'GITHUB_ID') ?? '',
        clientSecret: readEnvString(env, 'GITHUB_SECRET') ?? '',
        authorizationUrl: `${web}/login/oauth/authorize`,
        tokenUrl: `${web}/login/oauth/access_token`,
        userInfoUrl: `${githubApiBaseUrl(env)}/user`,
        scopes: GITHUB_OAUTH_SCOPE.split(/\s+/).filter(Boolean),
        // GitHub OAuth Apps do not support PKCE; this confidential client authenticates the code
        // exchange with GITHUB_SECRET (state is enforced by Better Auth). Mirrors the NextAuth
        // `checks: ['state']` posture.
        pkce: false,
        getUserInfo,
      };
    }
    case 'gitlab': {
      const base = gitlabBaseUrl(env);
      return {
        providerId: 'gitlab',
        clientId: readEnvString(env, 'GITLAB_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'GITLAB_CLIENT_SECRET') ?? '',
        authorizationUrl: `${base}/oauth/authorize`,
        tokenUrl: `${base}/oauth/token`,
        userInfoUrl: `${base}/api/v4/user`,
        scopes: GITLAB_OAUTH_SCOPE.split(/\s+/).filter(Boolean),
        pkce: true,
        getUserInfo,
      };
    }
    case 'google': {
      return {
        providerId: 'google',
        clientId: readEnvString(env, 'GOOGLE_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'GOOGLE_CLIENT_SECRET') ?? '',
        // Discovery honours the GOOGLE_ISSUER override so the e2e journey can point sign-in at a mock
        // issuer; the authorization/token endpoints come from the discovery document.
        discoveryUrl: `${googleIssuerBaseUrl(env)}/.well-known/openid-configuration`,
        scopes: ['openid', 'email', 'profile'],
        pkce: true,
        getUserInfo,
      };
    }
    case 'azure': {
      const tenant = readEnvString(env, 'AZURE_AD_TENANT') ?? 'common';
      return {
        providerId: 'azure',
        clientId: readEnvString(env, 'AZURE_AD_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'AZURE_AD_CLIENT_SECRET') ?? '',
        // Tenant-scoped OIDC discovery against the Entra authority (overridable via
        // AZURE_AD_AUTHORITY_BASE_URL); `offline_access` makes Microsoft issue a refresh token.
        discoveryUrl: `${entraAuthorityBaseUrl(env)}/${tenant}/v2.0/.well-known/openid-configuration`,
        scopes: ['openid', 'profile', 'email', 'offline_access'],
        pkce: true,
        getUserInfo,
      };
    }
    case 'okta': {
      return {
        providerId: 'okta',
        clientId: readEnvString(env, 'OKTA_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'OKTA_CLIENT_SECRET') ?? '',
        // Org / authorization-server issuer (required via OLO-9.1); discovery supplies authorize/token.
        discoveryUrl: `${oktaIssuerBaseUrl(env)}/.well-known/openid-configuration`,
        scopes: ['openid', 'email', 'profile'],
        pkce: true,
        getUserInfo,
      };
    }
    case 'aws': {
      return {
        providerId: 'aws',
        clientId: readEnvString(env, 'COGNITO_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'COGNITO_CLIENT_SECRET') ?? '',
        // Cognito user-pool issuer (required via OLO-9.1); discovery supplies authorize/token
        // (Hosted UI). Form: https://cognito-idp.<region>.amazonaws.com/<userPoolId>
        discoveryUrl: `${cognitoIssuerBaseUrl(env)}/.well-known/openid-configuration`,
        scopes: ['openid', 'email', 'profile'],
        pkce: true,
        getUserInfo,
      };
    }
    case 'keycloak': {
      return {
        providerId: 'keycloak',
        clientId: readEnvString(env, 'KEYCLOAK_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'KEYCLOAK_CLIENT_SECRET') ?? '',
        // Realm issuer (required via OLO-9.1); discovery supplies authorize/token.
        // Form: https://kc.example.com/realms/<realm>
        discoveryUrl: `${keycloakIssuerBaseUrl(env)}/.well-known/openid-configuration`,
        scopes: ['openid', 'email', 'profile'],
        pkce: true,
        getUserInfo,
      };
    }
    case 'oidc': {
      return {
        providerId: 'oidc',
        clientId: readEnvString(env, 'OIDC_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'OIDC_CLIENT_SECRET') ?? '',
        // Generic IdP issuer (required via OLO-9.1); discovery supplies authorize/token.
        // Optional OIDC_SCOPES overrides the default openid/profile/email trio (OLO-9.6).
        discoveryUrl: `${oidcIssuerBaseUrl(env)}/.well-known/openid-configuration`,
        scopes: oidcScopes(env),
        pkce: true,
        getUserInfo,
      };
    }
    case 'auth0': {
      return {
        providerId: 'auth0',
        clientId: readEnvString(env, 'AUTH0_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'AUTH0_CLIENT_SECRET') ?? '',
        // Tenant issuer (required via OLO-9.1); discovery supplies authorize/token.
        // Form: https://<tenant>.auth0.com
        discoveryUrl: `${auth0IssuerBaseUrl(env)}/.well-known/openid-configuration`,
        scopes: ['openid', 'email', 'profile'],
        pkce: true,
        getUserInfo,
      };
    }
    case 'line': {
      return {
        providerId: 'line',
        clientId: readEnvString(env, 'LINE_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'LINE_CLIENT_SECRET') ?? '',
        // Fixed LINE Login v2.1 endpoints (Better Auth `line()` helper). Email requires an
        // approved channel permission; multi-channel JP/TW/TH use distinct providerIds in docs.
        authorizationUrl: 'https://access.line.me/oauth2/v2.1/authorize',
        tokenUrl: 'https://api.line.me/oauth2/v2.1/token',
        userInfoUrl: LINE_USERINFO_URL,
        scopes: ['openid', 'profile', 'email'],
        pkce: true,
        getUserInfo,
      };
    }
    case 'vk': {
      return {
        providerId: 'vk',
        clientId: readEnvString(env, 'VK_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'VK_CLIENT_SECRET') ?? '',
        // Fixed VK ID endpoints (Better Auth `vk()` helper). Email arrives with the grant but
        // no verified claim → fail-closed link-first. user_info is POST form (see normalizeVk).
        authorizationUrl: VK_AUTHORIZE_URL,
        tokenUrl: VK_TOKEN_URL,
        userInfoUrl: VK_USERINFO_URL,
        scopes: ['email', 'phone'],
        pkce: true,
        getUserInfo,
      };
    }
    case 'wechat': {
      const clientId = readEnvString(env, 'WECHAT_CLIENT_ID') ?? '';
      const lang = readEnvString(env, 'WECHAT_LANG') === 'en' ? 'en' : 'cn';
      return {
        providerId: 'wechat',
        clientId,
        clientSecret: readEnvString(env, 'WECHAT_CLIENT_SECRET') ?? '',
        // QR Website App flow (Better Auth `wechat()`). Hash `#wechat_redirect` is required by
        // WeChat; `appid` (not `client_id`) is the credential param — also set via
        // authorizationUrlParams. Custom getToken performs the GET appid/secret exchange.
        // No email → link-only. Identity prefers unionid over openid (see AUTH_PROVIDER_SETUP.md).
        authorizationUrl: WECHAT_AUTHORIZE_URL,
        tokenUrl: WECHAT_TOKEN_URL,
        userInfoUrl: WECHAT_USERINFO_URL,
        scopes: ['snsapi_login'],
        pkce: false,
        authorizationUrlParams: { appid: clientId, lang },
        getToken: (data) =>
          exchangeWechatAuthorizationCode(
            data,
            env,
            runnerDeps.fetchImpl ?? (fetch as unknown as FetchLike)
          ),
        getUserInfo,
      };
    }
    case 'atlassian': {
      return {
        providerId: 'atlassian',
        clientId: readEnvString(env, 'ATLASSIAN_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'ATLASSIAN_CLIENT_SECRET') ?? '',
        // Fixed Atlassian OAuth 2.0 (3LO) endpoints — no issuer. The profile comes from the User
        // Identity API (`/me`), which needs the `read:me` scope and the `api.atlassian.com`
        // audience; `prompt=consent` is what Atlassian's authorize endpoint expects.
        authorizationUrl: ATLASSIAN_AUTHORIZE_URL,
        tokenUrl: ATLASSIAN_TOKEN_URL,
        userInfoUrl: ATLASSIAN_USERINFO_URL,
        scopes: ['read:me', 'read:account'],
        pkce: true,
        authorizationUrlParams: { audience: ATLASSIAN_AUDIENCE, prompt: 'consent' },
        getUserInfo,
      };
    }
    case 'bitbucket': {
      return {
        providerId: 'bitbucket',
        clientId: readEnvString(env, 'BITBUCKET_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'BITBUCKET_CLIENT_SECRET') ?? '',
        // Fixed Bitbucket Cloud endpoints — no issuer. The `email` scope unlocks
        // `/2.0/user/emails` (see normalizeBitbucket).
        authorizationUrl: BITBUCKET_AUTHORIZE_URL,
        tokenUrl: BITBUCKET_TOKEN_URL,
        userInfoUrl: BITBUCKET_USERINFO_URL,
        scopes: BITBUCKET_OAUTH_SCOPE.split(/\s+/).filter(Boolean),
        // Bitbucket's documented code exchange authenticates the consumer with HTTP Basic
        // (key:secret) and does not document PKCE; like GitHub, this confidential client relies
        // on the secret and Better Auth's `state` check.
        authentication: 'basic',
        pkce: false,
        getUserInfo,
      };
    }
    case 'slack': {
      return {
        providerId: 'slack',
        clientId: readEnvString(env, 'SLACK_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'SLACK_CLIENT_SECRET') ?? '',
        // Sign in with Slack is OpenID Connect on one fixed issuer — no issuer to configure;
        // discovery supplies the authorize/token endpoints. Like Better Auth's `slack()` helper
        // this confidential client sends no PKCE challenge: it authenticates the code exchange
        // with the client secret, and Better Auth enforces `state`.
        discoveryUrl: SLACK_DISCOVERY_URL,
        scopes: ['openid', 'profile', 'email'],
        pkce: false,
        getUserInfo,
      };
    }
    case 'linkedin': {
      return {
        providerId: 'linkedin',
        clientId: readEnvString(env, 'LINKEDIN_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'LINKEDIN_CLIENT_SECRET') ?? '',
        // Sign In with LinkedIn is OpenID Connect on one fixed issuer — no issuer to configure;
        // discovery supplies the authorize/token endpoints. Like Better Auth's `linkedin()` helper
        // this confidential client sends no PKCE challenge (LinkedIn offers PKCE only to native
        // apps, on a separate endpoint): it authenticates the code exchange with the client
        // secret in the request body, and Better Auth enforces `state`.
        discoveryUrl: LINKEDIN_DISCOVERY_URL,
        scopes: ['openid', 'profile', 'email'],
        pkce: false,
        getUserInfo,
      };
    }
    case 'discord': {
      return {
        providerId: 'discord',
        clientId: readEnvString(env, 'DISCORD_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'DISCORD_CLIENT_SECRET') ?? '',
        // Fixed Discord OAuth 2.0 endpoints, mirrored from Better Auth's `discord()` helper — no
        // issuer. `identify` returns the user, `email` adds the address and its `verified` flag
        // (see normalizeDiscord). Like the helper, this confidential client sends no PKCE
        // challenge (it authenticates the code exchange with the client secret, and Better Auth
        // enforces `state`) and asks with `prompt=none`, so a person who has already authorized
        // the application is not shown Discord's consent screen again.
        authorizationUrl: DISCORD_AUTHORIZE_URL,
        tokenUrl: DISCORD_TOKEN_URL,
        userInfoUrl: DISCORD_USERINFO_URL,
        scopes: ['identify', 'email'],
        pkce: false,
        prompt: 'none',
        getUserInfo,
      };
    }
    case 'salesforce': {
      return {
        providerId: 'salesforce',
        clientId: readEnvString(env, 'SALESFORCE_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'SALESFORCE_CLIENT_SECRET') ?? '',
        // Discovery on the configured issuer — login.salesforce.com unless SALESFORCE_ISSUER
        // names a My Domain or a sandbox — supplies authorize/token. PKCE on, as Better Auth's
        // `salesforce()` helper does and as newer Salesforce apps require.
        discoveryUrl: `${salesforceIssuerBaseUrl(env)}/.well-known/openid-configuration`,
        scopes: ['openid', 'email', 'profile'],
        pkce: true,
        getUserInfo,
      };
    }
    case 'notion': {
      return {
        providerId: 'notion',
        clientId: readEnvString(env, 'NOTION_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'NOTION_CLIENT_SECRET') ?? '',
        // Fixed Notion OAuth 2.0 endpoints, mirrored from Better Auth's `notion()` helper — no
        // issuer. Notion has no scopes (an integration's capabilities are set on the integration),
        // `owner=user` asks for a user-level grant so the token names the person who authorized
        // it, and the code exchange authenticates with HTTP Basic. Like the helper, this
        // confidential client sends no PKCE challenge (Better Auth enforces `state`). The owner
        // user's email carries no verified claim → fail-closed link-first (see normalizeNotion).
        authorizationUrl: NOTION_AUTHORIZE_URL,
        tokenUrl: NOTION_TOKEN_URL,
        userInfoUrl: NOTION_USERINFO_URL,
        scopes: [],
        authorizationUrlParams: { owner: 'user' },
        authentication: 'basic',
        pkce: false,
        getUserInfo,
      };
    }
    case 'figma': {
      return {
        providerId: 'figma',
        clientId: readEnvString(env, 'FIGMA_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'FIGMA_CLIENT_SECRET') ?? '',
        // Fixed Figma OAuth 2.0 endpoints, mirrored from Better Auth's `figma()` helper — no
        // issuer. `current_user:read` is the one scope `/v1/me` needs; the code exchange
        // authenticates with HTTP Basic, and the helper requires a PKCE verifier, so PKCE stays
        // on. The `/v1/me` email carries no verified claim → fail-closed link-first (see
        // normalizeFigma).
        authorizationUrl: FIGMA_AUTHORIZE_URL,
        tokenUrl: FIGMA_TOKEN_URL,
        userInfoUrl: FIGMA_USERINFO_URL,
        scopes: ['current_user:read'],
        authentication: 'basic',
        pkce: true,
        getUserInfo,
      };
    }
    case 'linear': {
      return {
        providerId: 'linear',
        clientId: readEnvString(env, 'LINEAR_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'LINEAR_CLIENT_SECRET') ?? '',
        // Fixed Linear OAuth 2.0 endpoints, mirrored from Better Auth's `linear()` helper — no
        // issuer. `read` is the one scope the `viewer` query needs; the code exchange sends the
        // client id and secret in the form body, and like the helper this confidential client
        // sends no PKCE challenge (Better Auth enforces `state`). Linear has no REST userinfo
        // endpoint, so `userInfoUrl` names the GraphQL endpoint the normalizer POSTs to. The
        // viewer email carries no verified claim → fail-closed link-first (see normalizeLinear).
        authorizationUrl: LINEAR_AUTHORIZE_URL,
        tokenUrl: LINEAR_TOKEN_URL,
        userInfoUrl: LINEAR_GRAPHQL_URL,
        scopes: ['read'],
        authentication: 'post',
        pkce: false,
        getUserInfo,
      };
    }
    case 'dropbox': {
      return {
        providerId: 'dropbox',
        clientId: readEnvString(env, 'DROPBOX_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'DROPBOX_CLIENT_SECRET') ?? '',
        // Fixed Dropbox OAuth 2.0 endpoints, mirrored from Better Auth's `dropbox()` helper — no
        // issuer. `account_info.read` is the one scope `get_current_account` needs; the code
        // exchange sends the client id and secret in the form body together with the PKCE
        // verifier (the helper passes one, so PKCE stays on). No `token_access_type` is sent:
        // Apiome keeps no Dropbox token, so the default short-lived grant is enough.
        // `userInfoUrl` names the RPC endpoint the normalizer POSTs to; its `email_verified`
        // flag is honored fail-closed (see normalizeDropbox).
        authorizationUrl: DROPBOX_AUTHORIZE_URL,
        tokenUrl: DROPBOX_TOKEN_URL,
        userInfoUrl: DROPBOX_USERINFO_URL,
        scopes: ['account_info.read'],
        authentication: 'post',
        pkce: true,
        getUserInfo,
      };
    }
    case 'zoom': {
      return {
        providerId: 'zoom',
        clientId: readEnvString(env, 'ZOOM_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'ZOOM_CLIENT_SECRET') ?? '',
        // Fixed Zoom OAuth 2.0 endpoints, mirrored from Better Auth's `zoom()` helper — no
        // issuer. No scope is requested: the helper sends none, because a Zoom app's scopes are
        // chosen on the app (`user:read:user` is the one `/v2/users/me` needs). The code exchange
        // sends the client id and secret in the form body together with the PKCE verifier (the
        // helper's default, so PKCE stays on). The `verified` flag of `/v2/users/me` is
        // normalized fail-closed to `email_verified` (see normalizeZoom).
        authorizationUrl: ZOOM_AUTHORIZE_URL,
        tokenUrl: ZOOM_TOKEN_URL,
        userInfoUrl: ZOOM_USERINFO_URL,
        scopes: [],
        authentication: 'post',
        pkce: true,
        getUserInfo,
      };
    }
    case 'huggingface': {
      return {
        providerId: 'huggingface',
        clientId: readEnvString(env, 'HUGGINGFACE_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'HUGGINGFACE_CLIENT_SECRET') ?? '',
        // Sign in with Hugging Face is OpenID Connect on one fixed issuer — no issuer to
        // configure; discovery supplies the authorize/token endpoints. Like Better Auth's
        // `huggingface()` helper it asks for `openid profile email` and sends a PKCE challenge
        // (discovery advertises `S256`); the code exchange also carries the client secret.
        discoveryUrl: HUGGINGFACE_DISCOVERY_URL,
        scopes: ['openid', 'profile', 'email'],
        pkce: true,
        getUserInfo,
      };
    }
    case 'vercel': {
      return {
        providerId: 'vercel',
        clientId: readEnvString(env, 'VERCEL_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'VERCEL_CLIENT_SECRET') ?? '',
        // Fixed Sign in with Vercel endpoints, mirrored from Better Auth's `vercel()` helper — no
        // issuer. The app's **Manage** page must enable the `email` and `profile` scopes Apiome
        // asks for (Vercel rejects a request for a scope the app does not have). The code
        // exchange sends the client id and secret in the form body together with the PKCE
        // verifier; Vercel requires PKCE (`S256`). The userinfo `email_verified` flag is
        // re-stamped fail-closed (see normalizeVercel).
        authorizationUrl: VERCEL_AUTHORIZE_URL,
        tokenUrl: VERCEL_TOKEN_URL,
        userInfoUrl: VERCEL_USERINFO_URL,
        scopes: ['openid', 'email', 'profile'],
        authentication: 'post',
        pkce: true,
        getUserInfo,
      };
    }
    case 'railway': {
      return {
        providerId: 'railway',
        clientId: readEnvString(env, 'RAILWAY_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'RAILWAY_CLIENT_SECRET') ?? '',
        // Fixed Login with Railway endpoints, mirrored from Better Auth's `railway()` helper — no
        // issuer. The app must be a **Web** (confidential) app: a Native app has no client secret.
        // Like the helper, the code exchange sends the client id and secret as HTTP Basic, and a
        // PKCE challenge (`S256`, the only method Railway supports) is sent — Railway recommends
        // it for web apps. The `/oauth/me` email carries no documented verified claim →
        // fail-closed link-first (see normalizeRailway).
        authorizationUrl: RAILWAY_AUTHORIZE_URL,
        tokenUrl: RAILWAY_TOKEN_URL,
        userInfoUrl: RAILWAY_USERINFO_URL,
        scopes: ['openid', 'email', 'profile'],
        authentication: 'basic',
        pkce: true,
        getUserInfo,
      };
    }
    case 'hubspot': {
      return {
        providerId: 'hubspot',
        clientId: readEnvString(env, 'HUBSPOT_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'HUBSPOT_CLIENT_SECRET') ?? '',
        // Fixed HubSpot OAuth endpoints, mirrored from Better Auth's `hubspot()` helper — no
        // issuer. `oauth` is the one scope token info needs (and the helper's default); Apiome
        // reads no CRM data. Like the helper, the code exchange sends the client id and secret in
        // the form body and this confidential client sends no PKCE challenge (Better Auth enforces
        // `state`). HubSpot has no userinfo endpoint: the normalizer reads token info, whose URL
        // carries the access token, so no `userInfoUrl` is set. The token-info email carries no
        // verified claim → fail-closed link-first (see normalizeHubspot).
        authorizationUrl: HUBSPOT_AUTHORIZE_URL,
        tokenUrl: HUBSPOT_TOKEN_URL,
        scopes: ['oauth'],
        authentication: 'post',
        pkce: false,
        getUserInfo,
      };
    }
    case 'apple': {
      const credentials = appleCredentials(env);
      const config: GenericOAuthConfig = {
        providerId: 'apple',
        clientId: credentials.clientId,
        // No static secret: getToken mints an ES256 JWT from the .p8 key for each exchange, so the
        // key never leaves this process (a refresh, which Apiome never performs, would carry none).
        clientSecret: '',
        // Fixed Sign in with Apple endpoints on the appleid.apple.com issuer — no issuer to
        // configure. Asking for `name email` obliges `response_mode=form_post`: Apple POSTs the
        // callback, and `apple-sign-in.ts` bridges that POST to the GET this plugin serves. Like
        // Better Auth's `apple()` helper, no PKCE challenge is sent (Better Auth enforces `state`).
        authorizationUrl: APPLE_AUTHORIZE_URL,
        tokenUrl: APPLE_TOKEN_URL,
        scopes: [...APPLE_SCOPES],
        responseMode: 'form_post',
        authorizationUrlParams: { response_mode: 'form_post' },
        pkce: false,
        getToken: (data) =>
          exchangeAppleAuthorizationCode(
            data,
            env,
            runnerDeps.fetchImpl ?? (fetch as unknown as FetchLike)
          ),
        getUserInfo,
      };
      // The key, Team ID and Key ID shape every exchange but sit outside the standard fields, so
      // they feed the signature separately: rotating any of them rebuilds the instance.
      SIGNATURE_SECRET_MATERIAL.set(
        config,
        [credentials.teamId, credentials.keyId, credentials.privateKey].join('\n')
      );
      return config;
    }
    case 'facebook': {
      return {
        providerId: 'facebook',
        clientId: readEnvString(env, 'FACEBOOK_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'FACEBOOK_CLIENT_SECRET') ?? '',
        // Fixed Facebook Login endpoints (Graph v24.0), mirrored from Better Auth's `facebook()`
        // helper — no issuer. `email public_profile` are the helper's default scopes; Apiome reads
        // no pages, posts or friends. Like the helper, the code exchange sends the client id and
        // secret in the form body and this confidential client sends no PKCE challenge (Better
        // Auth enforces `state`). The normalizer checks the token with `debug_token` (which needs
        // the app secret) before reading `/me`, so no `userInfoUrl` is set. The Graph email carries
        // no verified claim → fail-closed link-first (see normalizeFacebook).
        authorizationUrl: FACEBOOK_AUTHORIZE_URL,
        tokenUrl: FACEBOOK_TOKEN_URL,
        scopes: ['email', 'public_profile'],
        authentication: 'post',
        pkce: false,
        getUserInfo,
      };
    }
    case 'twitter': {
      return {
        providerId: 'twitter',
        clientId: readEnvString(env, 'TWITTER_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'TWITTER_CLIENT_SECRET') ?? '',
        // Fixed X OAuth 2.0 endpoints, mirrored from Better Auth's `twitter()` helper — no issuer.
        // The app must be a Web App (confidential client). Like the helper, the code exchange
        // sends the client id and secret as HTTP Basic, and a PKCE challenge (`S256`) is sent — X
        // requires PKCE on every authorization. Scopes are the helper's defaults minus
        // `offline.access`: Apiome needs no refresh token. `users.read` and `tweet.read` are both
        // required by `/2/users/me`; `users.email` asks for the email. The normalizer reads two
        // resources (profile, then email), so no `userInfoUrl` is set. The email is often missing
        // and is never trusted → fail-closed link-first (see normalizeTwitter).
        authorizationUrl: TWITTER_AUTHORIZE_URL,
        tokenUrl: TWITTER_TOKEN_URL,
        scopes: ['users.read', 'tweet.read', 'users.email'],
        authentication: 'basic',
        pkce: true,
        getUserInfo,
      };
    }
    case 'reddit': {
      return {
        providerId: 'reddit',
        clientId: readEnvString(env, 'REDDIT_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'REDDIT_CLIENT_SECRET') ?? '',
        // Fixed Reddit OAuth 2.0 endpoints, mirrored from Better Auth's `reddit()` helper — no
        // issuer. The app must be a **web app** (confidential client). Like the helper, the code
        // exchange sends the client id and secret as HTTP Basic, and no PKCE challenge is sent
        // (Better Auth enforces `state`). `identity` is the helper's default and the only scope
        // `/api/v1/me` needs; Apiome reads no posts, comments, subreddits or messages.
        // `duration=temporary` asks for no refresh token — Apiome keeps no Reddit token. Reddit
        // exposes no email address → link-only (see normalizeReddit).
        authorizationUrl: REDDIT_AUTHORIZE_URL,
        tokenUrl: REDDIT_TOKEN_URL,
        scopes: ['identity'],
        authentication: 'basic',
        pkce: false,
        authorizationUrlParams: { duration: 'temporary' },
        getUserInfo,
      };
    }
    case 'spotify': {
      return {
        providerId: 'spotify',
        clientId: readEnvString(env, 'SPOTIFY_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'SPOTIFY_CLIENT_SECRET') ?? '',
        // Fixed Spotify OAuth 2.0 endpoints, mirrored from Better Auth's `spotify()` helper — no
        // issuer. Like the helper, the code exchange sends the client id and secret in the form
        // body and a PKCE challenge (`S256`) is sent. `user-read-email` is the helper's default
        // and the only scope Apiome asks for; `/v1/me` needs none for the id, name and picture.
        // Apiome reads no playlists, library, listening history or playback. The email is
        // documented as unverified → fail-closed link-first (see normalizeSpotify).
        authorizationUrl: SPOTIFY_AUTHORIZE_URL,
        tokenUrl: SPOTIFY_TOKEN_URL,
        scopes: ['user-read-email'],
        authentication: 'post',
        pkce: true,
        getUserInfo,
      };
    }
    case 'twitch': {
      return {
        providerId: 'twitch',
        clientId: readEnvString(env, 'TWITCH_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'TWITCH_CLIENT_SECRET') ?? '',
        // Twitch OIDC on one fixed issuer — no issuer to configure; discovery supplies the
        // authorize/token endpoints. Like Better Auth's `twitch()` helper it asks for `openid`
        // and `user:read:email` (the scope Twitch needs before it shares the email) and names
        // the id-token claims it wants in a `claims` request. Twitch's token endpoint takes the
        // client id and secret in the form body, and Twitch documents no PKCE support, so no
        // challenge is sent (the helper sends none either). Apiome reads no streams, follows, chat or
        // subscriptions. Trusted on `email_verified` (see normalizeTwitch).
        discoveryUrl: TWITCH_DISCOVERY_URL,
        scopes: ['openid', 'user:read:email'],
        authorizationUrlParams: { claims: TWITCH_ID_TOKEN_CLAIMS },
        authentication: 'post',
        pkce: false,
        getUserInfo,
      };
    }
    case 'tiktok': {
      const clientKey = readEnvString(env, 'TIKTOK_CLIENT_KEY') ?? '';
      return {
        providerId: 'tiktok',
        clientId: clientKey,
        clientSecret: readEnvString(env, 'TIKTOK_CLIENT_SECRET') ?? '',
        // Fixed TikTok Login Kit endpoints, mirrored from Better Auth's `tiktok()` helper — no
        // issuer. TikTok names the client credential `client_key`: it is sent on the authorize
        // request through authorizationUrlParams (the generic plugin's `client_id` is ignored by
        // TikTok), and the custom getToken performs the form-body `client_key` / `client_secret`
        // exchange. `user.info.profile` is the helper's default and the only scope the user-info
        // fields need (one scope, so TikTok's comma separator never matters); Apiome reads no
        // videos, followers, likes or messages. Like the helper, no PKCE challenge is sent
        // (Better Auth enforces `state`). TikTok exposes no email address → link-only (see
        // normalizeTiktok).
        authorizationUrl: TIKTOK_AUTHORIZE_URL,
        tokenUrl: TIKTOK_TOKEN_URL,
        scopes: ['user.info.profile'],
        pkce: false,
        authorizationUrlParams: { client_key: clientKey },
        getToken: (data) =>
          exchangeTiktokAuthorizationCode(
            data,
            env,
            runnerDeps.fetchImpl ?? (fetch as unknown as FetchLike)
          ),
        getUserInfo,
      };
    }
    case 'roblox': {
      return {
        providerId: 'roblox',
        clientId: readEnvString(env, 'ROBLOX_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'ROBLOX_CLIENT_SECRET') ?? '',
        // Roblox OIDC on one fixed issuer — no issuer to configure; discovery supplies the
        // authorize/token endpoints. Like Better Auth's `roblox()` helper it asks for `openid` and
        // `profile` only (never `email`), prompts with `select_account consent`, sends the client
        // id and secret in the form body and sends no PKCE challenge (Better Auth enforces
        // `state`). Apiome reads no experiences, groups, inventory or Robux. No email claim →
        // link-only (see normalizeRoblox).
        discoveryUrl: ROBLOX_DISCOVERY_URL,
        scopes: ['openid', 'profile'],
        prompt: 'select_account consent',
        authentication: 'post',
        pkce: false,
        getUserInfo,
      };
    }
    case 'kick': {
      return {
        providerId: 'kick',
        clientId: readEnvString(env, 'KICK_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'KICK_CLIENT_SECRET') ?? '',
        // Fixed Kick OAuth 2.1 endpoints, mirrored from Better Auth's `kick()` helper — no issuer.
        // Like the helper, the code exchange sends the client id and secret in the form body and
        // a PKCE challenge (`S256`) is sent; Kick refuses an authorization without one.
        // `user:read` is the helper's default and the only scope Apiome asks for. Apiome reads no
        // channels, chat, streams, followers or subscriptions. The email carries no verified
        // claim → fail-closed link-first (see normalizeKick).
        authorizationUrl: KICK_AUTHORIZE_URL,
        tokenUrl: KICK_TOKEN_URL,
        scopes: ['user:read'],
        authentication: 'post',
        pkce: true,
        getUserInfo,
      };
    }
    case 'paypal': {
      return {
        providerId: 'paypal',
        clientId: readEnvString(env, 'PAYPAL_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'PAYPAL_CLIENT_SECRET') ?? '',
        // Log in with PayPal on OIDC discovery — the live issuer unless PAYPAL_ENVIRONMENT is
        // `sandbox` — which supplies the authorize/token endpoints. Like Better Auth's `paypal()`
        // helper, the code exchange sends the client id and secret as HTTP Basic (PayPal's token
        // endpoint requires it) and no PKCE verifier (Better Auth enforces `state`). The scopes are
        // the OIDC trio; the app must have them enabled under Log in with PayPal. Apiome reads no
        // payments, addresses or account details.
        discoveryUrl: paypalDiscoveryUrl(env),
        scopes: ['openid', 'email', 'profile'],
        authentication: 'basic',
        pkce: false,
        getUserInfo,
      };
    }
    case 'polar': {
      return {
        providerId: 'polar',
        clientId: readEnvString(env, 'POLAR_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'POLAR_CLIENT_SECRET') ?? '',
        // Fixed Polar OAuth 2.0 / OIDC endpoints, mirrored from Better Auth's `polar()` helper — no
        // issuer. Like the helper, the code exchange sends the client id and secret in the form
        // body and a PKCE challenge (`S256`) is sent. The scopes are the helper's default OIDC
        // trio; Apiome reads no organizations, products, orders or subscriptions. Polar's
        // `email_verified` claim → trusted when true, fail-closed otherwise (see normalizePolar).
        authorizationUrl: POLAR_AUTHORIZE_URL,
        tokenUrl: POLAR_TOKEN_URL,
        scopes: ['openid', 'profile', 'email'],
        authentication: 'post',
        pkce: true,
        getUserInfo,
      };
    }
    case 'patreon': {
      return {
        providerId: 'patreon',
        clientId: readEnvString(env, 'PATREON_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'PATREON_CLIENT_SECRET') ?? '',
        // Fixed Patreon OAuth 2.0 endpoints, mirrored from Better Auth's `patreon()` helper — no
        // issuer. Like the helper, the code exchange sends the client id and secret in the form
        // body and no PKCE challenge is sent (Better Auth enforces `state`). `identity[email]` is
        // the helper's default and the only scope Apiome asks for; Apiome reads no campaigns,
        // memberships, pledges or posts. `is_email_verified` → trusted when true, fail-closed
        // otherwise (see normalizePatreon).
        authorizationUrl: PATREON_AUTHORIZE_URL,
        tokenUrl: PATREON_TOKEN_URL,
        scopes: ['identity[email]'],
        authentication: 'post',
        pkce: false,
        getUserInfo,
      };
    }
    case 'gumroad': {
      return {
        providerId: 'gumroad',
        clientId: readEnvString(env, 'GUMROAD_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'GUMROAD_CLIENT_SECRET') ?? '',
        // Fixed Gumroad OAuth 2.0 endpoints, mirrored from Better Auth's `gumroad()` helper — no
        // issuer. Like the helper, the code exchange sends the client id and secret in the form
        // body and no PKCE challenge is sent (Better Auth enforces `state`). `view_profile` is the
        // helper's default and the only scope Apiome asks for; Apiome reads no products, sales,
        // subscribers or payouts. The email carries no verified claim → fail-closed link-first
        // (see normalizeGumroad).
        authorizationUrl: GUMROAD_AUTHORIZE_URL,
        tokenUrl: GUMROAD_TOKEN_URL,
        scopes: ['view_profile'],
        authentication: 'post',
        pkce: false,
        getUserInfo,
      };
    }
    case 'paybin': {
      return {
        providerId: 'paybin',
        clientId: readEnvString(env, 'PAYBIN_CLIENT_ID') ?? '',
        clientSecret: readEnvString(env, 'PAYBIN_CLIENT_SECRET') ?? '',
        // Fixed Paybin OIDC endpoints, mirrored from Better Auth's `paybin()` helper on its default
        // issuer — no issuer to configure. Like the helper, the code exchange sends the client id
        // and secret in the form body and a PKCE challenge (`S256`) is sent (the helper requires
        // one). The scopes are the helper's default OIDC trio; Apiome reads no wallets, payments
        // or balances. The id token's `email_verified` claim → trusted when true, fail-closed
        // otherwise (see normalizePaybin).
        authorizationUrl: PAYBIN_AUTHORIZE_URL,
        tokenUrl: PAYBIN_TOKEN_URL,
        scopes: ['openid', 'email', 'profile'],
        authentication: 'post',
        pkce: true,
        getUserInfo,
      };
    }
    default:
      return null;
  }
}

/**
 * Secret material a provider's handshake depends on beyond the standard `clientSecret` (Apple's
 * `.p8` key, Team ID and Key ID), keyed by the config it belongs to. {@link providerConfigSignature}
 * folds a digest of it in, so a rotated key forces a rebuild without the plaintext entering the key.
 */
const SIGNATURE_SECRET_MATERIAL = new WeakMap<GenericOAuthConfig, string>();

/**
 * Build the generic-OAuth config list for this deployment: one entry per **enabled** registry
 * provider, in registry display order. This is the Better Auth analogue of
 * `configuredOAuthProviders` — the registry (`enabledProviders`) is the single source of the enabled
 * set, so unsetting a provider's env vars removes its sign-in route entirely.
 *
 * @param env Environment to read (injectable for tests; defaults to `process.env`).
 * @param deps Injectable runner dependencies forwarded to each provider's `getUserInfo`.
 * @returns The `config` array for the `genericOAuth` plugin (empty when no provider is configured).
 */
export function buildGenericOAuthConfigs(
  env: Record<string, string | undefined> = process.env,
  deps: OAuthRunnerDeps = {}
): GenericOAuthConfig[] {
  const configs: GenericOAuthConfig[] = [];
  for (const descriptor of enabledProviders(env)) {
    const config = buildGenericOAuthConfig(descriptor.id, env, deps);
    if (!config) {
      console.error(
        `[betterAuthOAuthProviders] Provider '${descriptor.id}' is enabled by env but has no ` +
          `Better Auth generic-OAuth config; skipping.`
      );
      continue;
    }
    configs.push(config);
  }
  return configs;
}

/**
 * A stable fingerprint of a generic-OAuth config list, used to decide whether a per-request Better
 * Auth instance can be reused or must be rebuilt (OLO-10.8). Two config lists that would drive the
 * OAuth handshake identically produce the same signature; any change an admin makes from the settings
 * screen — enabling/disabling a provider, or changing a client id, secret, endpoint, or scope —
 * produces a different one, so the next sign-in rebuilds against the new config.
 *
 * The digest covers every field Better Auth's `genericOAuth` uses for the authorize/token/user-info
 * exchange but deliberately excludes the `getUserInfo` closure (a function, not serializable, and
 * identical in behaviour across builds). The client secret is folded in via a SHA-256 digest so a
 * rotated secret still forces a rebuild without the plaintext ever living in the cache key.
 *
 * @param configs The generic-OAuth config list from {@link buildGenericOAuthConfigs}.
 * @returns A hex digest that is equal iff the two config lists are handshake-equivalent.
 */
export function providerConfigSignature(configs: GenericOAuthConfig[]): string {
  const material = configs.map((config) => {
    const extraSecret = SIGNATURE_SECRET_MATERIAL.get(config);
    return {
      providerId: config.providerId,
      clientId: config.clientId,
      // Never place the plaintext secret in the signature; a per-secret digest is enough to detect a
      // rotation. An unset secret hashes to a fixed marker so "no secret" differs from any real one.
      clientSecretDigest:
        typeof config.clientSecret === 'string' && config.clientSecret.length > 0
          ? createHash('sha256').update(config.clientSecret).digest('hex')
          : null,
      authorizationUrl: config.authorizationUrl ?? null,
      tokenUrl: config.tokenUrl ?? null,
      userInfoUrl: config.userInfoUrl ?? null,
      discoveryUrl: config.discoveryUrl ?? null,
      scopes: config.scopes ?? null,
      pkce: config.pkce ?? null,
      extraSecretDigest: extraSecret ? createHash('sha256').update(extraSecret).digest('hex') : null,
    };
  });
  return createHash('sha256').update(JSON.stringify(material)).digest('hex');
}
