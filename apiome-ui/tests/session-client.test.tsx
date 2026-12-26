/**
 * Browser session layer tests for `lib/auth/session-client.tsx` (OLO-10.12 #5007; Better-Auth-only
 * since the OLO-10.14 cutover #5009).
 *
 * Assert the layer (a) exposes the legacy `{ data, status, update }` shape over Better Auth's reactive
 * client, and (b) routes `update`/`signIn`/`signOut` to the Better Auth transport — including the
 * validated tenant-switch persistence and the name-change update.
 *
 * The Better Auth transport, the reactive session hook, and the tenant-switch server action are mocked.
 */

import * as React from 'react';
import { renderHook, act } from '@testing-library/react';
import {
  useAuthSession,
  AuthSessionProvider,
  signIn,
  signOut,
} from '@lib/auth/session-client';
import { TenantSwitchRefusedError } from '@lib/auth/tenant-switch-error';

const mockMapBetterAuthSession = jest.fn();
const mockSignInBetterAuth = jest.fn(async () => {});
const mockSignOutBetterAuth = jest.fn(async () => {});
const mockUpdateUserNameBetterAuth = jest.fn(async () => {});

const mockSetActiveTenant = jest.fn();
const mockUseSession = jest.fn();

jest.mock('@lib/auth/better-auth-client-compat', () => ({
  mapBetterAuthSession: (...args: unknown[]) => mockMapBetterAuthSession(...args),
  signInBetterAuth: (...args: unknown[]) => mockSignInBetterAuth(...args),
  signOutBetterAuth: (...args: unknown[]) => mockSignOutBetterAuth(...args),
  updateUserNameBetterAuth: (...args: unknown[]) => mockUpdateUserNameBetterAuth(...args),
}));
jest.mock('@lib/auth/last-active-tenant-actions', () => ({
  setActiveTenant: (...args: unknown[]) => mockSetActiveTenant(...args),
}));
jest.mock('@lib/auth/auth-client', () => ({ authClient: { useSession: () => mockUseSession() } }));

beforeEach(() => {
  jest.clearAllMocks();
});

