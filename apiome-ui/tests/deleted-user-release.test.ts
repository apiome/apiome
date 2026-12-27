/**
 * Deleting a user goes through `apiome.soft_delete_user` (V516, #7776, #7808), which releases
 * the email address, phone number and sign-in identities and removes memberships and license
 * (apiome-db's `soft-delete-user*.test.ts` check that against PostgreSQL). A deleted account never counts as an existing one: signing up again with the
 * address works. A disabled one does, and the refusal says so.
 */

const mockQuery = jest.fn();
jest.mock('../lib/db/db', () => ({
  query: (...args: unknown[]) => mockQuery(...args),
}));
jest.mock('../lib/db/credential-account', () => ({ upsertCredentialAccountPassword: jest.fn() }));

import { createUser, deleteUser } from '../lib/db/admin-helper';

const PASSWORD_HASH = '$2b$10$' + 'x'.repeat(53);

beforeEach(() => {
  mockQuery.mockReset();
});

describe('createUser', () => {
  it('only treats a live account as already holding the address', async () => {
    mockQuery
      .mockResolvedValueOnce({ rowCount: 0, rows: [] })
      .mockResolvedValueOnce({ rowCount: 1, rows: [{ id: 'u-new', email: 'ada@example.com' }] });
    const result = JSON.parse(await createUser('Ada', 'ada@example.com', PASSWORD_HASH, false));
    expect(result.success).toBe(true);
    expect(mockQuery.mock.calls[0][0]).toBe(
      'SELECT id, enabled FROM apiome.users WHERE lower(email) = lower($1) AND deleted_at IS NULL'
    );
  });

  it.each([
    ['a disabled', false, 'This account is disabled'],
    ['an enabled', true, 'User with this email already exists'],
  ])('refuses the address of %s account before inserting', async (_label, enabled, error) => {
    mockQuery.mockResolvedValueOnce({ rowCount: 1, rows: [{ id: 'u-1', enabled }] });
    const result = JSON.parse(await createUser('Ada', 'ada@example.com', PASSWORD_HASH, false));
    expect(result).toEqual({ success: false, error });
    expect(mockQuery).toHaveBeenCalledTimes(1);
  });
});

describe('deleteUser', () => {
  it('deletes through the shared database function, in one statement', async () => {
    mockQuery.mockResolvedValue({ rowCount: 1, rows: [{ deleted: true }] });
    expect(JSON.parse(await deleteUser('u-1')).success).toBe(true);
    expect(mockQuery.mock.calls).toEqual([['SELECT apiome.soft_delete_user($1) AS deleted', ['u-1']]]);
  });

  it('reports an unknown or already deleted user', async () => {
    mockQuery.mockResolvedValue({ rowCount: 1, rows: [{ deleted: false }] });
    expect(JSON.parse(await deleteUser('u-gone'))).toEqual({
      success: false,
      error: 'User not found or already deleted',
    });
  });

  it('says which tenant the user is the only administrator of', async () => {
    const error = jest.spyOn(console, 'error').mockImplementation(() => undefined);
    const refusal = 'This user is the only administrator of Acme (acme).';
    mockQuery.mockRejectedValue(Object.assign(new Error(refusal), { code: '55000' }));
    expect(JSON.parse(await deleteUser('u-1'))).toEqual({ success: false, error: refusal });
    error.mockRestore();
  });

  it('reports a database failure', async () => {
    const error = jest.spyOn(console, 'error').mockImplementation(() => undefined);
    mockQuery.mockRejectedValue(new Error('boom'));
    expect(JSON.parse(await deleteUser('u-1'))).toEqual({ success: false, error: 'boom' });
    error.mockRestore();
  });
});
