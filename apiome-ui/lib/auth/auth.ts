import { betterAuth } from 'better-auth';
import { createAuthMiddleware } from 'better-auth/api';
import { nextCookies } from 'better-auth/next-js';
import { genericOAuth } from 'better-auth/plugins/generic-oauth';
import { twoFactor } from 'better-auth/plugins/two-factor';
import { phoneNumber } from 'better-auth/plugins/phone-number';
import { customSession } from 'better-auth/plugins';
import { sso } from '@better-auth/sso';
import { betterAuthDatabase } from './better-auth-database';
import { augmentBetterAuthUser } from './better-auth-session-shape';
import {
  buildBetterAuthAdvancedOptions,
  buildBetterAuthSessionOptions,
  buildBetterAuthTrustedOrigins,
  resolveBetterAuthBaseUrl,
  resolveBetterAuthSecret,
} from './better-auth-session';
import {
  betterAuthEmailAndPassword,
  credentialRateLimitAfterHandler,
  credentialRateLimitBeforeHandler,
} from './better-auth-credentials';
import { oauthResolutionHandler } from './better-auth-account-resolution';
import { oneTimeCodePlugin } from './better-auth-one-time-code';
import { lastSignInPlugin } from './last-sign-in';
import { accountStateSessionCreateBefore } from './account-state-guard';
import {
  applyOauthRedirectOverride,
  buildGenericOAuthConfigs,
  getOauthRedirectOverride,
  providerConfigSignature,
  runWithOauthRedirectOverride,
} from './better-auth-oauth-providers';
import { AUTO_LINK_TRUSTED_PROVIDERS } from './account-resolution';
import { oauthSessionCreateBefore } from './oauth-session-guard';
import { bindOauthSignupToBrowser } from './oauth-signup-session';
import { appleFormPostRedirect, runWithAppleCallbackScope } from './apple-sign-in';
import { resolveProviderEnv, type EnvMap } from './provider-config-resolver';
import {
  isTwoFactorOtpConfigured,
  resetTwoFactorOtpChannel,
  sendTwoFactorOtp,
} from './two-factor-otp-dispatch';
import { sendPhoneVerificationSms } from './send-two-factor-sms-otp';
import { isE164PhoneNumber } from './phone-number-format';
import { DISABLED_PHONE_NUMBER_PATHS, phoneNumberGuardHandler } from './phone-number-guard';
import {
  LOCKOUT_DURATION_SECONDS,
  LOCKOUT_MAX_FAILED_ATTEMPTS,
  TRUST_DEVICE_MAX_AGE_SECONDS,
} from './two-factor-policy';
import { oauthTwoFactorChallengeHandler } from './two-factor-oauth-challenge';
import { twoFactorReauthHandler } from './two-factor-reauth';
import {
  buildDefaultSsoEntries,
  NO_SSO_PROVIDERS,
  resolveSsoProviders,
  type ResolvedSsoProviders,
} from './sso-provider-resolver';
import {
  runWithSsoRequest,
  ssoAccountCreateBefore,
  ssoArtifactBeforeHandler,
  ssoCallbackAfterHandler,
  ssoSessionCreateBefore,
  ssoUserCreateBefore,
  takeOutOfSeatsRedirect,
} from './sso-resolution';
import { oauthCallbackCompatPlugin, toCoreCallback } from './oauth-callback-compat';
import type { GenericOAuthConfig } from 'better-auth/plugins/generic-oauth';

// The Better Auth server instance shares the same Postgres pool the rest of apiome-ui uses, so a
// migrated session/account read hits the same database as the REST API. `lib/db/db` is a CommonJS
// module (`module.exports = pool`, no ESM exports), so — like every other lib/db consumer — it is
// pulled in with `require`; an ESM default import fails typecheck ("not a module") for this file.
// eslint-disable-next-line @typescript-eslint/no-require-imports
const connectionPool = require('../db/db');

