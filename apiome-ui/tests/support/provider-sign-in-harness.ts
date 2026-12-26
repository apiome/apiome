/**
 * Provider sign-in through the real Better Auth handler (#8251).
 *
 * `better-auth` is ESM-only, so the Jest suites mock it and cannot see it change underneath them.
 * `tests/provider-sign-in-real-handler.test.ts` bundles this file with esbuild and runs it in Node:
 * the installed Better Auth, the app's provider configs and hooks, an in-memory database and a local
 * identity provider that signs its ID tokens. It prints what happened as one line of JSON.
 *
 * `COMPAT=off` leaves out `oauthCallbackCompatPlugin` and `betterAuthDatabase`, to see what they are for.
 */
import { createServer, type IncomingMessage } from 'node:http';
import type { AddressInfo } from 'node:net';
import { betterAuth } from 'better-auth';
import { memoryAdapter } from 'better-auth/adapters/memory';
import { createAuthMiddleware } from 'better-auth/api';
import { genericOAuth } from 'better-auth/plugins/generic-oauth';
import { twoFactor } from 'better-auth/plugins/two-factor';
import { sso } from '@better-auth/sso';
import { SignJWT, exportJWK, generateKeyPair } from 'jose';
import type { ResolutionStore, ResolutionUser } from '../../lib/auth/account-resolution';
import {
  applyOauthRedirectOverride,
  buildGenericOAuthConfig,
  runWithOauthRedirectOverride,
} from '../../lib/auth/better-auth-oauth-providers';
import { betterAuthDatabase } from '../../lib/auth/better-auth-database';
import { oauthCallbackCompatPlugin, toCoreCallback } from '../../lib/auth/oauth-callback-compat';
import { oauthSessionCreateBefore } from '../../lib/auth/oauth-session-guard';
import { buildDefaultSsoEntries, type ResolvedSsoProviders } from '../../lib/auth/sso-provider-resolver';
import {
  runWithSsoRequest,
  ssoAccountCreateBefore,
  ssoSessionCreateBefore,
  ssoUserCreateBefore,
  verifyProviderIdToken,
  type SsoResolutionDeps,
} from '../../lib/auth/sso-resolution';
import { oauthTwoFactorChallengeHandler } from '../../lib/auth/two-factor-oauth-challenge';

const APP = 'http://app.example.test';
const { publicKey, privateKey } = await generateKeyPair('RS256');

/** The address the identity provider was last asked to exchange a code for. */
let exchangedRedirectUri: string | null = null;
/** The ID token the next code exchange returns. */
let nextIdToken = '';

async function readBody(request: IncomingMessage): Promise<string> {
  let body = '';
  for await (const chunk of request) body += chunk;
  return body;
}

const idp = createServer(async (request, response) => {
  const base = `http://127.0.0.1:${(idp.address() as AddressInfo).port}`;
  const path = request.url ?? '';
  const json = (value: unknown) => {
    response.setHeader('content-type', 'application/json');
    response.end(JSON.stringify(value));
  };
  if (path.endsWith('/.well-known/openid-configuration')) {
    // Microsoft publishes a template as the issuer of its multi-tenant endpoint.
    const issuer = path.startsWith('/common/') ? `${base}/{tenantid}/v2.0` : base;
    json({
      issuer,
      authorization_endpoint: `${base}/authorize`,
      token_endpoint: `${base}/token`,
      jwks_uri: `${base}/jwks`,
      id_token_signing_alg_values_supported: ['RS256'],
    });
  } else if (path === '/jwks') {
    json({ keys: [{ ...(await exportJWK(publicKey)), alg: 'RS256', use: 'sig' }] });
  } else if (path === '/token') {
    exchangedRedirectUri = new URLSearchParams(await readBody(request)).get('redirect_uri');
    json({ access_token: 'access', id_token: nextIdToken, token_type: 'Bearer', expires_in: 3600 });
  } else {
    response.statusCode = 404;
    response.end();
  }
});
await new Promise<void>((resolve) => idp.listen(0, '127.0.0.1', resolve));
const IDP = `http://127.0.0.1:${(idp.address() as AddressInfo).port}`;

