/**
 * A workspace switch must not leave a screen on the previous workspace (RCU-60, #7864).
 *
 * - `useTenantPageKey` — the key `AdeAppShell` puts on the page, which moves only when the
 *   active workspace changes from one workspace to another.
 * - `useMyPermissions` — the viewer's grants belong to a workspace: after a switch the old
 *   workspace's role must not keep drawing the write controls.
 * - `useCurrentTenantId` — reads the workspace without requiring a provider.
 *
 * The shell-level regression (a list screen's rows change after a switch) is in
 * `app-shell.test.tsx`; the refused switch is in `session-client.test.tsx` and
 * `workspace-switcher.test.tsx`.
 */

import * as React from 'react';
import { act, renderHook, waitFor } from '@testing-library/react';

import { AuthSessionContext, useCurrentTenantId, type AuthSessionContextValue } from '@lib/auth/session-context';
import {
  TENANT_SWITCH_FAILED_MESSAGE,
  TENANT_SWITCH_REFUSED_MESSAGE,
  TenantSwitchRefusedError,
  describeTenantSwitchFailure,
} from '@lib/auth/tenant-switch-error';

const mockFetchMyPermissions = jest.fn();

jest.mock('../src/app/components/ade/access/accessApi', () => ({
  fetchMyPermissions: () => mockFetchMyPermissions(),
}));

import { useTenantPageKey } from '../src/app/components/shell/useTenantPageKey';
import { useMyPermissions } from '../src/app/components/ade/access/useMyPermissions';

/**
 * A session context value naming a workspace.
 *
 * @param tenantId The active workspace, or `undefined` for none.
 * @returns What `<AuthSessionProvider>` would share.
 */
function sessionValue(tenantId: string | undefined): AuthSessionContextValue {
  return {
    data: {
      user: { user_id: 'u-1', ...(tenantId ? { current_tenant_id: tenantId } : {}) },
      expires: '',
    } as never,
    status: 'authenticated',
    refetch: async () => undefined,
  };
}

/**
 * A wrapper whose workspace a test can move by re-rendering with new props.
 *
 * @returns The wrapper and a setter for the workspace it shares.
 */
function sessionWrapper() {
  let tenantId: string | undefined = 't-1';
  const Wrapper = ({ children }: { children: React.ReactNode }) => (
    <AuthSessionContext.Provider value={sessionValue(tenantId)}>{children}</AuthSessionContext.Provider>
  );
  return {
    Wrapper,
    moveTo: (next: string | undefined) => {
      tenantId = next;
    },
  };
}

/**
 * A promise a test settles by hand.
 *
 * @returns The promise and its `resolve`.
 */
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

beforeEach(() => {
  mockFetchMyPermissions.mockReset();
});

describe('useTenantPageKey', () => {
  it('changes when the workspace changes to another one', () => {
    const { result, rerender } = renderHook(({ id }) => useTenantPageKey(id), {
      initialProps: { id: 't-1' as string | null | undefined },
    });
    const first = result.current;

    rerender({ id: 't-2' });
    expect(result.current).not.toBe(first);

    const second = result.current;
    rerender({ id: 't-1' });
    expect(result.current).not.toBe(second);
    expect(result.current).not.toBe(first);
  });

  it('stays put while the workspace does', () => {
    const { result, rerender } = renderHook(({ id }) => useTenantPageKey(id), {
      initialProps: { id: 't-1' as string | null | undefined },
    });
    const first = result.current;

    rerender({ id: 't-1' });
    expect(result.current).toBe(first);
  });

  it('does not move when the session first names a workspace', () => {
    const { result, rerender } = renderHook(({ id }) => useTenantPageKey(id), {
      initialProps: { id: undefined as string | null | undefined },
    });
    const first = result.current;

    rerender({ id: 't-1' });
    expect(result.current).toBe(first);
  });

  it('does not move when the workspace briefly goes missing and comes back', () => {
    const { result, rerender } = renderHook(({ id }) => useTenantPageKey(id), {
      initialProps: { id: 't-1' as string | null | undefined },
    });
    const first = result.current;

    rerender({ id: null });
    expect(result.current).toBe(first);
    rerender({ id: 't-1' });
    expect(result.current).toBe(first);
  });
});