/**
 * The application name Better Auth advertises. Used both as `appName` and as the 2FA `issuer` (the
 * label an authenticator app shows for the account, OLO-10.10 §2.5) — shared here so the two can
 * never drift.
 */
const APP_NAME = 'apiome';

/**
 * Table backing the Better Auth `twoFactor` model (OLO-10.10 #5005).
 *
 * apiome's schema is snake_case, so the plugin's `twoFactor` model is mapped onto `two_factor`
 * (design §2.5). Passed to `twoFactor({ twoFactorTable })`, which sets the model's `modelName`; the
 * plugin's field names stay Better Auth's native quoted camelCase (no field mapping), exactly as the
 * V199 core tables do. MUST match the table created by
 * `apiome-db/scripts/V201__better_auth_two_factor_5005.sql`.
 */
const TWO_FACTOR_TABLE = 'two_factor';

/**
 * The Better Auth SSO plugin's model, pointed at an always-empty view (V312, EID-1.1 #5011).
 *
 * Providers reach the plugin only as `defaultSSO` entries built from apiome's own `sso_provider`
 * tables (enabled providers, verified domains). The plugin falls back to its model for an id or
 * domain it was not given; this view returns no rows, so a disabled or unverified provider can
 * never be found that way, and nothing can be written there.
 */
const SSO_PLUGIN_MODEL = 'sso_provider_plugin_stub';

/**
 * Better Auth routes switched off (EID-1.1 #5011): the SSO plugin's own provider-management and
 * domain-verification endpoints. Providers are registered by an installation admin through
 * apiome-rest (`/v1/admin/sso/providers`), never by a signed-in user through Better Auth — which is
 * what makes the plugin's `trustEmailVerified` safe (see its docs).
 */
export const DISABLED_AUTH_PATHS = [
  '/sso/register',
  '/sso/update-provider',
  '/sso/delete-provider',
  '/sso/get-provider',
  '/sso/providers',
  '/sso/request-domain-verification',
  '/sso/verify-domain',
  // The SSO callback shared by all providers. Apiome's providers return to `/sso/callback/<id>`; the
  // hooks that admit an SSO sign-in and ask for the second factor go by that path (#8251).
  '/sso/callback',
  // Linking starts from Apiome's own signed intent (`oauth-link-intent.ts`), never here (#8251).
  '/link-social',
  // The phoneNumber plugin's sign-in-by-phone and reset-by-phone routes (OLO-9.51 #5071): a number
  // is only ever a place to send two-factor codes, never a way in (`phone-number-guard.ts`).
  ...DISABLED_PHONE_NUMBER_PATHS,
] as const;

/**
 * Assemble the Better Auth configuration (OLO-10.2, extended through 10.7/10.8) for a given
 * generic-OAuth provider list.
 *
 * Everything except the OAuth provider set — the shared Postgres pool, secret, base path, session /
 * cookie parity, the user-model mapping, credential sign-in, account linking, and the resolution /
 * rate-limit hooks — is identical for every caller; only the `genericOAuth` config varies between the
 * static env build ({@link auth}) and the per-request DB-over-env build ({@link resolveRequestAuthInstance}).
 * Keeping one factory guarantees the two never drift — the Better Auth analogue of the NextAuth
 * `makeAuthOptions` split (OLO-8.6 → 10.8).
 *
 * Config notes:
 * - `secret` is `BETTER_AUTH_SECRET` ({@link resolveBetterAuthSecret}); versioned
 *   `BETTER_AUTH_SECRETS` supports non-destructive rotation (design §1).
 * - `baseURL` is `BETTER_AUTH_URL` ({@link resolveBetterAuthBaseUrl}).
 * - `basePath` stays at the default `/api/auth`, matching the route the app already serves.
 * - `session` / `advanced` / `trustedOrigins` implement the OLO-10.3 session strategy & cookie
 *   parity: a 30-day DB session with 24h refresh, a short signed cookie cache, and cross-subdomain
 *   cookie scoping + trusted origins on the shared parent domain (`better-auth-session.ts`,
 *   `docs/BETTER_AUTH_MIGRATION.md` §1).
 * - `nextCookies()` must be the last plugin — it lets Better Auth set cookies from Next.js server
 *   actions (its standard App Router integration).
 *
 * @param oauthConfigs The generic-OAuth provider configs to register (from {@link buildGenericOAuthConfigs}).
 * @returns The complete Better Auth options object for this deployment.
 */
