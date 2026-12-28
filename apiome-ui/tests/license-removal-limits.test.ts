/**
 * @jest-environment node
 */

/**
 * Licence removal, new accounts and disabled licences (RCU-5, #7809).
 *
 * - Removing a licence resets the user's `plan_code` and `max_*` to Free, not only `license_id`:
 *   assignment copied the licence's limits into the row, and they stayed in force.
 * - An account the admin console creates gets the Free entitlement row, as self-signup does.
 * - A disabled licence grants no feature flags.
 */

const mockQuery = jest.fn();
jest.mock('../lib/db/db', () => ({
  query: (...args: unknown[]) => mockQuery(...args),
}));
jest.mock('../lib/db/credential-account', () => ({
  upsertCredentialAccountPassword: jest.fn(),
  clearCredentialAccountPassword: jest.fn(),
}));

import { createUser, removeUserLicense } from '../lib/db/admin-helper';
import { getEntitledFeatureFlagNames, userHasFeatureFlag } from '../lib/db/feature-entitlements';
import {
  FREE_ENTITLEMENT_LIMITS,
  FREE_PLAN_CODE,
  isUnlimitedLimit,
  UNLIMITED_LIMIT,
} from '../lib/db/entitlement-limits-from-license-seats';

/** The SQL of each pool call, whitespace collapsed. */
const sqlOf = () => mockQuery.mock.calls.map(([sql]) => String(sql).replace(/\s+/g, ' ').trim());

const HASH = '$2b$10$' + 'x'.repeat(53);

beforeEach(() => {
  mockQuery.mockReset();
  jest.spyOn(console, 'error').mockImplementation(() => undefined);
});

afterEach(() => {
  jest.restoreAllMocks();
});

describe('the Free plan, defined once', () => {
  it('is the user_entitlements column defaults', () => {
    expect(FREE_PLAN_CODE).toBe('free');
    expect(FREE_ENTITLEMENT_LIMITS).toEqual({ max_tenants: 1, max_projects: 5, max_library_items: 5, max_versions: -1 });
  });

  it('reads -1, and any negative limit, as unlimited; 0 as none', () => {
    expect(UNLIMITED_LIMIT).toBe(-1);
    expect(isUnlimitedLimit(-1)).toBe(true);
    expect(isUnlimitedLimit(-7)).toBe(true);
    expect(isUnlimitedLimit(0)).toBe(false);
    expect(isUnlimitedLimit(3)).toBe(false);
  });
});

describe('removeUserLicense', () => {
  it('drops the user to the Free limits, not only the licence', async () => {
    mockQuery.mockResolvedValueOnce({ rowCount: 1, rows: [] });
    const result = JSON.parse(await removeUserLicense('u-1'));
    expect(result.success).toBe(true);
    expect(sqlOf()[0]).toBe(
      'UPDATE apiome.user_entitlements SET license_id = NULL, plan_code = $2, max_tenants = $3, max_projects = $4, max_library_items = $5, max_versions = $6 WHERE user_id = $1'
    );
    expect(mockQuery.mock.calls[0][1]).toEqual(['u-1', 'free', 1, 5, 5, -1]);
  });

  it('reports a database failure', async () => {
    mockQuery.mockRejectedValueOnce(new Error('connection lost'));
    expect(JSON.parse(await removeUserLicense('u-1'))).toEqual({ success: false, error: 'connection lost' });
  });
});

describe('createUser', () => {
  it('gives the new account the Free entitlement row', async () => {
    mockQuery
      .mockResolvedValueOnce({ rowCount: 0, rows: [] })
      .mockResolvedValueOnce({ rowCount: 1, rows: [{ id: 'u-new', email: 'ada@example.com' }] })
      .mockResolvedValueOnce({ rowCount: 1, rows: [] });
    const result = JSON.parse(await createUser('Ada', 'ada@example.com', HASH));
    expect(result.success).toBe(true);
    const insert = sqlOf()[2];
    expect(insert).toContain('INSERT INTO apiome.user_entitlements');
    expect(insert).toContain("WHERE l.name = 'Free' AND l.license_type = 'free'");
    expect(mockQuery.mock.calls[2][1]).toEqual(['u-new', 1, 5, 5, -1]);
  });

  it('still creates the account when the Free row cannot be written', async () => {
    mockQuery
      .mockResolvedValueOnce({ rowCount: 0, rows: [] })
      .mockResolvedValueOnce({ rowCount: 1, rows: [{ id: 'u-new', email: 'ada@example.com' }] })
      .mockRejectedValueOnce(new Error('licenses unavailable'));
    const result = JSON.parse(await createUser('Ada', 'ada@example.com', HASH));
    expect(result.success).toBe(true);
    expect(result.user.id).toBe('u-new');
  });

  it('writes no entitlement row when the address is taken', async () => {
    mockQuery.mockResolvedValueOnce({ rowCount: 1, rows: [{ id: 'u-old' }] });
    const result = JSON.parse(await createUser('Ada', 'ada@example.com', HASH));
    expect(result.success).toBe(false);
    expect(mockQuery).toHaveBeenCalledTimes(1);
  });
});

describe('a disabled licence grants no feature flags', () => {
  it('userHasFeatureFlag joins the licence only while it is enabled', async () => {
    mockQuery.mockResolvedValueOnce({
      rowCount: 1,
      rows: [{ flag_enabled: true, user_override: null, tenant_override: null, license_grant: false }],
    });
    expect(await userHasFeatureFlag('u-1', 't-1', 'designer')).toBe(false);
    const sql = sqlOf()[0];
    expect(sql).toContain('LEFT JOIN apiome.licenses l ON l.id = ue.license_id AND l.enabled');
    expect(sql).toContain('lff.license_id = l.id');
    expect(sql).not.toContain('lff.license_id = ue.license_id');
  });

  it('getEntitledFeatureFlagNames joins the licence only while it is enabled', async () => {
    mockQuery.mockResolvedValueOnce({ rowCount: 0, rows: [] });
    expect(await getEntitledFeatureFlagNames('u-1', 't-1', ['designer'])).toEqual([]);
    const sql = sqlOf()[0];
    expect(sql).toContain('LEFT JOIN apiome.licenses l ON l.id = ue.license_id AND l.enabled');
    expect(sql).toContain('lff.license_id = l.id');
    expect(sql).not.toContain('lff.license_id = ue.license_id');
  });
});
