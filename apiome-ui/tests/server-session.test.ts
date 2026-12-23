/**
 * Server reader tests for `lib/auth/server-session.ts` (OLO-10.12 #5007; Better-Auth-only since the
 * OLO-10.14 cutover #5009).
 *
 * `getAuthSession()` is the single server-side session read for ~106 routes + the route guards. It
 * reads the Better Auth database session (`auth.api.getSession`) and maps it onto the app contract via
 * `toAppSession`. These tests mock the lazily-imported deps and assert the read + mapping.
 *
 * NOTE: `@lib/auth/server-session` resolves to the REAL module here (the `^@lib/(.*)$` mapper wins over
 * the `server-session` mock mapper, which only catches relative imports), so we exercise the real
 * read and mock its lazily-imported deps instead.
 */

const mockGetSession = jest.fn();
const mockToAppSession = jest.fn();
const mockHeaders = jest.fn(async () => new Headers());
const mockReadAccountState = jest.fn();

jest.mock('@lib/auth/auth', () => ({ auth: { api: { getSession: mockGetSession } } }));
jest.mock('@lib/auth/better-auth-session-shape', () => ({ toAppSession: mockToAppSession }));
jest.mock('next/headers', () => ({ headers: mockHeaders }));
jest.mock('@lib/auth/account-state', () => ({
  ...jest.requireActual('@lib/auth/account-state'),
  readAccountState: mockReadAccountState,
}));
jest.mock('@lib/db/db', () => ({ query: jest.fn() }));
const mockIsTwoFactorOverdue = jest.fn();
jest.mock('@lib/auth/two-factor-requirement', () => ({
  isTwoFactorOverdue: (...args: unknown[]) => mockIsTwoFactorOverdue(...args),
}));

import { getAuthSession } from '@lib/auth/server-session';

beforeEach(() => {
  jest.clearAllMocks();
  mockReadAccountState.mockResolvedValue({ enabled: true, deleted: false });
  mockIsTwoFactorOverdue.mockResolvedValue(false);
});

describe('getAuthSession', () => {
  it('reads the Better Auth session and maps it to the app contract', async () => {
    const expiresAt = new Date('2030-01-02T03:04:05.000Z');
    mockGetSession.mockResolvedValue({ user: { id: 'u1', email: 'a@b.co' }, session: { expiresAt } });
    mockToAppSession.mockResolvedValue({
      user: { user_id: 'u1', email: 'a@b.co', current_tenant_id: 't1', twoFactorEnabled: false },
      expires: '2030-01-02T03:04:05.000Z',
      twoFactorElevated: false,
    });

    const session = await getAuthSession();

    expect(mockGetSession).toHaveBeenCalledWith({ headers: expect.any(Headers) });
    expect(mockToAppSession).toHaveBeenCalledWith({ id: 'u1', email: 'a@b.co' }, expiresAt);
    expect(session).toEqual({
      user: { user_id: 'u1', email: 'a@b.co', current_tenant_id: 't1', twoFactorEnabled: false },
      expires: '2030-01-02T03:04:05.000Z',
      twoFactorElevated: false,
      twoFactorOverdue: false,
    });
  });

  it('returns null when there is no Better Auth session', async () => {
    mockGetSession.mockResolvedValue(null);

    expect(await getAuthSession()).toBeNull();
    expect(mockToAppSession).not.toHaveBeenCalled();
  });

  // RCU-1 (#7805): a live session for an account an admin disabled or deleted is not honoured.
  it.each([
    ['disabled', { enabled: false, deleted: false }],
    ['deleted', { enabled: false, deleted: true }],
    ['missing', null],
  ])('returns null for a %s account even with a live Better Auth session', async (_label, state) => {
    mockGetSession.mockResolvedValue({ user: { id: 'u1', email: 'a@b.co' }, session: { expiresAt: new Date() } });
    mockReadAccountState.mockResolvedValue(state);

    expect(await getAuthSession()).toBeNull();
    expect(mockReadAccountState).toHaveBeenCalledWith('u1');
    expect(mockToAppSession).not.toHaveBeenCalled();
  });

  it('checks the account state for an enabled user and returns the session', async () => {
    mockGetSession.mockResolvedValue({ user: { id: 'u1', email: 'a@b.co' }, session: { expiresAt: new Date() } });
    mockToAppSession.mockResolvedValue({ user: { user_id: 'u1' } });

    expect(await getAuthSession()).toEqual({ user: { user_id: 'u1' }, twoFactorOverdue: false });
    expect(mockReadAccountState).toHaveBeenCalledWith('u1');
  });

  // RCU-21 (#7825): the session carries whether the user is past a two-factor deadline.
  it('marks the session two-factor overdue when the requirement check says so', async () => {
    mockGetSession.mockResolvedValue({ user: { id: 'u1', email: 'a@b.co' }, session: { expiresAt: new Date() } });
    mockToAppSession.mockResolvedValue({ user: { user_id: 'u1' } });
    mockIsTwoFactorOverdue.mockResolvedValue(true);

    expect(await getAuthSession()).toEqual({ user: { user_id: 'u1' }, twoFactorOverdue: true });
    expect(mockIsTwoFactorOverdue).toHaveBeenCalledWith('u1', false);
  });

  it('passes the account row\'s two-factor state to the check', async () => {
    mockGetSession.mockResolvedValue({ user: { id: 'u1', email: 'a@b.co' }, session: { expiresAt: new Date() } });
    mockToAppSession.mockResolvedValue({ user: { user_id: 'u1' } });
    mockReadAccountState.mockResolvedValue({ enabled: true, deleted: false, twoFactorEnabled: true });

    await getAuthSession();
    expect(mockIsTwoFactorOverdue).toHaveBeenCalledWith('u1', true);
  });

  it('does not run the check without a session', async () => {
    mockGetSession.mockResolvedValue(null);
    await getAuthSession();
    expect(mockIsTwoFactorOverdue).not.toHaveBeenCalled();
  });
});