function buildBetterAuthConfig(
  oauthConfigs: GenericOAuthConfig[],
  ssoProviders: ResolvedSsoProviders = NO_SSO_PROVIDERS
) {
  const baseURL = resolveBetterAuthBaseUrl();
  return {
  appName: APP_NAME,
  database: betterAuthDatabase(connectionPool),
  secret: resolveBetterAuthSecret(),
  baseURL: resolveBetterAuthBaseUrl(),
  basePath: '/api/auth',
  disabledPaths: [...DISABLED_AUTH_PATHS],
  trustedOrigins: buildBetterAuthTrustedOrigins(),
  session: buildBetterAuthSessionOptions(),
  advanced: buildBetterAuthAdvancedOptions(),
  // Keep apiome's existing `users` table as Better Auth's `user` model (design §2.1): map the model
  // name (plural table) and the columns that differ from Better Auth's camelCase defaults —
  // `emailVerified → verified` (already boolean, no timestamp conversion) and the snake_case
  // `created_at`/`updated_at`. The reused `users.id` (UUID) is the FK the `session`/`account` tables
  // created by V199 point at. Without this mapping the credential login (below) cannot read the user.
  user: {
    modelName: 'users',
    fields: {
      emailVerified: 'verified',
      createdAt: 'created_at',
      updatedAt: 'updated_at',
    },
  },
  // Credential (email/password) sign-in on the relocated `account` password (OLO-10.5): bcrypt
  // hash/verify so the migrated bcrypt hashes validate under Better Auth (which defaults to scrypt),
  // email verification required (mapped onto `users.verified`), self-service sign-up disabled (new
  // accounts still flow through apiome's signup/admin path, which dual-writes the credential account).
  // See `better-auth-credentials.ts` and docs/BETTER_AUTH_MIGRATION.md §2.3.
  emailAndPassword: betterAuthEmailAndPassword,
  // Account linking is reached only *after* the account-resolution engine has admitted the sign-in
  // in each provider's `getUserInfo` (10.7). On admit, `getUserInfo` hands Better Auth the resolved
  // user's own e-mail and syncs the identity's `account` row to that user (#7823), so Better Auth
  // finds the identity by its key and its e-mail-based linking is not reached in normal operation.
  // As a backstop, only providers that prove the address (`AUTO_LINK_TRUSTED_PROVIDERS`, the
  // `trusted` class in `provider-trust-classes.ts`) are trusted here: a link-first provider's
  // unverified e-mail is refused by Better Auth's own rule (`!trusted && !emailVerified`). Before
  // #7823 every linkable provider was listed, so that rule never fired. The OAuth session guard
  // (`databaseHooks.session.create.before`, below) refuses any session for another user.
  // `encryptOAuthTokens` (#4960): Better Auth seals the provider access / refresh / id tokens it
  // writes to `apiome.account` (keyed on the Better Auth secret), so they are never at rest in
  // plaintext. apiome reads provider tokens from `external_auth_providers`, sealed by
  // `linked-account-token-crypto.ts`; the `account` copies are Better Auth's own.
  account: {
    encryptOAuthTokens: true,
    accountLinking: {
      enabled: true,
      trustedProviders: [...AUTO_LINK_TRUSTED_PROVIDERS],
    },
  },
  // The four live OAuth providers, re-expressed on Better Auth's generic OAuth2/OIDC plugin (10.7
  // #5002). Every provider is built from the shared registry (`enabledProviders`), so the enabled set
  // is identical to the NextAuth path and unsetting a provider's env removes its sign-in route. Each
  // provider's `getUserInfo` re-attaches verified-email normalization (OLO-2.5), the Google `hd` gate
  // (OLO-9.2), the azure nOAuth claims (OLO-1.4), and the account-resolution decision (OLO-10.6) —
  // see `better-auth-oauth-providers.ts`. Providers return to `/oauth2/callback/:id`,
  // which `oauth-callback-compat.ts` serves through Better Auth's core callback; both must come before `nextCookies()` (which stays
  // last so Better Auth can set cookies from Next.js server actions).
  //
  // 2FA (OLO-10.10 #5005 + OLO-9.13/9.15/9.50):
  //   - `issuer: appName` — the label shown in the user's authenticator app (design §2.5).
  //   - `twoFactorTable: TWO_FACTOR_TABLE` — map the plugin's `twoFactor` model onto apiome's
  //     snake_case `two_factor` table (V201). The plugin's own field names stay Better Auth's native
  //     quoted camelCase (`"userId"`/`"secret"`/… — no field mapping, matching the V199 core tables),
  //     so the migration's columns are read out of the box.
  //   - Secret & backup codes are encrypted at rest by the plugin itself, keyed on the Better Auth
  //     secret (`resolveBetterAuthSecret()` above). This is the OLO-10.10 resolution of design R11:
  //     use the plugin's built-in symmetric encryption rather than a bespoke OLO-8.3 envelope, so no
  //     new key-management surface is introduced (docs/BETTER_AUTH_MIGRATION.md §2.5 / R11).
  //   - Email OTP (OLO-9.50 #5070) / SMS OTP (OLO-9.51 #5071): when SendGrid or Twilio is
  //     configured, register `otpOptions.sendOTP`. Better Auth then includes `"otp"` in
  //     `twoFactorMethods` for every `twoFactorEnabled` user at sign-in (server-level), and
  //     `sendTwoFactorOtp` routes each code to the user's inbox or — when they chose SMS and have a
  //     verified number — to their phone (`two-factor-otp-dispatch.ts`).
  //   - `phoneNumber` (OLO-9.51 #5071) stores that verified number ("phoneNumber" /
  //     "phoneNumberVerified", V396). Its sign-in and reset routes are disabled and its two kept
  //     routes are gated to the signed-in user's own account (`phone-number-guard.ts`); verifying a
  //     new number puts the user's codes back on email until they choose SMS again.
  // Placed before `nextCookies()`, which must stay last (see above).
  // `customSession` (OLO-10.12 #5007) shapes every session read into the app contract the UI and the
  // ~106 API routes consume — `session.user.user_id` (= Better Auth's `user.id`) plus the validated
  // active `current_tenant_id` derived at read time from the durable last-active cookie
  // (`better-auth-session-shape.ts`). Because it transforms the `/get-session` response, both the
  // server reader (`auth.api.getSession()`) and the browser client (`authClient.useSession()`) get
  // the identical shape from this one place, matching what the NextAuth `session`/`jwt` callbacks
  // produced. The callback is fail-safe (tenant derivation swallows its own errors), so it can never
  // break a session read. It runs after `twoFactor` and before `nextCookies()` (which must stay last
  // so Better Auth can set cookies from Next.js server actions).
  //
  // One-time-code sign-in (OLO-10.13 #5008): the OAuth-signup completion signs the new user in with a
  // single-use credential code (`auth_one_time_codes`), which Better Auth has no native endpoint for.
  // `oneTimeCodePlugin()` adds `POST /one-time-code/verify` that consumes the code (the bearer proof)
  // and establishes the session via the internal adapter — closing the parity gap #5007 deferred here.
  // Placed before `nextCookies()` (which must stay last) so the session cookie it sets is forwarded
  // from the Next.js server action that calls it (`better-auth-one-time-code-actions.ts`).
  plugins: [
    genericOAuth({ config: oauthConfigs }),
    // Right after `genericOAuth`, whose providers it settles (#8251).
    oauthCallbackCompatPlugin(oauthConfigs.map((config) => config.providerId)),
    twoFactor({
      issuer: APP_NAME,
      twoFactorTable: TWO_FACTOR_TABLE,
      // The sign-in policy (OLO-9.14 #5006), stated rather than left to the plugin's defaults so a
      // dependency upgrade cannot move it and the screens that quote it read the same constants
      // (`two-factor-policy.ts`): a trusted browser skips the second step for 30 days, and ten
      // consecutive wrong codes — across challenges and across authenticator / email / backup
      // codes — lock the factor for 15 minutes (`two_factor."failedVerificationCount"` /
      // `"lockedUntil"`, V201). Backup codes are single-use and stored encrypted by the plugin.
      trustDeviceMaxAge: TRUST_DEVICE_MAX_AGE_SECONDS,
      // Accounts that sign in only through a provider have no password to gate enrolment on
      // (TFA-1.1 #5655). The plugin still demands the password whenever a credential account
      // exists; for the rest, `twoFactorReauthHandler` (hooks.before, below) requires a sign-in
      // within the last ten minutes instead.
      allowPasswordless: true,
      accountLockout: {
        enabled: true,
        maxFailedAttempts: LOCKOUT_MAX_FAILED_ATTEMPTS,
        durationSeconds: LOCKOUT_DURATION_SECONDS,
      },
      ...(isTwoFactorOtpConfigured()
        ? {
            otpOptions: {
              sendOTP: ({
                user,
                otp,
              }: {
                user: { id: string; email: string; name?: string | null };
                otp: string;
              }) => sendTwoFactorOtp({ user, otp }),
            },
          }
        : {}),
    }),
    phoneNumber({
      sendOTP: ({ phoneNumber: to, code }: { phoneNumber: string; code: string }) =>
        sendPhoneVerificationSms({ phoneNumber: to, code }),
      phoneNumberValidator: (value: string) => isE164PhoneNumber(value),
      allowedAttempts: 3,
      callbackOnVerification: async ({ user }: { user: { id: string } }) => {
        await resetTwoFactorOtpChannel(user.id);
      },
    }),
    oneTimeCodePlugin(),
    // Records each completed sign-in on `users.last_login_at`. It must stay after `twoFactor`, so a
    // sign-in waiting on its second factor is not counted (`last-sign-in.ts`).
    lastSignInPlugin(),
    // Enterprise SSO (EID-1.1 #5011): a workspace's own SAML 2.0 / OIDC IdP. Providers come only from
    // `defaultSSO` — apiome's enabled providers × verified domains (`sso-provider-resolver.ts`) — so
    // `domainVerification` marks each verified, the plugin's own model is an empty view, and its
    // management routes are in `disabledPaths`. The account-resolution engine runs in the
    // `databaseHooks` below (`sso-resolution.ts`). SAML: timestamps required, deprecated algorithms
    // refused, every response must answer an AuthnRequest this server sent (no IdP-initiated).
    sso({
      defaultSSO: buildDefaultSsoEntries(ssoProviders, `${baseURL}/api/auth`) as never,
      modelName: SSO_PLUGIN_MODEL,
      providersLimit: 0,
      trustEmailVerified: true,
      domainVerification: { enabled: true },
      organizationProvisioning: { disabled: true },
      saml: {
        requireTimestamps: true,
        allowIdpInitiated: false,
        algorithms: { onDeprecated: 'reject' },
      },
    }),
    customSession(async ({ user, session }) => ({
      session,
      user: await augmentBetterAuthUser(user),
    })),
    nextCookies(),
  ],
  // Credential brute-force limiting (OLO-10.5): the `before` handler refuses a locked
  // `/sign-in/email` attempt before any password work; the `after` handler records the outcome. Both
  // are path-gated and no-op for requests they do not own.
  //
  // Two-factor (TFA-1.1 #5655): `twoFactorReauthHandler` (before) and `oauthTwoFactorChallengeHandler`
  // (after) are path-gated the same way — see `two-factor-reauth.ts` / `two-factor-oauth-challenge.ts`.
  //
  // OAuth account-resolution / nOAuth (OLO-10.6/10.7): the 10.6 `oauthResolutionHandler` reads a
  // `ctx.oauth` payload that would only exist *after* the code exchange, which a `before` hook runs
  // ahead of — so it stays a no-op here. 10.7 finalizes the placement by running the same engine
  // inside each provider's `getUserInfo` (`better-auth-oauth-providers.ts`), the one point in the
  // generic-OAuth callback that has the fetched profile + tokens *before* any user is created. The
  // hook is retained (inert) as defense-in-depth so the resolution gate remains composed on the
  // instance even if a future callback path surfaces `ctx.oauth`.
  //
  // Enterprise SSO (EID-1.1 #5011): an HTTP-Artifact SAML response is refused before the plugin
  // parses it (`ssoArtifactBeforeHandler`), and a failure the plugin redirected with is mapped to a
  // stable `sso-*` code and recorded (`ssoCallbackAfterHandler`). Both no-op outside SSO callbacks.
  hooks: {
    before: createAuthMiddleware(async (ctx) => {
      await credentialRateLimitBeforeHandler(ctx);
      await oauthResolutionHandler(ctx);
      await twoFactorReauthHandler(ctx);
      await phoneNumberGuardHandler(ctx);
      await ssoArtifactBeforeHandler(ctx);
    }),
    after: createAuthMiddleware(async (ctx) => {
      await credentialRateLimitAfterHandler(ctx);
      await ssoCallbackAfterHandler(ctx);
      // Second factor after a provider sign-in (TFA-1.1 #5655): the plugin only challenges password
      // sign-ins, so the OAuth callback is challenged here. Throws the redirect to `/login/2fa`.
      // An SSO sign-in that found no seat carries its out-of-seats page through the challenge
      // rather than replacing it (EID-1.3 #5013).
      await oauthTwoFactorChallengeHandler(ctx, takeOutOfSeatsRedirect);
    }),
  },
  // The account-resolution engine for enterprise SSO sign-ins (EID-1.1 #5011). The SSO plugin hands
  // its verified identity straight to Better Auth core, so the engine runs where core creates rows:
  // each handler is gated to the SSO callback routes and a no-op for everything else. See
  // `sso-resolution.ts` for which decision runs at which step.
  databaseHooks: {
    user: {
      create: {
        before: async (user: Record<string, unknown>, ctx?: unknown) =>
          ssoUserCreateBefore(user, ctx as never),
      },
    },
    account: {
      create: {
        before: async (account: Record<string, unknown>, ctx?: unknown) =>
          ssoAccountCreateBefore(account, ctx as never),
      },
    },
    session: {
      create: {
        // A disabled or deleted account gets no session by any sign-in method
        // (`account-state-guard.ts`); a provider callback's session must belong to the user the
        // engine admitted (`oauth-session-guard.ts`, #7823); then the SSO engine runs for SSO
        // callbacks.
        before: async (session: Record<string, unknown>, ctx?: unknown) => {
          await accountStateSessionCreateBefore(session);
          await oauthSessionCreateBefore(session, ctx as never);
          return ssoSessionCreateBefore(session, ctx as never);
        },
      },
    },
  },
  };
}

