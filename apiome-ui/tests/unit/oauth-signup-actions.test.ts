/**
 * The provider sign-up actions (OLO-4.3, #4207; one transaction and browser binding, #7828).
 *
 * `completeOAuthSignup` creates nothing itself: the account, the provider identity and the workspace
 * are one REST transaction, so a refusal needs no clean-up here and can leave no account behind. Both
 * actions answer only for the pending sign-up this browser started.
 */
const mockGetOwnSignup = jest.fn<Promise<unknown>, [string]>();
const mockClearCookie = jest.fn<Promise<void>, []>();
const mockInsertOneTimeCode = jest.fn<Promise<string>, unknown[]>();
const mockResolveSignupPolicy = jest.fn<Promise<unknown>, []>();
const mockHeaders = jest.fn<Record<string, string>, unknown[]>();

jest.mock('../../lib/auth/oauth-signup-session', () => ({
  getOwnOauthSignup: (token: string) => mockGetOwnSignup(token),
  clearOauthSignupCookie: () => mockClearCookie(),
}));
jest.mock('../../lib/db/oauth-signup', () => ({
  insertAuthOneTimeCode: (...args: unknown[]) => mockInsertOneTimeCode(...args),
}));
jest.mock('../../lib/auth/signup-policy-resolver', () => ({
  resolveSignupPolicy: () => mockResolveSignupPolicy(),
}));
jest.mock('../../lib/rest-auth', () => ({
  createRestAuthHeaders: (...args: unknown[]) => mockHeaders(...args),
  REST_API_BASE_URL: 'http://rest.test/v1',
}));

import {
  checkOauthSignupSlugAvailability,
  completeOAuthSignup,
} from '../../lib/auth/oauth-signup-actions';

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

const PENDING = {
  email: 'Ada@Example.com',
  provider: 'github',
  provider_account_id: 'gh-123',
  account_json: { access_token: 'gho_not_a_real_token', expires_at: 1_900_000_000 },
  profile_json: { email_verified: true, login: 'ada', html_url: 'https://github.com/ada' },
};

const mockFetch = jest.fn<Promise<unknown>, [string, { body?: string }]>();
const respond = (status: number, body: unknown) => ({ status, json: async () => body });

beforeEach(() => {
  jest.clearAllMocks();
  global.fetch = mockFetch as unknown as typeof fetch;
  mockHeaders.mockReturnValue({ Authorization: 'Bearer test' });
  mockResolveSignupPolicy.mockResolvedValue({ mode: 'open', allowedEmailDomains: [], source: 'env' });
  mockGetOwnSignup.mockResolvedValue({ ...PENDING });
  mockInsertOneTimeCode.mockResolvedValue('code-1');
  mockFetch.mockResolvedValue(
    respond(201, { tenant: { id: 't-1', name: 'Acme Corp', slug: 'acme' }, sample_project_id: null })
  );
});