describe('useCurrentTenantId', () => {
  it('is null outside a provider rather than throwing', () => {
    const { result } = renderHook(() => useCurrentTenantId());
    expect(result.current).toBeNull();
  });

  it("reads the session's workspace", () => {
    const { Wrapper } = sessionWrapper();
    const { result } = renderHook(() => useCurrentTenantId(), { wrapper: Wrapper });
    expect(result.current).toBe('t-1');
  });

  it('treats an empty workspace id as none', () => {
    const Wrapper = ({ children }: { children: React.ReactNode }) => (
      <AuthSessionContext.Provider value={{ ...sessionValue(undefined), data: { user: { current_tenant_id: '' } } as never }}>
        {children}
      </AuthSessionContext.Provider>
    );
    const { result } = renderHook(() => useCurrentTenantId(), { wrapper: Wrapper });
    expect(result.current).toBeNull();
  });
});

describe('useMyPermissions — keyed on the workspace', () => {
  it("re-reads the grants after a switch, allowing nothing until the new workspace's arrive", async () => {
    const { Wrapper, moveTo } = sessionWrapper();
    // Owner in t-1, viewer in t-2.
    mockFetchMyPermissions.mockResolvedValueOnce({ is_admin: true, permissions: ['projects:write'] });
    const second = deferred<{ is_admin: boolean; permissions: string[] }>();
    mockFetchMyPermissions.mockReturnValueOnce(second.promise);

    const { result, rerender } = renderHook(() => useMyPermissions(), { wrapper: Wrapper });
    await waitFor(() => expect(result.current.status).toBe('ready'));
    expect(result.current.can('projects:write')).toBe(true);
    expect(result.current.isAdmin).toBe(true);

    moveTo('t-2');
    rerender();

    // Between the switch and the answer, the old workspace's role draws nothing.
    expect(result.current.status).toBe('loading');
    expect(result.current.can('projects:write')).toBe(false);
    expect(result.current.isAdmin).toBe(false);
    expect(mockFetchMyPermissions).toHaveBeenCalledTimes(2);

    await act(async () => {
      second.resolve({ is_admin: false, permissions: ['projects:read'] });
      await second.promise;
    });

    expect(result.current.status).toBe('ready');
    expect(result.current.can('projects:write')).toBe(false);
    expect(result.current.can('projects:read')).toBe(true);
  });

  it('ignores a late answer for the workspace the reader has left', async () => {
    const { Wrapper, moveTo } = sessionWrapper();
    const first = deferred<{ is_admin: boolean; permissions: string[] }>();
    mockFetchMyPermissions.mockReturnValueOnce(first.promise);
    mockFetchMyPermissions.mockReturnValueOnce(new Promise(() => {}));

    const { result, rerender } = renderHook(() => useMyPermissions(), { wrapper: Wrapper });
    moveTo('t-2');
    rerender();

    await act(async () => {
      first.resolve({ is_admin: true, permissions: ['projects:write'] });
      await first.promise;
    });

    expect(result.current.status).toBe('loading');
    expect(result.current.can('projects:write')).toBe(false);
  });

  it('reads once while the workspace stays the same', async () => {
    const { Wrapper } = sessionWrapper();
    mockFetchMyPermissions.mockResolvedValue({ is_admin: false, permissions: [] });

    const { result, rerender } = renderHook(() => useMyPermissions(), { wrapper: Wrapper });
    await waitFor(() => expect(result.current.status).toBe('ready'));
    rerender();

    expect(mockFetchMyPermissions).toHaveBeenCalledTimes(1);
  });

  it('still works without a session provider (a screen rendered on its own)', async () => {
    mockFetchMyPermissions.mockResolvedValue({ is_admin: false, permissions: ['projects:read'] });

    const { result } = renderHook(() => useMyPermissions());

    await waitFor(() => expect(result.current.status).toBe('ready'));
    expect(result.current.can('projects:read')).toBe(true);
  });
});

describe('describeTenantSwitchFailure', () => {
  it('names a refusal', () => {
    expect(describeTenantSwitchFailure(new TenantSwitchRefusedError('t-1'))).toBe(TENANT_SWITCH_REFUSED_MESSAGE);
  });

  it('falls back for anything else, without echoing an internal message', () => {
    expect(describeTenantSwitchFailure(new Error('ECONNRESET'))).toBe(TENANT_SWITCH_FAILED_MESSAGE);
    expect(describeTenantSwitchFailure('nope')).toBe(TENANT_SWITCH_FAILED_MESSAGE);
  });
});
