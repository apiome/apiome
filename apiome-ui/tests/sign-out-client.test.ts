/**
 * Sign-out forgets the API keys the Published page remembered — RCU-61 (#7865).
 */

const mockServerLogout = jest.fn();
const mockSignOut = jest.fn();

jest.mock('@lib/auth/logout-actions', () => ({ serverLogout: () => mockServerLogout() }));
jest.mock('@lib/auth/session-client', () => ({ signOut: (url: string) => mockSignOut(url) }));
jest.mock('@lib/auth/auth-client', () => ({
  authClient: { revokeSessions: jest.fn(async () => ({ error: null })) },
}));

import { revokeAllSessionsAndSignOut, signOutEverywhere } from '@lib/auth/sign-out-client';

describe('signing out', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockServerLogout.mockResolvedValue(undefined);
    mockSignOut.mockResolvedValue(undefined);
    localStorage.clear();
    sessionStorage.clear();
    localStorage.setItem('apiome.previewApiKey.v1:t-acme', 'sk_old');
    sessionStorage.setItem('apiome.previewApiKey.v2:u-ada:t-acme', 'sk_new');
  });

  it.each([
    ['signOutEverywhere', signOutEverywhere],
    ['revokeAllSessionsAndSignOut', revokeAllSessionsAndSignOut],
  ])('%s clears the remembered preview keys', async (_name, run) => {
    await run('/login');
    expect(localStorage).toHaveLength(0);
    expect(sessionStorage).toHaveLength(0);
    expect(mockSignOut).toHaveBeenCalledWith('/login');
  });

  it('clears them even when the server-side logout fails', async () => {
    const consoleError = jest.spyOn(console, 'error').mockImplementation(() => undefined);
    mockServerLogout.mockRejectedValue(new Error('down'));
    await signOutEverywhere('/login');
    expect(localStorage).toHaveLength(0);
    expect(sessionStorage).toHaveLength(0);
    consoleError.mockRestore();
  });
});