const env = {
  GOOGLE_CLIENT_ID: 'client',
  GOOGLE_CLIENT_SECRET: 'secret',
  GOOGLE_ISSUER: IDP,
  AZURE_AD_CLIENT_ID: 'client',
  AZURE_AD_CLIENT_SECRET: 'secret',
  AZURE_AD_AUTHORITY_BASE_URL: IDP,
  AZURE_AD_TENANT: 'common',
};

/** Sign an ID token the identity provider would issue. */
function idToken(claims: Record<string, unknown>): Promise<string> {
  return new SignJWT(claims)
    .setProtectedHeader({ alg: 'RS256' })
    .setIssuer(IDP)
    .setAudience('client')
    .setIssuedAt()
    .setExpirationTime('5m')
    .sign(privateKey);
}

/** Build an app whose one user is bound to `accountId` at `provider`. */
function makeApp(provider: 'google' | 'azure', accountId: string, twoFactorEnabled: boolean) {
  const now = new Date();
  const user: ResolutionUser = { id: 'ada', enabled: true, verified: true, email: 'ada@example.com', name: 'Ada' };
  const db: Record<string, Record<string, unknown>[]> = {
    user: [{ ...user, emailVerified: true, twoFactorEnabled, createdAt: now, updatedAt: now }],
    session: [],
    account: [],
    verification: [],
    twoFactor: [],
  };
  const store: ResolutionStore = {
    getIdentity: async (_provider, id) => ({ found: id === accountId, userId: id === accountId ? 'ada' : null }),
    getUserById: async (id) => (id === 'ada' ? user : null),
    getUserByEmail: async () => null,
    linkIdentity: async () => ({ success: false }),
    recordIdentityLogin: async () => {},
    recordUserLogin: async () => {},
    createPendingSignup: async () => ({ id: 'pending' }),
    syncSignInAccount: async (userId, providerId, id) => {
      if (!db.account.length) {
        db.account.push({ id: 'row', userId, providerId, accountId: id, createdAt: now, updatedAt: now });
      }
      return true;
    },
  };
  const config = buildGenericOAuthConfig(provider, env, { store, resolveLinkToUserId: async () => null })!;
  const auth = betterAuth({
    baseURL: APP,
    secret: 'a-secret-that-is-long-enough-for-better-auth',
    database: memoryAdapter(db),
    rateLimit: { enabled: false },
    plugins: [
      genericOAuth({ config: [config] }),
      ...(process.env.COMPAT === 'off' ? [] : [oauthCallbackCompatPlugin([provider])]),
      twoFactor(),
    ],
    hooks: { after: createAuthMiddleware(async (ctx) => oauthTwoFactorChallengeHandler(ctx)) },
    databaseHooks: {
      session: { create: { before: async (session, ctx) => oauthSessionCreateBefore(session, ctx as never) } },
    },
  });
  const handle = (request: Request) =>
    runWithOauthRedirectOverride(async () =>
      applyOauthRedirectOverride(await auth.handler(toCoreCallback(request)))
    );
  return { db, handle };
}

const post = (path: string, body: unknown) =>
  new Request(`${APP}/api/auth${path}`, {
    method: 'POST',
    headers: { 'content-type': 'application/json', origin: APP },
    body: JSON.stringify(body),
  });

