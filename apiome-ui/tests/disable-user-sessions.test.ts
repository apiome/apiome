/**
 * RCU-1 (#7805): disabling a user ends their sessions at once, in the same transaction as the update,
 * and a session for a disabled, deleted or missing account is never honoured by the server read.
 */

const mockQuery = jest.fn();
const mockClientQuery = jest.fn();
const mockRelease = jest.fn();
jest.mock('../lib/db/db', () => ({
  query: (...args: unknown[]) => mockQuery(...args),
  connect: async () => ({ query: mockClientQuery, release: mockRelease }),
}));
jest.mock('../lib/db/credential-account', () => ({ upsertCredentialAccountPassword: jest.fn() }));

import { updateUser } from '../lib/db/admin-helper';
import { isAccountUsable, readAccountState } from '../lib/auth/account-state';

const sqlOf = (mock: jest.Mock) => mock.mock.calls.map(([sql]) => String(sql).replace(/\s+/g, ' ').trim());

const updatedRow = { id: 'u-1', name: 'Ada', email: 'ada@example.com', verified: true, enabled: false };

beforeEach(() => {
  mockQuery.mockReset();
  mockClientQuery.mockReset();
  mockRelease.mockReset();
});

describe('updateUser', () => {
  it('disabling a user deletes their sessions in the same transaction', async () => {
    mockClientQuery.mockImplementation(async (sql: string) =>
      sql.includes('UPDATE apiome.users') ? { rowCount: 1, rows: [updatedRow] } : { rowCount: 0, rows: [] }
    );
    const result = JSON.parse(await updateUser('u-1', { enabled: false }));
    expect(result).toEqual(expect.objectContaining({ success: true, user: updatedRow }));

    const statements = sqlOf(mockClientQuery);
    expect(statements[0]).toBe('BEGIN');
    expect(statements[1]).toMatch(/^UPDATE apiome\.users SET enabled = \$1, updated_at = CURRENT_TIMESTAMP WHERE id = \$2 AND deleted_at IS NULL/);
    expect(statements.slice(2)).toEqual(['DELETE FROM apiome.session WHERE "userId" = $1', 'COMMIT']);
    expect(mockClientQuery.mock.calls[2][1]).toEqual(['u-1']);
    expect(mockRelease).toHaveBeenCalledTimes(1);
  });

  it.each([
    ['enabling', { enabled: true }],
    ['verifying', { verified: true }],
    ['renaming', { name: 'Ada L.' }],
    ['granting suite access', { suite_access: true }],
  ])('%s a user keeps their sessions', async (_label, updates) => {
    mockClientQuery.mockImplementation(async (sql: string) =>
      sql.includes('UPDATE apiome.users') ? { rowCount: 1, rows: [updatedRow] } : { rowCount: 0, rows: [] }
    );
    expect(JSON.parse(await updateUser('u-1', updates)).success).toBe(true);
    expect(sqlOf(mockClientQuery).some((sql) => sql.includes('apiome.session'))).toBe(false);
    expect(sqlOf(mockClientQuery).at(-1)).toBe('COMMIT');
  });

  it('touches no sessions for an unknown or deleted user', async () => {
    mockClientQuery.mockResolvedValue({ rowCount: 0, rows: [] });
    const result = JSON.parse(await updateUser('u-gone', { enabled: false }));
    expect(result).toEqual(expect.objectContaining({ success: false, error: 'User not found or already deleted' }));
    expect(sqlOf(mockClientQuery)).toEqual(['BEGIN', expect.stringMatching(/^UPDATE apiome\.users/), 'ROLLBACK']);
    expect(mockRelease).toHaveBeenCalledTimes(1);
  });

  it('leaves the account enabled when ending its sessions fails', async () => {
    const error = jest.spyOn(console, 'error').mockImplementation(() => undefined);
    mockClientQuery.mockImplementation(async (sql: string) => {
      if (sql.includes('UPDATE apiome.users')) return { rowCount: 1, rows: [updatedRow] };
      if (sql.includes('apiome.session')) throw new Error('boom');
      return { rowCount: 0, rows: [] };
    });
    expect(JSON.parse(await updateUser('u-1', { enabled: false }))).toEqual(
      expect.objectContaining({ success: false, error: 'boom' })
    );
    expect(sqlOf(mockClientQuery)).toContain('ROLLBACK');
    expect(sqlOf(mockClientQuery)).not.toContain('COMMIT');
    expect(mockRelease).toHaveBeenCalledTimes(1);
    error.mockRestore();
  });

  it('opens no transaction when nothing is to change', async () => {
    expect(JSON.parse(await updateUser('u-1', {}))).toEqual(
      expect.objectContaining({ success: false, error: 'No updates provided' })
    );
    expect(mockClientQuery).not.toHaveBeenCalled();
  });
});

describe('readAccountState / isAccountUsable', () => {
  it('reads enabled, deleted_at and twoFactorEnabled for the user', async () => {
    mockQuery.mockResolvedValue({ rowCount: 1, rows: [{ enabled: false, deleted_at: null, twoFactorEnabled: true }] });
    expect(await readAccountState('u-1')).toEqual({ enabled: false, deleted: false, twoFactorEnabled: true });
    expect(mockQuery).toHaveBeenCalledWith(
      'SELECT enabled, deleted_at, "twoFactorEnabled" FROM apiome.users WHERE id = $1',
      ['u-1']
    );
  });

  it('answers null for an unknown user', async () => {
    mockQuery.mockResolvedValue({ rowCount: 0, rows: [] });
    expect(await readAccountState('u-gone')).toBeNull();
  });

  it('only an existing, enabled, live account is usable', () => {
    expect(isAccountUsable({ enabled: true, deleted: false })).toBe(true);
    expect(isAccountUsable({ enabled: false, deleted: false })).toBe(false);
    expect(isAccountUsable({ enabled: true, deleted: true })).toBe(false);
    expect(isAccountUsable(null)).toBe(false);
  });
});
