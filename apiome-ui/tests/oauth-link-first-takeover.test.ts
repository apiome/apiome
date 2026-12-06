/**
 * @jest-environment node
 *
 * Account takeover through link-first providers (RCU-19, #7823).
 *
 * The attack: attacker X links a Spotify account whose unverified e-mail is the victim's address,
 * then signs in with Spotify. The engine admits the identity bound to X, but `getUserInfo` handed
 * Better Auth the *provider's* e-mail; Better Auth found no `account` row for the identity, looked
 * the user up by that e-mail, found the victim, linked the identity to the victim and signed the
 * attacker in as the victim.
 *
 * These tests hold the fix at each layer:
 *
 *   1. `getUserInfo` hands Better Auth the engine-resolved user's own e-mail, syncs that user's
 *      `account` row first, and records the user on the request scope;
 *   2. the OAuth session guard refuses a callback session for anyone but that user;
 *   3. the `account` row helpers write, repair and delete the row the way the binding says.
 */

// `better-auth/api` is ESM-only; stub the middleware factory and provide a minimal APIError.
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
// The default production store imports the db layer; every test injects its own store.
jest.mock('../lib/auth/resolution-store', () => ({ resolutionStore: {} }));
jest.mock('../lib/auth/oauth-link-intent', () => ({
  checkLinkingIntent: async () => null,
  resolveSessionLinkTarget: async () => null,
}));
// The shared pool: the `account` row helpers run against this mock.
jest.mock('../lib/db/db', () => ({ query: jest.fn(), connect: jest.fn() }));

import { describe, test, expect, beforeEach } from '@jest/globals';

import {
  AUTH_ERROR_CODES,
  type ResolutionStore,
  type ResolutionUser,
} from '../lib/auth/account-resolution';
import {
  getOauthRedirectOverride,
  getOauthResolvedUserId,
  makeOAuthGetUserInfo,
  runWithOauthRedirectOverride,
  setOauthResolvedUserId,
  type FetchLike,
} from '../lib/auth/better-auth-oauth-providers';
import { isProviderCallbackPath, oauthSessionCreateBefore } from '../lib/auth/oauth-session-guard';
import { deleteProviderAccountRow, syncProviderAccountRow } from '../lib/db/provider-account';

/* ── Fixtures ──────────────────────────────────────────────────────────────────────────────── */

const ENV = { SPOTIFY_CLIENT_ID: 'spotify-id', SPOTIFY_CLIENT_SECRET: 'spotify-secret' };

/** The attacker: the account the Spotify identity is legitimately bound to. */
const ATTACKER: ResolutionUser = {
  id: 'user-attacker',
  enabled: true,
  verified: true,
  email: 'attacker@evil.example',
  name: 'Mallory',
};

/** The victim: holds the address the attacker's Spotify account claims (unverified). */
const VICTIM: ResolutionUser = {
  id: 'user-victim',
  enabled: true,
  verified: true,
  email: 'victim@corp.example',
  name: 'Victim',
};

/** Spotify `/v1/me` for the attacker's Spotify account, claiming the victim's address. */
const SPOTIFY_ME = { id: 'spotify-mallory', display_name: 'Mallory', email: 'victim@corp.example' };

/** Serve `body` from Spotify's `/v1/me`. */
const spotifyFetch =
  (body: unknown): FetchLike =>
  async (url) =>
    url === 'https://api.spotify.com/v1/me'
      ? { ok: true, json: async () => body }
      : { ok: false, json: async () => null };

/**
 * A store where the Spotify identity is bound to `boundUser`, and every user is findable by id
 * and e-mail.
 *
 * @param boundUser The user the identity is bound to.
 * @param sync What `syncSignInAccount` answers (undefined leaves the method out).
 * @returns The store and the account-row syncs it was asked for.
 */
function makeStore(boundUser: ResolutionUser, sync: boolean | undefined = true) {
  const users = [boundUser, ATTACKER, VICTIM];
  const syncs: Array<[string, string, string]> = [];
  const store: ResolutionStore = {
    async getIdentity() {
      return { found: true, userId: boundUser.id };
    },
    async getUserById(id) {
      return users.find((user) => user.id === id) ?? null;
    },
    async getUserByEmail(email) {
      return users.find((user) => user.email === email) ?? null;
    },
    async linkIdentity() {
      return { success: true };
    },
    async recordIdentityLogin() {},
    async recordUserLogin() {},
    async createPendingSignup() {
      return { id: 'pending' };
    },
  };
  if (sync !== undefined) {
    store.syncSignInAccount = async (userId, provider, providerUserId) => {
      syncs.push([userId, provider, providerUserId]);
      return sync;
    };
  }
  return { store, syncs };
}

/**
 * Run Spotify's `getUserInfo` inside a request scope.
 *
 * @returns The user info, the published redirect and the admitted user recorded on the scope.
 */