/**
 * Build a Better Auth instance whose OAuth providers come from the given environment.
 *
 * @param providerEnv The env-shaped map to read provider config from (DB-over-env merged env for a
 *   per-request build; `process.env` for the static instance). Defaults to `process.env`.
 * @returns A Better Auth server instance configured for `providerEnv`'s enabled provider set.
 */
export function buildBetterAuthInstance(
  providerEnv: EnvMap = process.env,
  ssoProviders: ResolvedSsoProviders = NO_SSO_PROVIDERS
) {
  return betterAuth(buildBetterAuthConfig(buildGenericOAuthConfigs(providerEnv), ssoProviders));
}

/** A Better Auth server instance, as returned by {@link buildBetterAuthInstance}. */
export type BetterAuthInstance = ReturnType<typeof buildBetterAuthInstance>;

/**
 * Better Auth server instance — the static, env-derived instance (OLO-10.2, extended through 10.7).
 *
 * Imported by server code that only needs to *read* an existing session (which consults the secret,
 * cookies, and DB session/account tables — never the OAuth provider list), so the env build is correct
 * here. Starting a sign-in goes through {@link betterAuthHandler}, which resolves the DB-over-env
 * provider set per request (OLO-10.8). See `docs/BETTER_AUTH_MIGRATION.md`.
 *
 * Since the OLO-10.14 cutover Better Auth is the only engine, so this instance is constructed at module
 * load and backs every session read (`server-session.ts`) and the `/api/auth/[...all]` route.
 */