describe('session-client (Better Auth)', () => {
  it('exposes the Better Auth session in the legacy shape', () => {
    const contract = { user: { user_id: 'u1', email: 'a@b.co', current_tenant_id: 't1' }, expires: '' };
    mockUseSession.mockReturnValue({ data: { user: {} }, isPending: false, refetch: jest.fn() });
    mockMapBetterAuthSession.mockReturnValue(contract);

    const { result } = renderHook(() => useAuthSession(), { wrapper: AuthSessionProvider });

    expect(result.current.data).toEqual(contract);
    expect(result.current.status).toBe('authenticated');
  });

  it('reports loading while pending', () => {
    mockUseSession.mockReturnValue({ data: null, isPending: true, refetch: jest.fn() });
    mockMapBetterAuthSession.mockReturnValue(null);

    const { result } = renderHook(() => useAuthSession(), { wrapper: AuthSessionProvider });

    expect(result.current.status).toBe('loading');
  });

  describe('initialSession (SUX-5.6)', () => {
    const initial = {
      user: { user_id: 'u1', email: 'a@b.co', current_tenant_id: 't1', twoFactorEnabled: false },
      expires: '',
      twoFactorElevated: false,
    };
    const withInitial = ({ children }: { children: React.ReactNode }) => (
      <AuthSessionProvider initialSession={initial}>{children}</AuthSessionProvider>
    );

    it('reports the server session as authenticated while the client read is pending', () => {
      mockUseSession.mockReturnValue({ data: null, isPending: true, refetch: jest.fn() });
      mockMapBetterAuthSession.mockReturnValue(null);

      const { result } = renderHook(() => useAuthSession(), { wrapper: withInitial });

      expect(result.current.status).toBe('authenticated');
      expect(result.current.data).toEqual(initial);
    });

    it('lets the settled client answer win over the initial session', () => {
      const fresh = { ...initial, user: { ...initial.user, current_tenant_id: 't2' } };
      mockUseSession.mockReturnValue({ data: { user: {} }, isPending: false, refetch: jest.fn() });
      mockMapBetterAuthSession.mockReturnValue(fresh);

      const { result } = renderHook(() => useAuthSession(), { wrapper: withInitial });

      expect(result.current.data).toEqual(fresh);
    });

    it('reports unauthenticated once the client read settles with no session', () => {
      mockUseSession.mockReturnValue({ data: null, isPending: false, refetch: jest.fn() });
      mockMapBetterAuthSession.mockReturnValue(null);

      const { result } = renderHook(() => useAuthSession(), { wrapper: withInitial });

      expect(result.current.status).toBe('unauthenticated');
      expect(result.current.data).toBeNull();
    });
  });

  it('reports unauthenticated when there is no session', () => {
    mockUseSession.mockReturnValue({ data: null, isPending: false, refetch: jest.fn() });
    mockMapBetterAuthSession.mockReturnValue(null);

    const { result } = renderHook(() => useAuthSession(), { wrapper: AuthSessionProvider });

    expect(result.current.status).toBe('unauthenticated');
    expect(result.current.data).toBeNull();
  });

  it('routes signIn / signOut to the Better Auth transport', async () => {
    await signIn('github', { callbackUrl: '/ade' });
    await signOut('/login');

    expect(mockSignInBetterAuth).toHaveBeenCalledWith('github', { callbackUrl: '/ade' });
    expect(mockSignOutBetterAuth).toHaveBeenCalledWith('/login');
  });

  it('signIn forwards a credentials payload', async () => {
    await signIn('credentials', { payload: '{"email":"a@b.co","password":"x"}', callbackUrl: '/ade' });

    expect(mockSignInBetterAuth).toHaveBeenCalledWith('credentials', {
      payload: '{"email":"a@b.co","password":"x"}',
      callbackUrl: '/ade',
    });
  });

  it('update() persists a validated tenant switch through the server action', async () => {
    const refetch = jest.fn(async () => {});
    mockUseSession.mockReturnValue({ data: { user: {} }, isPending: false, refetch });
    mockMapBetterAuthSession.mockReturnValue({ user: { user_id: 'u1' }, expires: '' });
    mockSetActiveTenant.mockResolvedValue('t2');

    const { result } = renderHook(() => useAuthSession(), { wrapper: AuthSessionProvider });
    await act(async () => {
      await result.current.update({ current_tenant_id: 't2' });
    });

    expect(mockSetActiveTenant).toHaveBeenCalledWith('t2');
    expect(refetch).toHaveBeenCalled();
  });

  // RCU-61 (#7865): a preview key remembered in one workspace does not outlive the switch.
  it.each([
    ['clears the remembered preview keys on a workspace switch', { current_tenant_id: 't2' }, null],
    ['keeps them on a name change', { user: { name: 'Ada' } }, 'sk_1'],
  ])('update() %s', async (_name, payload, left) => {
    const stored = 'apiome.previewApiKey.v2:u1:t1';
    sessionStorage.setItem(stored, 'sk_1');
    mockUseSession.mockReturnValue({ data: { user: {} }, isPending: false, refetch: jest.fn() });
    mockMapBetterAuthSession.mockReturnValue({ user: { user_id: 'u1' }, expires: '' });
    mockSetActiveTenant.mockResolvedValue('t2');

    const { result } = renderHook(() => useAuthSession(), { wrapper: AuthSessionProvider });
    await act(async () => {
      await result.current.update(payload);
    });

    expect(sessionStorage.getItem(stored)).toBe(left);
    sessionStorage.clear();
  });

  // RCU-61 (#7865): `sessionStorage` is per tab, so a tab that did not do the sign-out clears its own.
  describe('remembered preview keys when the session ends', () => {
    const stored = 'apiome.previewApiKey.v2:u1:t1';
    const signedIn = { data: { user: {} }, isPending: false, refetch: jest.fn() };
    const signedOut = { data: null, isPending: false, refetch: jest.fn() };

    beforeEach(() => {
      sessionStorage.setItem(stored, 'sk_1');
      mockMapBetterAuthSession.mockImplementation((data: unknown) =>
        data ? { user: { user_id: 'u1' }, expires: '' } : null
      );
    });
    afterEach(() => sessionStorage.clear());

    it('clears them in a tab that opens with no session', () => {
      mockUseSession.mockReturnValue(signedOut);
      renderHook(() => useAuthSession(), { wrapper: AuthSessionProvider });
      expect(sessionStorage.getItem(stored)).toBeNull();
    });

    it('clears them when an open tab learns that the session is gone', () => {
      mockUseSession.mockReturnValue(signedIn);
      const { rerender } = renderHook(() => useAuthSession(), { wrapper: AuthSessionProvider });
      expect(sessionStorage.getItem(stored)).toBe('sk_1');

      mockUseSession.mockReturnValue(signedOut);
      rerender();
      expect(sessionStorage.getItem(stored)).toBeNull();
    });

    it('keeps them while the session is still loading', () => {
      mockUseSession.mockReturnValue({ ...signedOut, isPending: true });
      renderHook(() => useAuthSession(), { wrapper: AuthSessionProvider });
      expect(sessionStorage.getItem(stored)).toBe('sk_1');
    });
  });

  // RCU-60 (#7864): `setActiveTenant` answers `null` when the server refuses the switch (a
  // membership removed or suspended after the list loaded). `update()` used to discard that
  // answer and resolve, so every caller showed the refused workspace as the active one.
  it('update() rejects when the server refuses the tenant switch, and leaves the session alone', async () => {
    const refetch = jest.fn(async () => {});
    mockUseSession.mockReturnValue({ data: { user: {} }, isPending: false, refetch });
    mockMapBetterAuthSession.mockReturnValue({ user: { user_id: 'u1', current_tenant_id: 't1' }, expires: '' });
    mockSetActiveTenant.mockResolvedValue(null);

    const { result } = renderHook(() => useAuthSession(), { wrapper: AuthSessionProvider });
    let thrown: unknown;
    await act(async () => {
      try {
        await result.current.update({ current_tenant_id: 't-removed', user: { name: 'Ada' } });
      } catch (error) {
        thrown = error;
      }
    });

    expect(thrown).toBeInstanceOf(TenantSwitchRefusedError);
    expect((thrown as TenantSwitchRefusedError).tenantId).toBe('t-removed');
    expect(mockSetActiveTenant).toHaveBeenCalledWith('t-removed');
    // Nothing after the refusal runs: no name change rides along on a failed switch.
    expect(mockUpdateUserNameBetterAuth).not.toHaveBeenCalled();
    expect(refetch).not.toHaveBeenCalled();
  });

  it('update() with a name change calls the Better Auth updateUser', async () => {
    mockUseSession.mockReturnValue({ data: { user: {} }, isPending: false, refetch: jest.fn() });
    mockMapBetterAuthSession.mockReturnValue({ user: { user_id: 'u1' }, expires: '' });

    const { result } = renderHook(() => useAuthSession(), { wrapper: AuthSessionProvider });
    await act(async () => {
      await result.current.update({ user: { name: 'Ada' } });
    });

    expect(mockUpdateUserNameBetterAuth).toHaveBeenCalledWith('Ada');
  });
});