async function signInWithSpotify(store: ResolutionStore, me: unknown = SPOTIFY_ME) {
  return runWithOauthRedirectOverride(async () => {
    const result = await makeOAuthGetUserInfo('spotify', {
      store,
      env: ENV,
      fetchImpl: spotifyFetch(me),
      resolveLinkToUserId: async () => null,
    })({ accessToken: 'tok' } as never);
    return {
      result,
      override: getOauthRedirectOverride(),
      resolvedUserId: getOauthResolvedUserId(),
    };
  });
}

/* ── 1. getUserInfo hands Better Auth the engine's user ────────────────────────────────────── */

describe('getUserInfo on a link-first provider (#7823)', () => {
  test("returns the bound user's own e-mail, never the provider's (the takeover regression)", async () => {
    const { store } = makeStore(ATTACKER);

    const { result, override } = await signInWithSpotify(store);

    expect(override).toBeNull();
    // Before the fix this was `victim@corp.example`, which Better Auth looked up and signed in.
    expect(result?.email).toBe(ATTACKER.email);
    expect(result?.email).not.toBe(VICTIM.email);
    expect(result?.id).toBe('spotify-mallory');
  });

  test("syncs the identity's account row to the bound user before admitting", async () => {
    const { store, syncs } = makeStore(ATTACKER);

    await signInWithSpotify(store);

    expect(syncs).toEqual([[ATTACKER.id, 'spotify', 'spotify-mallory']]);
  });

  test('records the admitted user on the request scope for the session guard', async () => {
    const { store } = makeStore(ATTACKER);

    const { resolvedUserId } = await signInWithSpotify(store);

    expect(resolvedUserId).toBe(ATTACKER.id);
  });

  test('a provider e-mail that matches nobody still signs in the bound user (no register branch)', async () => {
    const { store } = makeStore(ATTACKER);

    const { result } = await signInWithSpotify(store, { ...SPOTIFY_ME, email: 'nobody@else.example' });

    expect(result?.email).toBe(ATTACKER.email);
  });

  test('refuses when the account row cannot be synced to the bound user', async () => {
    const { store } = makeStore(ATTACKER, false);

    const { result, override, resolvedUserId } = await signInWithSpotify(store);

    expect(result).toBeNull();
    expect(override).toBe(`/login?error=${AUTH_ERROR_CODES.SIGN_IN_FAILED}`);
    expect(resolvedUserId).toBeNull();
  });

  test('refuses when the bound user has no e-mail to hand Better Auth', async () => {
    const { store } = makeStore({ ...ATTACKER, email: null });

    const { result, override } = await signInWithSpotify(store);

    expect(result).toBeNull();
    expect(override).toBe(`/login?error=${AUTH_ERROR_CODES.SIGN_IN_FAILED}`);
  });

  test('a store without the sync method still hands over the bound user (older doubles)', async () => {
    const { store } = makeStore(ATTACKER, undefined);

    const { result } = await signInWithSpotify(store);

    expect(result?.email).toBe(ATTACKER.email);
  });
});

/* ── 2. The OAuth session guard ────────────────────────────────────────────────────────────── */

describe('oauthSessionCreateBefore (#7823)', () => {
  const CALLBACK = { path: '/oauth2/callback/spotify' };

  test('refuses a callback session for a user the engine did not admit', async () => {
    await runWithOauthRedirectOverride(async () => {
      setOauthResolvedUserId(ATTACKER.id);
      await expect(oauthSessionCreateBefore({ userId: VICTIM.id }, CALLBACK)).rejects.toMatchObject({
        status: 'FORBIDDEN',
      });
      expect(getOauthRedirectOverride()).toBe(`/login?error=${AUTH_ERROR_CODES.SIGN_IN_FAILED}`);
    });
  });

  test('admits the session of the user the engine admitted', async () => {
    await runWithOauthRedirectOverride(async () => {
      setOauthResolvedUserId(ATTACKER.id);
      await expect(oauthSessionCreateBefore({ userId: ATTACKER.id }, CALLBACK)).resolves.toBeUndefined();
      expect(getOauthRedirectOverride()).toBeNull();
    });
  });

  test('refuses a callback session when the engine admitted no one (fail closed)', async () => {
    await runWithOauthRedirectOverride(async () => {
      await expect(oauthSessionCreateBefore({ userId: ATTACKER.id }, CALLBACK)).rejects.toMatchObject({
        status: 'FORBIDDEN',
      });
    });
    // Outside any request scope too.
    await expect(oauthSessionCreateBefore({ userId: ATTACKER.id }, CALLBACK)).rejects.toBeTruthy();
  });

  test('refuses a callback session with no user id', async () => {
    await expect(oauthSessionCreateBefore({}, CALLBACK, ATTACKER.id)).rejects.toBeTruthy();
  });

  test.each([
    ['a password sign-in', { path: '/sign-in/email' }],
    ['a one-time code', { path: '/one-time-code/verify' }],
    ['a two-factor verify', { path: '/two-factor/verify-totp' }],
    ['an SSO callback (its own hooks check it)', { path: '/sso/callback/acme' }],
    ['no context', null],
  ])('leaves %s alone', async (_label, ctx) => {
    await expect(oauthSessionCreateBefore({ userId: VICTIM.id }, ctx, null)).resolves.toBeUndefined();
  });

  test('isProviderCallbackPath recognises generic-OAuth and social callbacks only', () => {
    expect(isProviderCallbackPath('/oauth2/callback/spotify')).toBe(true);
    expect(isProviderCallbackPath('/callback/github')).toBe(true);
    expect(isProviderCallbackPath('/sso/callback/acme')).toBe(false);
    expect(isProviderCallbackPath(undefined)).toBe(false);
  });
});