describe('completeOAuthSignup', () => {
  it('creates account, identity and workspace in one REST call, as the account to be', async () => {
    await expect(completeOAuthSignup('pending-1', 'Ada', 'Acme Corp', 'acme')).resolves.toEqual({
      success: true,
      oneTimeCode: 'code-1',
    });

    expect(mockFetch).toHaveBeenCalledTimes(1);
    const [url, init] = mockFetch.mock.calls[0];
    expect(url).toBe('http://rest.test/v1/onboarding/oauth-signup');
    expect(JSON.parse(init.body as string)).toEqual({
      pending_id: 'pending-1',
      name: 'Ada',
      organization_name: 'Acme Corp',
      slug: 'acme',
      username: 'ada',
      email_verified: true,
      token_expires_at: new Date(1_900_000_000_000).toISOString(),
      profile_data: { name: 'Ada', avatar_url: null, profile_url: 'https://github.com/ada' },
    });
    // The provider token stays where it is sealed: apiome-rest copies it from the pending row.
    expect(init.body).not.toContain('gho_not_a_real_token');

    const user = mockHeaders.mock.calls[0][0] as { user_id: string };
    expect(user).toEqual({ user_id: expect.stringMatching(UUID), email: 'ada@example.com', name: 'Ada' });
    expect(mockInsertOneTimeCode).toHaveBeenCalledWith(user.user_id, 't-1');
    expect(mockClearCookie).toHaveBeenCalledTimes(1);
  });

  it.each([
    [409, 'tenant-slug-taken', 'A tenant with this slug already exists'],
    [409, 'signup-account-exists', 'User with this email already exists'],
    [404, 'signup-session-expired', 'Signup session expired or invalid. Please start again from the login page.'],
  ])('shows a %s %s refusal and signs nobody in', async (status, code, error) => {
    mockFetch.mockResolvedValue(respond(status, { detail: { code, message: error } }));

    await expect(completeOAuthSignup('pending-1', 'Ada', 'Acme Corp', 'acme')).resolves.toEqual({
      success: false,
      error,
    });
    expect(mockInsertOneTimeCode).not.toHaveBeenCalled();
    // The sign-up is still pending, so the form can be corrected and sent again.
    expect(mockClearCookie).not.toHaveBeenCalled();
  });

  it('validates name and slug before calling anything', async () => {
    await expect(completeOAuthSignup('pending-1', '  ', 'Acme Corp', 'acme')).resolves.toEqual({
      success: false,
      error: expect.stringMatching(/name is required/i),
    });
    await expect(completeOAuthSignup('pending-1', 'Ada', 'Acme Corp', 'not a slug!')).resolves.toEqual({
      success: false,
      error: expect.stringMatching(/lowercase letters, numbers, and dashes/i),
    });
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it.each([
    ['closed', { mode: 'closed', allowedEmailDomains: [] }, /sign-ups are currently disabled/i],
    ['invite_only', { mode: 'invite_only', allowedEmailDomains: [] }, /by invitation only/i],
    ['open + other domain', { mode: 'open', allowedEmailDomains: ['corp.example'] }, /approved email domains/i],
  ])('re-checks the sign-up policy before creating the account (%s)', async (_name, policy, message) => {
    // The pending row was admitted earlier; the policy has been tightened since (SGN-1.4).
    mockResolveSignupPolicy.mockResolvedValue({ ...policy, source: 'db' });

    await expect(completeOAuthSignup('pending-1', 'Ada', 'Acme Corp', 'acme')).resolves.toEqual({
      success: false,
      error: expect.stringMatching(message),
    });
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('refuses a sign-up that is gone or was started in another browser', async () => {
    mockGetOwnSignup.mockResolvedValue(null);

    await expect(completeOAuthSignup('abc', 'Ada', 'Acme Corp', 'acme')).resolves.toEqual({
      success: false,
      error: expect.stringMatching(/expired or invalid/i),
    });
    expect(mockFetch).not.toHaveBeenCalled();
  });
});

/**
 * The live availability probe behind the sign-up card's slug chip (HIVE-4.3, #5297). It asks the
 * same endpoint as the onboarding wizard's (`tenant-slug-availability.test.ts` covers the mapping);
 * what is its own is who may ask: a slug oracle open to strangers is what the gate prevents.
 */
describe('checkOauthSignupSlugAvailability', () => {
  it.each([
    [true, 'available'],
    [false, 'taken'],
  ])('maps available=%s to %s', async (available, status) => {
    mockFetch.mockResolvedValue(respond(200, { slug: 'acme', available }));

    await expect(checkOauthSignupSlugAvailability('pending-1', ' Acme ')).resolves.toEqual({ status });
    expect(mockFetch.mock.calls[0][0]).toBe('http://rest.test/v1/onboarding/slug-availability?slug=acme');
  });

  it('answers nothing without this browser’s live sign-up session', async () => {
    mockGetOwnSignup.mockResolvedValue(null);

    await expect(checkOauthSignupSlugAvailability('abc', 'acme')).resolves.toEqual({ status: 'unknown' });
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('degrades to unknown when the pending sign-up cannot be read', async () => {
    const consoleError = jest.spyOn(console, 'error').mockImplementation(() => {});
    mockGetOwnSignup.mockRejectedValue(new Error('connection refused'));

    await expect(checkOauthSignupSlugAvailability('pending-1', 'acme')).resolves.toEqual({ status: 'unknown' });
    consoleError.mockRestore();
  });
});