export const auth = buildBetterAuthInstance(process.env);

/**
 * Per-request Better Auth instance cache (OLO-10.8).
 *
 * Better Auth freezes the `genericOAuth` config when `betterAuth({...})` is evaluated, so — unlike
 * NextAuth v4, which accepts options per call — a DB provider change only lands if the *instance* is
 * rebuilt. Rebuilding on every `/api/auth/*` request (including the frequent get-session) would add
 * plugin-init latency to each call, so instances are cached by a fingerprint of their provider config
 * ({@link providerConfigSignature}): the resolver's DB read is TTL-cached (OLO-8.5) and the config
 * rarely changes, so the fingerprint is stable and the cached instance is reused; an admin edit shifts
 * the fingerprint and the very next sign-in rebuilds against the new config. Seeded with the static
 * env instance so a deployment with no DB overrides reuses {@link auth} and never rebuilds.
 */
let instanceCache: { signature: string; instance: BetterAuthInstance } = {
  signature: `${providerConfigSignature(buildGenericOAuthConfigs(process.env))}|sso:${NO_SSO_PROVIDERS.fingerprint}`,
  instance: auth,
};

/** A request's Better Auth instance and the routable SSO providers it was built from. */
interface RequestAuth {
  instance: BetterAuthInstance;
  ssoProviders: ResolvedSsoProviders;
}

