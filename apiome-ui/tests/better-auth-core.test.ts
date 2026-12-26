/**
 * Wiring tests for the Better Auth core install (OLO-10.2): `lib/auth/auth.ts` (server instance +
 * request handler) and `lib/auth/auth-client.ts` (browser client).
 *
 * `better-auth` ships ESM-only, which ts-jest's CommonJS transform cannot `require`, so the package
 * (and the Postgres pool) are mocked. That is sufficient here: the goal is to prove *our* modules
 * pass the intended configuration to Better Auth — the shared pool, `BETTER_AUTH_SECRET`, the
 * `/api/auth` base path, and the `nextCookies` plugin — not to exercise Better Auth itself.
 */

const mockHandler = jest.fn();
const mockBetterAuth = jest.fn(() => ({ handler: mockHandler }));
const mockNextCookies = jest.fn(() => ({ id: 'next-cookies' }));
const mockGenericOAuth = jest.fn(() => ({ id: 'generic-oauth' }));
// The OLO-10.10 twoFactor plugin factory — stubbed so the instance loads under ts-jest (better-auth
// is ESM-only). The stub echoes the options back so the test can assert issuer + table mapping.
const mockTwoFactor = jest.fn((options: unknown) => ({ id: 'two-factor', options }));
const mockTwoFactorClient = jest.fn(() => ({ id: 'two-factor-client' }));
// The OLO-10.12 customSession plugin factory — echoes the transform fn back so the test can assert it
// is registered with a function. The `augmentBetterAuthUser` transform itself (and its tenant
// derivation) is covered by `better-auth-session-shape.test.ts`, mocked here so importing auth.ts does
// not pull the tenant-derivation deps (next/headers, membership store).
const mockCustomSession = jest.fn((fn: unknown) => ({ id: 'custom-session', fn }));
const mockCustomSessionClient = jest.fn(() => ({ id: 'custom-session-client' }));
// The OLO-10.13 one-time-code sign-in plugin — stubbed so importing auth.ts does not pull the endpoint
// deps (better-auth/api, better-auth/cookies, the DB module). Its behaviour is covered by
// `better-auth-one-time-code-actions.test.ts`.
const mockOneTimeCodePlugin = jest.fn(() => ({ id: 'one-time-code' }));
const mockCreateAuthClient = jest.fn(() => ({
  signIn: jest.fn(),
  signOut: jest.fn(),
  useSession: jest.fn(),
  getSession: jest.fn(),
}));

jest.mock('better-auth', () => ({ betterAuth: mockBetterAuth }));
// The disabled/deleted-account session guard; its own behaviour is in account-state-guard.test.ts.
const mockAccountStateGuard = jest.fn();
jest.mock('@lib/auth/account-state-guard', () => ({
  accountStateSessionCreateBefore: (...args: unknown[]) => mockAccountStateGuard(...args),
}));
jest.mock('better-auth/next-js', () => ({ nextCookies: mockNextCookies }));
jest.mock('better-auth/react', () => ({ createAuthClient: mockCreateAuthClient }));
jest.mock('better-auth/plugins/two-factor', () => ({ twoFactor: mockTwoFactor }));
jest.mock('better-auth/plugins', () => ({ customSession: mockCustomSession }));
jest.mock('@lib/auth/better-auth-session-shape', () => ({ augmentBetterAuthUser: jest.fn() }));
jest.mock('better-auth/client/plugins', () => ({
  twoFactorClient: mockTwoFactorClient,
  customSessionClient: mockCustomSessionClient,
  phoneNumberClient: jest.fn(() => ({ id: 'phone-number-client' })),
}));
// `better-auth/plugins/generic-oauth` is ESM-only and is registered by auth.ts for the OLO-10.7 OAuth
// providers; stub the plugin factory so the instance loads (the provider construction itself is
// covered by `better-auth-oauth-providers.test.ts`).
jest.mock('better-auth/plugins/generic-oauth', () => ({ genericOAuth: mockGenericOAuth }));
jest.mock('@lib/auth/better-auth-one-time-code', () => ({
  oneTimeCodePlugin: mockOneTimeCodePlugin,
  ONE_TIME_CODE_VERIFY_PATH: '/one-time-code/verify',
}));
// `better-auth/api` is ESM-only (ts-jest's CommonJS transform cannot require it). The credential
// wiring (`better-auth-credentials.ts`, transitively imported by auth.ts) calls createAuthMiddleware
// at module load, so stub it to return the handler unchanged and provide a minimal APIError.
jest.mock('better-auth/api', () => ({
  createAuthMiddleware: (handler: unknown) => handler,
  APIError: class APIError extends Error {
    status: string;
    body: unknown;
    constructor(status: string, body?: { message?: string }) {
      super(body?.message);
      this.status = status;
      this.body = body;
    }
  },
}));
// Stub the shared Postgres pool so importing the server instance never opens a real connection.
jest.mock('@lib/db/db', () => ({ query: jest.fn() }));

