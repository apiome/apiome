/**
 * @jest-environment jsdom
 *
 * The admin Tenants screen (RCU-7, #7811): the delete dialog says what really happens, and a deleted
 * tenant can be restored from the screen.
 */

import '@testing-library/jest-dom';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { describe, test, expect, jest, beforeEach } from '@jest/globals';

const mockConfirm = jest.fn<(options: Record<string, unknown>) => Promise<boolean>>();
jest.mock('@/app/components/providers/DialogProvider', () => ({
  useDialog: () => ({ confirm: mockConfirm }),
}));

jest.mock('../lib/db/admin-actions', () => {
  const list = (key: string, rows: unknown[] = [], extra = {}) =>
    jest.fn(async () => JSON.stringify({ success: true, [key]: rows, hasMore: false, nextCursor: null, ...extra }));
  return {
    getTenantStats: list('tenants', [{ id: 't-1', name: 'Northwind', slug: 'northwind', enabled: true }]),
    getDeletedTenants: list(
      'tenants',
      [
        { id: 't-2', name: 'Fabrikam', slug: 'fabrikam', deleted_at: '2026-12-20T12:00:00Z', purge_after: '2027-01-19T12:00:00Z', restorable: true },
        { id: 't-3', name: 'Contoso', slug: 'contoso', deleted_at: '2026-10-01T12:00:00Z', purge_after: '2026-10-31T12:00:00Z', restorable: false },
      ],
      { purgeAfterDays: 45 }
    ),
    getTenantUsers: list('users'),
    getUsersNotInTenant: list('users'),
    getAllUsers: list('users'),
    deleteTenant: jest.fn(async () => JSON.stringify({ success: true })),
    restoreTenant: jest.fn(async () => JSON.stringify({ success: true })),
    createTenant: jest.fn(),
    updateTenant: jest.fn(),
    addUserToTenant: jest.fn(),
    removeUserFromTenant: jest.fn(),
    addTenantAdministrator: jest.fn(),
    removeTenantAdministrator: jest.fn(),
    provisionSampleProject: jest.fn(),
  };
});

import * as actions from '../lib/db/admin-actions';
import ConfirmDialog, { type ConfirmDialogProps } from '../src/app/components/dialogs/ConfirmDialog';
import TenantManagementClient from '../src/app/admin/dashboard/tenants/TenantManagementClient';

beforeEach(() => {
  jest.clearAllMocks();
});

describe('admin Tenants: delete and restore', () => {
  test('the delete dialog says what is revoked, what is kept and when the purge runs', async () => {
    mockConfirm.mockResolvedValue(false);
    render(<TenantManagementClient />);
    await screen.findByTestId('admin-deleted-tenants');

    fireEvent.click(await screen.findByTitle('Actions'));
    fireEvent.click(screen.getByRole('button', { name: 'Delete Tenant' }));

    await waitFor(() => expect(mockConfirm).toHaveBeenCalled());
    const options = mockConfirm.mock.calls[0][0];
    expect(options.message).toContain('Every member loses access now');
    expect(options.message).toContain('API keys and MCP keys are revoked for good');
    expect(options.message).toContain('kept for 45 days');
    expect(options.message).toContain('After 45 days it is permanently deleted, with everything in it');
    expect(options.consequence).toBe('Restoring the tenant does not bring its keys back.');
    expect(options.typeToConfirm).toBe('Northwind');
    expect(options.typeToConfirmHelp).toBe('The tenant can be restored for 45 days. Its keys cannot.');
    expect(actions.deleteTenant).not.toHaveBeenCalled();
  });

  test('the dialog itself does not say that a restorable delete cannot be undone', async () => {
    mockConfirm.mockResolvedValue(false);
    render(<TenantManagementClient />);
    await screen.findByTestId('admin-deleted-tenants');
    fireEvent.click(await screen.findByTitle('Actions'));
    fireEvent.click(screen.getByRole('button', { name: 'Delete Tenant' }));
    await waitFor(() => expect(mockConfirm).toHaveBeenCalled());

    const options = mockConfirm.mock.calls[0][0] as unknown as ConfirmDialogProps;
    render(<ConfirmDialog {...options} open onConfirm={jest.fn()} onCancel={jest.fn()} />);

    expect(await screen.findByText(/can be restored for 45 days/)).toBeInTheDocument();
    expect(screen.queryByText(/cannot be undone/)).not.toBeInTheDocument();
  });

  test('restores a deleted tenant and reads both lists again', async () => {
    render(<TenantManagementClient />);

    fireEvent.click(await screen.findByRole('button', { name: 'Restore Fabrikam' }));

    expect(await screen.findByText('Tenant restored successfully')).toBeInTheDocument();
    expect(actions.restoreTenant).toHaveBeenCalledWith('t-2');
    expect(actions.getDeletedTenants).toHaveBeenCalledTimes(2);
    expect(actions.getTenantStats).toHaveBeenCalledTimes(2);
  });

  test('offers no restore once the window has ended', async () => {
    render(<TenantManagementClient />);

    expect(await screen.findByRole('button', { name: 'Restore Contoso' })).toBeDisabled();
    expect(screen.getByText(/restore window ended/)).toBeInTheDocument();
  });
});