/** Sign in at `provider` and come back on `callbackPrefix`. */
async function redirectSignIn(
  provider: 'google' | 'azure',
  claims: Record<string, unknown>,
  accountId: string,
  twoFactorEnabled: boolean,
  callbackPrefix: string
) {
  const { db, handle } = makeApp(provider, accountId, twoFactorEnabled);
  nextIdToken = await idToken(claims);
  exchangedRedirectUri = null;
  const started = await handle(post('/sign-in/social', { provider, callbackURL: '/ade' }));
  const { url } = (await started.json()) as { url: string };
  const authorize = new URL(url);
  const cookie = started.headers.getSetCookie().map((value) => value.split(';')[0]).join('; ');
  const back = new URL(`${APP}/api/auth${callbackPrefix}${provider}`);
  back.searchParams.set('code', 'code');
  back.searchParams.set('state', authorize.searchParams.get('state') ?? '');
  const finished = await handle(new Request(back, { headers: { cookie } }));
  return {
    sentRedirectUri: authorize.searchParams.get('redirect_uri'),
    exchangedRedirectUri,
    location: finished.headers.get('location'),
    sessions: db.session.length,
    accounts: db.account.map((row) => row.accountId),
  };
}

/**
 * A first enterprise sign-in, with the SSO plugin as `auth.ts` sets it up.
 *
 * The app's hooks read `db` itself, as they read Postgres through the pool: rows of a transaction
 * that is still open are not there. The memory adapter isolates its transactions the same way.
 */
async function ssoFirstSignIn() {
  const db: Record<string, Record<string, unknown>[]> = {
    user: [],
    session: [],
    account: [],
    verification: [],
    sso_provider_plugin_stub: [],
  };
  const resolved: ResolvedSsoProviders = {
    fingerprint: 'one',
    providers: [
      {
        id: 'provider',
        slug: 'acme',
        pluginProviderId: 'sso-acme',
        identityKind: 'sso:acme',
        protocol: 'oidc',
        displayName: 'Acme',
        issuer: IDP,
        tenantId: 'tenant',
        domains: ['example.com'],
        oidcConfig: {
          client_id: 'client',
          authorization_endpoint: `${IDP}/authorize`,
          token_endpoint: `${IDP}/token`,
          jwks_uri: `${IDP}/jwks`,
        },
        samlConfig: null,
        clientSecret: 'secret',
        spPrivateKey: null,
      },
    ],
  };
  const events: string[] = [];
  const deps: SsoResolutionDeps = {
    store: {
      getIdentity: async () => ({ found: false, userId: null }),
      getUserById: async (id) => {
        const row = db.user.find((candidate) => candidate.id === id);
        return row ? { id, enabled: true, verified: true, email: String(row.email), name: String(row.name) } : null;
      },
      getUserByEmail: async (email) => {
        const row = db.user.find((candidate) => candidate.email === email);
        return row ? { id: String(row.id), enabled: true, verified: true, email, name: String(row.name) } : null;
      },
      linkIdentity: async () => ({ success: true }),
      recordIdentityLogin: async () => {},
      recordUserLogin: async () => {},
      createPendingSignup: async () => ({ id: 'pending' }),
    },
    verifyIdToken: verifyProviderIdToken,
    discardNewUser: async (id) => {
      db.user = db.user.filter((row) => row.id !== id);
    },
    accountIdFor: async (userId) => (db.account.find((row) => row.userId === userId)?.accountId as string) ?? null,
    recordEvent: async (event) => void events.push(event.error_code ?? `${event.event_type}:${event.outcome}`),
    adoptNewUser: async (id) => {
      const row = db.user.find((candidate) => candidate.id === id);
      if (row) row.password = '';
    },
    provisionMember: async () => ({ outcome: 'provisioned', tenantName: 'Acme' }) as never,
    hasMembership: async () => true,
  };
  // Give the adapter the transactions `auth.ts` gives Better Auth: none, unless the option allows them.
  const transactions = process.env.COMPAT === 'off' || betterAuthDatabase({} as never).transaction;
  const auth = betterAuth({
    baseURL: APP,
    secret: 'a-secret-that-is-long-enough-for-better-auth',
    database: (options: never) => {
      const adapter = memoryAdapter(db)(options);
      return transactions ? adapter : { ...adapter, transaction: (run) => run(adapter) };
    },
    rateLimit: { enabled: false },
    // The identity provider here is on the loopback address, which the plugin otherwise refuses.
    trustedOrigins: [APP, IDP],
    user: { additionalFields: { password: { type: 'string', required: false } } },
    plugins: [
      sso({
        defaultSSO: buildDefaultSsoEntries(resolved, `${APP}/api/auth`) as never,
        modelName: 'sso_provider_plugin_stub',
        providersLimit: 0,
        trustEmailVerified: true,
        domainVerification: { enabled: true },
        organizationProvisioning: { disabled: true },
      }),
    ],
    databaseHooks: {
      user: { create: { before: async (user, ctx) => ssoUserCreateBefore(user, ctx as never, deps) as never } },
      account: { create: { before: async (account, ctx) => ssoAccountCreateBefore(account, ctx as never, deps) } },
      session: { create: { before: async (session, ctx) => ssoSessionCreateBefore(session, ctx as never, deps) } },
    },
  });
  const handle = (request: Request) =>
    runWithOauthRedirectOverride(async () =>
      applyOauthRedirectOverride(await runWithSsoRequest(resolved, () => auth.handler(request)))
    );
  nextIdToken = await idToken({ sub: 'sso-ada', email: 'ada@example.com', email_verified: true, name: 'Ada' });
  exchangedRedirectUri = null;
  const started = await handle(post('/sign-in/sso', { email: 'ada@example.com', callbackURL: '/ade' }));
  const { url } = (await started.json()) as { url: string };
  const cookie = started.headers.getSetCookie().map((value) => value.split(';')[0]).join('; ');
  const back = new URL(`${APP}/api/auth/sso/callback/sso-acme`);
  back.searchParams.set('code', 'code');
  back.searchParams.set('state', new URL(url).searchParams.get('state') ?? '');
  const finished = await handle(new Request(back, { headers: { cookie } }));
  return {
    exchangedRedirectUri,
    location: finished.headers.get('location'),
    sessions: db.session.length,
    accounts: db.account.map((row) => row.accountId),
    passwords: db.user.map((row) => row.password),
    events,
  };
}