/* ── 3. The account-row helpers ────────────────────────────────────────────────────────────── */

describe('syncProviderAccountRow / deleteProviderAccountRow (#7823)', () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const pool = require('../lib/db/db') as { query: jest.Mock };

  beforeEach(() => {
    pool.query.mockReset();
  });

  test('removes stale rows for the identity or the user, then writes the row for the bound user', async () => {
    pool.query
      .mockResolvedValueOnce({ rowCount: 1, rows: [] })
      .mockResolvedValueOnce({ rowCount: 1, rows: [{ userId: ATTACKER.id }] });

    await expect(syncProviderAccountRow(ATTACKER.id, 'spotify', 'spotify-mallory')).resolves.toBe(true);

    const [deleteSql, deleteParams] = pool.query.mock.calls[0];
    expect(deleteSql).toMatch(/DELETE FROM apiome\.account/);
    expect(deleteSql).toMatch(/"accountId" = \$2 AND "userId" <> \$3/);
    expect(deleteSql).toMatch(/"userId" = \$3 AND "accountId" <> \$2/);
    expect(deleteParams).toEqual(['spotify', 'spotify-mallory', ATTACKER.id]);
    const [insertSql, insertParams] = pool.query.mock.calls[1];
    expect(insertSql).toMatch(/INSERT INTO apiome\.account/);
    // An existing row is only kept when it already belongs to this user.
    expect(insertSql).toMatch(/WHERE apiome\.account\."userId" = EXCLUDED\."userId"/);
    expect(insertParams.slice(1)).toEqual([ATTACKER.id, 'spotify-mallory', 'spotify']);
  });

  test('reports false when a concurrent write left the row with another user', async () => {
    pool.query.mockResolvedValueOnce({ rowCount: 0, rows: [] }).mockResolvedValueOnce({ rowCount: 0, rows: [] });

    await expect(syncProviderAccountRow(ATTACKER.id, 'spotify', 'spotify-mallory')).resolves.toBe(false);
  });

  test('reports false, never throws, on a database error', async () => {
    const error = jest.spyOn(console, 'error').mockImplementation(() => undefined);
    pool.query.mockRejectedValueOnce(new Error('down'));

    await expect(syncProviderAccountRow(ATTACKER.id, 'spotify', 'spotify-mallory')).resolves.toBe(false);
    error.mockRestore();
  });

  test.each([
    ['the credential row', 'credential'],
    ['an SSO identity kind', 'sso:acme'],
    ['an unshipped provider', 'kakao'],
    ['an unknown slug', 'nope'],
  ])('never writes %s', async (_label, provider) => {
    await expect(syncProviderAccountRow(ATTACKER.id, provider, 'acct')).resolves.toBe(false);
    expect(pool.query).not.toHaveBeenCalled();
  });

  test('refuses a missing user or account id without querying', async () => {
    await expect(syncProviderAccountRow('', 'spotify', 'acct')).resolves.toBe(false);
    await expect(syncProviderAccountRow(ATTACKER.id, 'spotify', '')).resolves.toBe(false);
    expect(pool.query).not.toHaveBeenCalled();
  });

  test("deletes only the unlinked identity's row of that user, on the given client", async () => {
    const client = { query: jest.fn(async () => ({ rowCount: 1, rows: [] })) };

    await deleteProviderAccountRow(client, ATTACKER.id, 'spotify', 'spotify-mallory');

    expect(client.query).toHaveBeenCalledWith(
      'DELETE FROM apiome.account WHERE "providerId" = $1 AND "accountId" = $2 AND "userId" = $3',
      ['spotify', 'spotify-mallory', ATTACKER.id]
    );
  });

  test('never deletes the credential row or a row it cannot key', async () => {
    const client = { query: jest.fn(async () => ({ rowCount: 0, rows: [] })) };

    await deleteProviderAccountRow(client, ATTACKER.id, 'credential', ATTACKER.id);
    await deleteProviderAccountRow(client, ATTACKER.id, 'spotify', undefined as unknown as string);

    expect(client.query).not.toHaveBeenCalled();
  });
});