/**
 * Resolve the Better Auth instance for a single request from the DB-over-env merged provider config
 * (OLO-10.8, the Better Auth counterpart of the NextAuth per-request rebuild OLO-8.6).
 *
 * Resolves the merged env (OLO-8.5, TTL-cached, never throws), builds the provider config from it, and
 * returns a cached instance when the config is unchanged or a freshly built one when an admin edit
 * shifted it. Degrade-to-env, never a login outage: if resolution or construction fails for any reason,
 * the static env-built {@link auth} instance is returned so sign-in keeps working on `.env` config.
 *
 * @param baseEnv Base environment; defaults to `process.env` (injectable for tests).
 * @param now Current epoch ms; defaults to `Date.now()` (injectable for tests).
 * @returns The Better Auth instance whose provider set reflects the current DB-over-env config.
 */
export async function resolveRequestAuthInstance(
  baseEnv: EnvMap = process.env,
  now: number = Date.now()
): Promise<BetterAuthInstance> {
  return (await resolveRequestAuth(baseEnv, now)).instance;
}

/**
 * {@link resolveRequestAuthInstance}, plus the routable SSO providers the instance was built from
 * (EID-1.1 #5011) — the SSO database hooks consult the same set the plugin's `defaultSSO` holds.
 *
 * The cache fingerprint covers both the OAuth provider config and the SSO set (whose fingerprint
 * changes with any provider, domain or secret change), so enabling an IdP or verifying a domain
 * rebuilds the instance on the next sign-in.
 *
 * @param baseEnv Base environment (injectable for tests).
 * @param now Current epoch ms (injectable for tests).
 * @returns The instance and its SSO set; the static env instance with no SSO on any failure.
 */
