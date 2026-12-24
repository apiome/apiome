/**
 * @jest-environment jsdom
 */

/**
 * The licence editor accepts -1 (unlimited) and its dialogs say what really happens (RCU-5, #7809).
 *
 * - "-1 = unlimited" was offered but any value below 0 was refused; -1 now saves, below -1 does not.
 * - Deleting a licence says it is refused while anyone holds it (it was: "holders lose the features").
 * - Removing a licence says the user drops to the Free plan's limits too.
 */

import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { jest } from '@jest/globals';

jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: jest.fn(), refresh: jest.fn(), replace: jest.fn() }),
  usePathname: () => '/admin/dashboard/licenses',
}));

/** Every confirm dialog the screen opens; the operator cancels each. */
const mockConfirm = jest.fn<(options: unknown) => Promise<boolean>>(async () => false);
jest.mock('@/app/components/providers/DialogProvider', () => ({
  useDialog: () => ({ confirm: mockConfirm, alert: jest.fn(async () => undefined) }),
}));

jest.mock('../lib/db/admin-actions', () => ({
  getAllLicenses: jest.fn(),
  createLicense: jest.fn(),
  updateLicense: jest.fn(),
  deleteLicense: jest.fn(),
  getAllFeatureFlags: jest.fn(),
  createFeatureFlag: jest.fn(),
  updateFeatureFlag: jest.fn(),
  deleteFeatureFlag: jest.fn(),
  getAllFeatureFlagGroups: jest.fn(),
  createFeatureFlagGroup: jest.fn(),
  updateFeatureFlagGroup: jest.fn(),
  deleteFeatureFlagGroup: jest.fn(),
  getAllUsersWithLicenses: jest.fn(),
  assignLicenseToUser: jest.fn(),
  removeUserLicense: jest.fn(),
  getUserLicense: jest.fn(),
  setUserFeatureFlag: jest.fn(),
  removeUserFeatureFlag: jest.fn(),
}));

// eslint-disable-next-line @typescript-eslint/no-require-imports
const helper = require('../lib/db/admin-actions') as Record<string, jest.Mock<(...args: unknown[]) => Promise<string>>>;

import LicenseManagementClient, {
  buildSeatsFromRows,
  parseSeatValue,
  type SeatEntryRow,
} from '../src/app/admin/dashboard/licenses/LicenseManagementClient';

const STAMP = '2026-09-01T10:00:00Z';
const PAID = {
  id: 'lic-paid',
  name: 'Paid',
  description: 'Standard paid plan.',
  license_type: 'paid',
  seats: { max_tenants: 5 },
  enabled: true,
  feature_flags: [],
  created_at: STAMP,
  updated_at: STAMP,
};
const ADA = {
  id: 'u-ada',
  name: 'Ada Lovelace',
  email: 'ada@example.com',
  verified: true,
  enabled: true,
  license_id: PAID.id,
  license_name: PAID.name,
  license_type: PAID.license_type,
  seats: PAID.seats,
  plan_code: 'paid',
};

/** JSON the way the server actions return it. */
const ok = (body: Record<string, unknown>) => async () => JSON.stringify({ success: true, ...body });

beforeEach(() => {
  mockConfirm.mockClear();
  helper.getAllLicenses.mockImplementation(ok({ licenses: [PAID] }));
  helper.getAllFeatureFlags.mockImplementation(ok({ featureFlags: [] }));
  helper.getAllFeatureFlagGroups.mockImplementation(ok({ groups: [] }));
  helper.getAllUsersWithLicenses.mockImplementation(ok({ users: [ADA] }));
  helper.getUserLicense.mockImplementation(ok({ license: { license_feature_flags: [], user_overrides: [] } }));
  helper.updateLicense.mockImplementation(ok({}));
});

const row = (key: string, value: number): SeatEntryRow => ({ id: key, key, value, keySource: 'preset' });

describe('seat values', () => {
  it('accepts -1 as unlimited for every limit', () => {
    expect(buildSeatsFromRows([row('max_tenants', -1), row('max_projects', -1), row('max_versions', -1)])).toEqual({
      ok: true,
      seats: { max_tenants: -1, max_projects: -1, max_versions: -1 },
    });
  });

  it('refuses a value below -1', () => {
    expect(buildSeatsFromRows([row('max_projects', -2)])).toEqual({
      ok: false,
      error: 'Value for "max_projects" must be a whole number: 0 or more, or -1 for unlimited.',
    });
  });

  it('parses a typed value, keeping -1 and reading anything below it as 0', () => {
    expect(parseSeatValue('-1')).toBe(-1);
    expect(parseSeatValue('12')).toBe(12);
    expect(parseSeatValue('-5')).toBe(0);
    expect(parseSeatValue('')).toBe(0);
  });
});

describe('LicenseManagementClient', () => {
  it('saves -1 typed into a seat limit', async () => {
    const user = userEvent.setup();
    render(<LicenseManagementClient />);

    const paidRow = (await screen.findByText('Paid', { selector: 'span.font-semibold' })).closest('.rounded-xl') as HTMLElement;
    await user.click(within(paidRow).getByTitle('Edit'));
    expect(await screen.findByText('Edit — Paid')).toBeInTheDocument();

    const value = screen.getByRole('spinbutton');
    expect(value).toHaveAttribute('min', '-1');
    fireEvent.change(value, { target: { value: '-1' } });
    await user.click(screen.getByRole('button', { name: 'Save Changes' }));

    await waitFor(() => expect(helper.updateLicense).toHaveBeenCalled());
    expect(helper.updateLicense.mock.calls[0][1]).toMatchObject({ seats: { max_tenants: -1 } });
    expect(screen.queryByText(/must be a/)).not.toBeInTheDocument();
  });

  it('says a licence someone holds cannot be deleted', async () => {
    const user = userEvent.setup();
    render(<LicenseManagementClient />);

    const paidRow = (await screen.findByText('Paid', { selector: 'span.font-semibold' })).closest('.rounded-xl') as HTMLElement;
    await user.click(within(paidRow).getByTitle('Delete'));

    expect(mockConfirm).toHaveBeenCalledTimes(1);
    const options = mockConfirm.mock.calls[0][0] as { message: string };
    expect(options.message).toBe(
      'A license can only be deleted when nobody holds it: remove it from, or assign another license to, every user who has it first.'
    );
    expect(options.message).not.toContain('lose the features');
    expect(helper.deleteLicense).not.toHaveBeenCalled();
  });

  it('says removing a licence drops the user to the Free limits', async () => {
    const user = userEvent.setup();
    render(<LicenseManagementClient />);

    await user.click(await screen.findByRole('tab', { name: /Assignments/ }));
    const adaRow = (await screen.findByText('ada@example.com')).closest('tr') as HTMLElement;
    await user.click(within(adaRow).getByRole('button', { name: /Assign/ }));
    await user.click(await screen.findByRole('button', { name: /Remove license/ }));

    expect(mockConfirm).toHaveBeenCalledTimes(1);
    const options = mockConfirm.mock.calls[0][0] as { message: string };
    expect(options.message).toContain("the Free plan's limits");
    expect(helper.removeUserLicense).not.toHaveBeenCalled();
  });
});
