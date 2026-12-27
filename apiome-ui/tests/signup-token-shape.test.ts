/**
 * Sign-up tokens that are no UUID (RCU-24, #7828): both tables key on a `uuid` column, so any other
 * text made PostgreSQL throw and the caller answer 500. They are refused before the query, like an
 * expired token.
 */

const mockQuery = jest.fn();

jest.mock('../lib/db/db', () => ({ query: (...args: unknown[]) => mockQuery(...args) }));

import { consumeAuthOneTimeCode, getOauthSignupPendingById } from '../lib/db/oauth-signup';

beforeEach(() => {
  mockQuery.mockReset();
  // What PostgreSQL answers for `WHERE id = 'abc'` on a uuid column.
  mockQuery.mockRejectedValue(new Error('invalid input syntax for type uuid: "abc"'));
});

describe.each(['abc', '', "0c6f3a52-5d0e-4a4b-9a52-6c1f8e0a0020' OR 1=1"])('the token %p', (token) => {
  it('is no pending sign-up', async () => {
    await expect(getOauthSignupPendingById(token)).resolves.toBeNull();
    expect(mockQuery).not.toHaveBeenCalled();
  });

  it('is no one-time code', async () => {
    await expect(consumeAuthOneTimeCode(token)).resolves.toBeNull();
    expect(mockQuery).not.toHaveBeenCalled();
  });
});

it('still looks a well-formed token up', async () => {
  mockQuery.mockResolvedValue({ rowCount: 0, rows: [] });
  await expect(getOauthSignupPendingById('0c6f3a52-5d0e-4a4b-9a52-6c1f8e0a0020')).resolves.toBeNull();
  expect(mockQuery).toHaveBeenCalledTimes(1);
});