async function resolveRequestAuth(baseEnv: EnvMap = process.env, now: number = Date.now()): Promise<RequestAuth> {
  try {
    const [mergedEnv, ssoProviders] = await Promise.all([
      resolveProviderEnv(baseEnv, now),
      resolveSsoProviders(baseEnv, now),
    ]);
    const oauthConfigs = buildGenericOAuthConfigs(mergedEnv);
    const signature = `${providerConfigSignature(oauthConfigs)}|sso:${ssoProviders.fingerprint}`;
    // The check-build-assign-return below is a single synchronous block (no `await`), so concurrent
    // requests cannot interleave within it: each resolves its own instance and updates the shared
    // cache last-writer-wins, which is safe because every built instance is valid for its own config.
    if (signature === instanceCache.signature) {
      return { instance: instanceCache.instance, ssoProviders };
    }
    const instance = betterAuth(buildBetterAuthConfig(oauthConfigs, ssoProviders));
    instanceCache = { signature, instance };
    return { instance, ssoProviders };
  } catch (error) {
    // Never let provider resolution break sign-in: fall back to the static env instance.
    console.error(
      '[betterAuth] per-request provider resolution failed; using static env instance',
      error instanceof Error ? error.name : 'unknown'
    );
    return { instance: auth, ssoProviders: NO_SSO_PROVIDERS };
  }
}