/** Whether Better Auth opens a transaction on the app's pool for work it groups in one. */
async function opensTransaction(): Promise<boolean> {
  const statements: string[] = [];
  const client = {
    query: async (sql: string | { text: string }) => {
      statements.push(typeof sql === 'string' ? sql : sql.text);
      return { rows: [], rowCount: 0, command: 'SELECT' };
    },
    release: () => {},
  };
  const pool = { connect: async () => client, end: async () => {} };
  const auth = betterAuth({
    baseURL: APP,
    secret: 'a-secret-that-is-long-enough-for-better-auth',
    database: (process.env.COMPAT === 'off' ? pool : betterAuthDatabase(pool as never)) as never,
  });
  const { adapter } = await auth.$context;
  await adapter.transaction((inside) => inside.findOne({ model: 'user', where: [{ field: 'id', value: 'ada' }] }));
  return statements.includes('begin');
}

const google = { sub: 'google-ada', email: 'ada@example.com', email_verified: true, name: 'Ada' };
const azure = { sub: 'pairwise-sub', oid: 'directory-oid', tid: 'tenant', email: 'ada@example.com', name: 'Ada' };

const direct = makeApp('google', 'google-ada', true);
const directResponse = await direct.handle(
  post('/sign-in/social', { provider: 'google', idToken: { token: await idToken(google) } })
);

const report = {
  google: await redirectSignIn('google', google, 'google-ada', false, '/oauth2/callback/'),
  azure: await redirectSignIn('azure', azure, 'directory-oid', false, '/oauth2/callback/'),
  twoFactorRegistered: await redirectSignIn('google', google, 'google-ada', true, '/oauth2/callback/'),
  twoFactorCore: await redirectSignIn('google', google, 'google-ada', true, '/callback/'),
  ssoFirstSignIn: await ssoFirstSignIn(),
  opensTransaction: await opensTransaction(),
  directIdToken: { status: directResponse.status, sessions: direct.db.session.length },
};
idp.close();
console.log(`REPORT ${JSON.stringify(report)}`);
process.exit(0);