describe('lib/auth/auth.ts (Better Auth server instance)', () => {
  const originalSecret = process.env.BETTER_AUTH_SECRET;
  const originalBetterAuthUrl = process.env.BETTER_AUTH_URL;
  const originalNodeEnv = process.env.NODE_ENV;
  const originalCookieDomain = process.env.BETTER_AUTH_COOKIE_DOMAIN;
  const originalSendgridKey = process.env.SENDGRID_API_KEY;
  const originalEmailFrom = process.env.EMAIL_FROM;

  beforeEach(() => {
    jest.clearAllMocks();
    jest.resetModules();
    delete process.env.SENDGRID_API_KEY;
    delete process.env.EMAIL_FROM;
  });

  afterEach(() => {
    restoreEnv('BETTER_AUTH_SECRET', originalSecret);
    restoreEnv('BETTER_AUTH_URL', originalBetterAuthUrl);
    restoreEnv('NODE_ENV', originalNodeEnv);
    restoreEnv('BETTER_AUTH_COOKIE_DOMAIN', originalCookieDomain);
    restoreEnv('SENDGRID_API_KEY', originalSendgridKey);
    restoreEnv('EMAIL_FROM', originalEmailFrom);
  });

  function restoreEnv(key: string, value: string | undefined): void {
    if (value === undefined) {
      delete process.env[key];
    } else {
      process.env[key] = value;
    }
  }

  it('constructs Better Auth with the shared pool, BETTER_AUTH_SECRET and /api/auth base path', async () => {
    process.env.BETTER_AUTH_SECRET = 'test-secret';
    process.env.BETTER_AUTH_URL = 'https://app.example.test';

    const { auth } = await import('@lib/auth/auth');

    expect(mockBetterAuth).toHaveBeenCalledTimes(1);
    const config = mockBetterAuth.mock.calls[0][0];
    expect(config.appName).toBe('apiome');
    expect(config.secret).toBe('test-secret');
    expect(config.baseURL).toBe('https://app.example.test');
    expect(config.basePath).toBe('/api/auth');
    // The SSO hooks read through the pool what the plugin just wrote, so no transactions (#8251).
    expect(config.database).toMatchObject({ type: 'postgres', transaction: false });
    // Six plugins: the OLO-10.7 genericOAuth (the four OAuth providers), the OLO-10.10 twoFactor
    // plugin, the OLO-10.13 one-time-code sign-in plugin, the EID-1.1 enterprise SSO plugin, the
    // OLO-10.12 customSession (session shaping), then nextCookies — which must stay LAST so Better Auth
    // can set cookies from Next.js server actions.
    expect(mockGenericOAuth).toHaveBeenCalledTimes(1);
    expect(mockTwoFactor).toHaveBeenCalledTimes(1);
    expect(mockOneTimeCodePlugin).toHaveBeenCalledTimes(1);
    expect(mockCustomSession).toHaveBeenCalledTimes(1);
    expect(mockNextCookies).toHaveBeenCalledTimes(1);
    // Plus the OLO-9.51 phoneNumber plugin (verified numbers for SMS two-factor codes).
    expect(config.plugins).toHaveLength(9);
    // The callback compatibility plugin settles the providers `genericOAuth` adds (#8251).
    expect(config.plugins[1]).toMatchObject({ id: 'apiome-oauth-callback-compat' });
    expect(config.plugins[config.plugins.length - 1]).toEqual({ id: 'next-cookies' });
    // The last-sign-in recorder must follow twoFactor: plugin after-hooks run in array order, and
    // twoFactor clears the new session when it issues a challenge (`last-sign-in.ts`).
    const pluginIds = config.plugins.map((plugin: { id?: string }) => plugin?.id);
    expect(pluginIds.indexOf('apiome-last-sign-in')).toBeGreaterThan(pluginIds.indexOf('two-factor'));
    // Enterprise SSO (EID-1.1 #5011): providers only from `defaultSSO` (none without a service
    // token), the plugin's own model an always-empty view, no user-registered providers, strict SAML.
    const ssoPlugin = config.plugins.find((plugin: { id: string }) => plugin.id === 'sso');
    expect(ssoPlugin.options).toEqual(
      expect.objectContaining({
        defaultSSO: [],
        modelName: 'sso_provider_plugin_stub',
        providersLimit: 0,
        trustEmailVerified: true,
        domainVerification: { enabled: true },
        saml: { requireTimestamps: true, allowIdpInitiated: false, algorithms: { onDeprecated: 'reject' } },
      })
    );
    expect(config.disabledPaths).toEqual(
      expect.arrayContaining(['/sso/register', '/sso/update-provider', '/sso/delete-provider', '/sso/verify-domain'])
    );
    expect(Object.keys(config.databaseHooks).sort()).toEqual(['account', 'session', 'user']);
    // Every new session passes the disabled/deleted-account guard first; a refusal stops it.
    mockAccountStateGuard.mockRejectedValueOnce(new Error('account-disabled'));
    await expect(config.databaseHooks.session.create.before({ userId: 'u-1' }, null)).rejects.toThrow(
      'account-disabled'
    );
    expect(mockAccountStateGuard).toHaveBeenCalledWith({ userId: 'u-1' });
    // Better Auth's own account-linking stays on, reached only after the resolution engine has
    // admitted the sign-in (OLO-10.7).
    expect(config.account.accountLinking.enabled).toBe(true);
    // Better Auth seals the provider tokens it writes to `apiome.account` (#4960) — never plaintext.
    expect(config.account.encryptOAuthTokens).toBe(true);
    // Only providers that prove the address are trusted for Better Auth's own linking (#7823): a
    // link-first or link-only provider's unverified e-mail must hit Better Auth's refusal rule.
    expect([...config.account.accountLinking.trustedProviders].sort()).toEqual([
      'apple',
      'atlassian',
      'auth0',
      'aws',
      'azure',
      'bitbucket',
      'discord',
      'dropbox',
      'github',
      'gitlab',
      'google',
      'huggingface',
      'keycloak',
      'line',
      'linkedin',
      'oidc',
      'okta',
      'patreon',
      'paybin',
      'paypal',
      'polar',
      'salesforce',
      'slack',
      'twitch',
      'vercel',
      'zoom',
    ]);
    for (const slug of ['vk', 'spotify', 'facebook', 'twitter', 'gumroad', 'wechat', 'reddit']) {
      expect(config.account.accountLinking.trustedProviders).not.toContain(slug);
    }
    expect(auth).toBeDefined();
  });

  it('passes the OLO-10.3 session strategy, cookie parity and trusted origins', async () => {
    process.env.BETTER_AUTH_SECRET = 'test-secret';
    process.env.NODE_ENV = 'production';
    process.env.BETTER_AUTH_URL = 'https://main.apiome.dev';
    process.env.BETTER_AUTH_COOKIE_DOMAIN = '.apiome.dev';

    await import('@lib/auth/auth');

    const config = mockBetterAuth.mock.calls[0][0];
    // 30-day DB session with 24h refresh + a short signed cookie cache (design §1).
    expect(config.session).toEqual({
      expiresIn: 60 * 60 * 24 * 30,
      updateAge: 60 * 60 * 24,
      cookieCache: { enabled: true, maxAge: 60 },
    });
    // Cross-subdomain cookie scoping on the shared parent domain, matching the legacy engine.
    expect(config.advanced).toEqual({
      database: { validateSchema: false },
      crossSubDomainCookies: { enabled: true, domain: '.apiome.dev' },
    });
    expect(config.trustedOrigins).toContain('https://*.apiome.dev');
  });

  it('keeps apiome.users as the user model via field mapping (design §2.1)', async () => {
    process.env.BETTER_AUTH_SECRET = 'test-secret';

    await import('@lib/auth/auth');

    const config = mockBetterAuth.mock.calls[0][0];
    expect(config.user).toEqual({
      modelName: 'users',
      fields: {
        emailVerified: 'verified',
        createdAt: 'created_at',
        updatedAt: 'updated_at',
      },
    });
  });

  it('enables credential sign-in with bcrypt hashing/verification (OLO-10.5)', async () => {
    process.env.BETTER_AUTH_SECRET = 'test-secret';

    await import('@lib/auth/auth');

    const config = mockBetterAuth.mock.calls[0][0];
    expect(config.emailAndPassword.enabled).toBe(true);
    // Self-service sign-up stays off (new users flow through apiome's own path), email verification on.
    expect(config.emailAndPassword.disableSignUp).toBe(true);
    expect(config.emailAndPassword.requireEmailVerification).toBe(true);
    // Custom bcrypt hash/verify replaces Better Auth's default scrypt so relocated hashes validate.
    expect(typeof config.emailAndPassword.password.hash).toBe('function');
    expect(typeof config.emailAndPassword.password.verify).toBe('function');
  });

  it('wires the per-account/per-IP credential rate-limit hooks (OLO-10.5)', async () => {
    process.env.BETTER_AUTH_SECRET = 'test-secret';

    await import('@lib/auth/auth');

    const config = mockBetterAuth.mock.calls[0][0];
    expect(typeof config.hooks.before).toBe('function');
    expect(typeof config.hooks.after).toBe('function');
  });

  it('composes the two-factor hooks beside them (TFA-1.1 #5655)', async () => {
    process.env.BETTER_AUTH_SECRET = 'test-secret';

    await import('@lib/auth/auth');
    const config = mockBetterAuth.mock.calls[0][0];

    // Both are path-gated, so a request neither owns passes straight through each.
    const unrelated = { path: '/get-session', context: { newSession: null } };
    await expect(config.hooks.before(unrelated)).resolves.toBeUndefined();
    await expect(config.hooks.after(unrelated)).resolves.toBeUndefined();

    // after: an OAuth callback that issued no session is not challenged.
    await expect(
      config.hooks.after({ path: '/oauth2/callback/github', context: { newSession: null } })
    ).resolves.toBeUndefined();
  });

  it('registers the twoFactor plugin with the app name as issuer and the two_factor table (OLO-10.10)', async () => {
    process.env.BETTER_AUTH_SECRET = 'test-secret';

    await import('@lib/auth/auth');

    // Issuer = the app name (the label an authenticator app shows), table mapped to snake_case
    // `two_factor` (the plugin keeps its native camelCase field names — design §2.5).
    // Without SendGrid, otpOptions is omitted so deployments stay TOTP-only (OLO-9.50).
    expect(mockTwoFactor).toHaveBeenCalledTimes(1);
    // The sign-in policy is stated, not left to the plugin's defaults (OLO-9.14 #5006): a trusted
    // browser skips the second step for 30 days; ten consecutive wrong codes lock it for 15 minutes.
    expect(mockTwoFactor).toHaveBeenCalledWith({
      issuer: 'apiome',
      twoFactorTable: 'two_factor',
      trustDeviceMaxAge: 30 * 24 * 60 * 60,
      // Accounts without a password can manage 2FA (TFA-1.1 #5655); the plugin still demands the
      // password where one exists, and the re-auth hook covers the rest.
      allowPasswordless: true,
      accountLockout: { enabled: true, maxFailedAttempts: 10, durationSeconds: 15 * 60 },
    });

    // The twoFactor plugin sits AFTER genericOAuth and BEFORE nextCookies (which must stay last).
    const config = mockBetterAuth.mock.calls[0][0];
    const twoFactorIndex = config.plugins.findIndex(
      (p: { id?: string }) => p?.id === 'two-factor',
    );
    const nextCookiesIndex = config.plugins.findIndex(
      (p: { id?: string }) => p?.id === 'next-cookies',
    );
    expect(twoFactorIndex).toBeGreaterThanOrEqual(0);
    expect(twoFactorIndex).toBeLessThan(nextCookiesIndex);
  });

  it('registers twoFactor otpOptions.sendOTP when SendGrid is configured (OLO-9.50)', async () => {
    process.env.BETTER_AUTH_SECRET = 'test-secret';
    process.env.SENDGRID_API_KEY = 'sg-test-key';
    process.env.EMAIL_FROM = 'noreply@example.com';

    await import('@lib/auth/auth');

    expect(mockTwoFactor).toHaveBeenCalledTimes(1);
    const opts = mockTwoFactor.mock.calls[0][0] as {
      issuer: string;
      twoFactorTable: string;
      otpOptions?: { sendOTP?: unknown };
    };
    expect(opts.issuer).toBe('apiome');
    expect(opts.twoFactorTable).toBe('two_factor');
    expect(typeof opts.otpOptions?.sendOTP).toBe('function');
  });

  it('registers otpOptions.sendOTP when only Twilio is configured (OLO-9.51)', async () => {
    process.env.BETTER_AUTH_SECRET = 'test-secret';
    delete process.env.SENDGRID_API_KEY;
    delete process.env.EMAIL_FROM;
    process.env.TWILIO_ACCOUNT_SID = 'AC1';
    process.env.TWILIO_AUTH_TOKEN = 'token';
    process.env.TWILIO_FROM_NUMBER = '+15005550006';
    try {
      await import('@lib/auth/auth');
      const opts = mockTwoFactor.mock.calls[0][0] as { otpOptions?: { sendOTP?: unknown } };
      expect(typeof opts.otpOptions?.sendOTP).toBe('function');
    } finally {
      delete process.env.TWILIO_ACCOUNT_SID;
      delete process.env.TWILIO_AUTH_TOKEN;
      delete process.env.TWILIO_FROM_NUMBER;
    }
  });

  it('registers the phoneNumber plugin locked to own-account verification (OLO-9.51)', async () => {
    process.env.BETTER_AUTH_SECRET = 'test-secret';

    await import('@lib/auth/auth');

    const config = mockBetterAuth.mock.calls[0][0];
    const plugin = config.plugins.find((p: { id?: string }) => p?.id === 'phone-number');
    expect(plugin).toBeDefined();
    expect(plugin.options.allowedAttempts).toBe(3);
    expect(plugin.options.phoneNumberValidator('+14155550123')).toBe(true);
    expect(plugin.options.phoneNumberValidator('4155550123')).toBe(false);
    expect(typeof plugin.options.sendOTP).toBe('function');
    expect(typeof plugin.options.callbackOnVerification).toBe('function');
    // No sign-in or password reset by phone, and no sign-up on verification.
    expect(plugin.options.signUpOnVerification).toBeUndefined();
    expect(config.disabledPaths).toEqual(
      expect.arrayContaining([
        '/sign-in/phone-number',
        '/phone-number/request-password-reset',
        '/phone-number/reset-password',
      ])
    );
  });

  it('registers the one-time-code sign-in plugin before nextCookies (OLO-10.13)', async () => {
    process.env.BETTER_AUTH_SECRET = 'test-secret';

    await import('@lib/auth/auth');

    // The plugin's session-establishing endpoint must run before nextCookies so the session cookie it
    // sets is forwarded from the Next.js server action that redeems the one-time code.
    expect(mockOneTimeCodePlugin).toHaveBeenCalledTimes(1);
    const config = mockBetterAuth.mock.calls[0][0];
    const oneTimeCodeIndex = config.plugins.findIndex(
      (p: { id?: string }) => p?.id === 'one-time-code',
    );
    const nextCookiesIndex = config.plugins.findIndex(
      (p: { id?: string }) => p?.id === 'next-cookies',
    );
    expect(oneTimeCodeIndex).toBeGreaterThanOrEqual(0);
    expect(oneTimeCodeIndex).toBeLessThan(nextCookiesIndex);
  });

  it('registers the customSession plugin with a transform function, before nextCookies (OLO-10.12)', async () => {
    process.env.BETTER_AUTH_SECRET = 'test-secret';

    await import('@lib/auth/auth');

    // customSession shapes every session read into the app contract (user_id + current_tenant_id).
    expect(mockCustomSession).toHaveBeenCalledTimes(1);
    expect(typeof mockCustomSession.mock.calls[0][0]).toBe('function');

    // It sits AFTER twoFactor and BEFORE nextCookies (which must stay last).
    const config = mockBetterAuth.mock.calls[0][0];
    const customSessionIndex = config.plugins.findIndex(
      (p: { id?: string }) => p?.id === 'custom-session',
    );
    const twoFactorIndex = config.plugins.findIndex((p: { id?: string }) => p?.id === 'two-factor');
    const nextCookiesIndex = config.plugins.findIndex(
      (p: { id?: string }) => p?.id === 'next-cookies',
    );
    expect(customSessionIndex).toBeGreaterThan(twoFactorIndex);
    expect(customSessionIndex).toBeLessThan(nextCookiesIndex);
  });

  it('leaves baseURL undefined when BETTER_AUTH_URL is unset', async () => {
    process.env.BETTER_AUTH_SECRET = 'test-secret';
    delete process.env.BETTER_AUTH_URL;

    await import('@lib/auth/auth');

    expect(mockBetterAuth.mock.calls[0][0].baseURL).toBeUndefined();
  });

  it('betterAuthHandler delegates the request to auth.handler', async () => {
    mockHandler.mockResolvedValue('handled');
    const { betterAuthHandler } = await import('@lib/auth/auth');
    const request = { url: 'https://app.example.test/api/auth/get-session' } as unknown as Request;

    const result = await betterAuthHandler(request);

    expect(mockHandler).toHaveBeenCalledWith(request);
    expect(result).toBe('handled');
  });
});

describe('lib/auth/auth-client.ts (Better Auth browser client)', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    jest.resetModules();
  });

  it('creates the client on the /api/auth base path with the twoFactor, customSession, phoneNumber & SSO client plugins', async () => {
    const { authClient } = await import('@lib/auth/auth-client');

    // Base path unchanged; the client mirrors the server plugins: twoFactorClient (OLO-10.10),
    // customSessionClient (OLO-10.12, so useSession() typing carries user_id/current_tenant_id).
    // Provider sign-in is the built-in signIn.social since Better Auth 1.7 (#8251).
    expect(mockCreateAuthClient).toHaveBeenCalledWith({
      basePath: '/api/auth',
      plugins: [
        { id: 'two-factor-client' },
        { id: 'custom-session-client' },
        { id: 'phone-number-client' },
        { id: 'sso-client' },
      ],
    });
    expect(mockTwoFactorClient).toHaveBeenCalledTimes(1);
    expect(mockTwoFactorClient).toHaveBeenCalledWith(
      expect.objectContaining({ onTwoFactorRedirect: expect.any(Function) })
    );
    expect(mockCustomSessionClient).toHaveBeenCalledTimes(1);
    expect(authClient).toBeDefined();
    expect(authClient.signIn).toBeDefined();
  });
});