/**
 * Better Auth request handler for the `/api/auth/[...all]` catch-all.
 *
 * The instance is resolved per request from the DB-over-env merged config (OLO-10.8), so toggling a
 * provider from the admin settings screen takes effect on the next sign-in without a redeploy.
 * `instance.handler` dispatches on the request method and path internally, so a single function serves
 * every Better Auth endpoint (GET and POST alike). The `/api/auth/[...all]` route delegates to this.
 *
 * The call is wrapped in a per-request redirect-override scope (OLO-10.7): an OAuth provider's
 * `getUserInfo` runs the account-resolution engine and, on any non-admit outcome, publishes the
 * engine's exact redirect path; here we rewrite the Better Auth redirect's `Location` to that path so
 * a rejection lands on the byte-identical `/login?error=<code>` (and onboarding/link) contract
 * (`better-auth-oauth-providers.ts`). For an admitted sign-in no override is set and the response is
 * returned untouched.
 *
 * Apple's callback arrives as a cross-site `form_post` (OLO-9.30): that POST is answered with a
 * same-path `303` GET before Better Auth sees it (`apple-sign-in.ts`), and the GET runs in a scope
 * that carries Apple's first-consent name to its normalizer.
 *
 * @param request The incoming request from the Next.js App Router route.
 * @returns The Better Auth response, with an OAuth redirect retargeted when the engine rejected.
 */
export async function betterAuthHandler(request: Request): Promise<Response> {
  // Sign in with Apple (OLO-9.30) answers with a cross-site form_post; the generic callback serves
  // GET only, so the POST is bridged to a same-path GET before Better Auth sees it.
  const appleRedirect = await appleFormPostRedirect(request);
  if (appleRedirect) return appleRedirect;
  return runWithOauthRedirectOverride(async () => {
    const { instance, ssoProviders } = await resolveRequestAuth();
    // The SSO hooks read this request's routable set (EID-1.1 #5011) from the scope; the Apple
    // normalizer reads the first-consent name the bridged callback carries.
    const response = await runWithSsoRequest(ssoProviders, () =>
      runWithAppleCallbackScope(request, () => instance.handler(toCoreCallback(request)))
    );
    return bindOauthSignupToBrowser(applyOauthRedirectOverride(response), getOauthRedirectOverride());
  });
}
