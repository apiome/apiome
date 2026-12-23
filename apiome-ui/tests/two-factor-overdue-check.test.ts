/**
 * RCU-21 (#7825): the two-factor enforcement check behind `session.twoFactorOverdue`.
 *
 * `isTwoFactorOverdue` fails **closed** — a lookup error answers "overdue", so the session is
 * refused rather than let through — and skips the read for an account that already has two-factor
 * on. The read it runs counts administrator seats as well as member rows.
 */

import { beforeEach, describe, expect, jest, test } from '@jest/globals';

jest.mock('../lib/db/db', () => ({ query: jest.fn() }));
jest.mock('next/headers', () => ({
  headers: jest.fn(async () => {
    throw new Error('outside a request');
  }),
}));

import * as dbModule from '../lib/db/db';
import { isTwoFactorOverdue, readTwoFactorRequirement } from '../lib/auth/two-factor-requirement';

const db = dbModule as unknown as { query: jest.Mock };
const NOW = new Date('2026-10-23T12:00:00Z');

beforeEach(() => {
  db.query.mockReset();
});

describe('isTwoFactorOverdue', () => {
  test('is true once the earliest deadline has passed', async () => {
    db.query.mockResolvedValue({ rows: [{ tenant_name: 'Acme', due_at: '2026-10-20T12:00:00Z' }] } as never);
    await expect(isTwoFactorOverdue('u-1', false, NOW)).resolves.toBe(true);
  });

  test('is false inside the grace period and when nothing is owed', async () => {
    db.query.mockResolvedValue({ rows: [{ tenant_name: 'Acme', due_at: '2026-10-25T12:00:00Z' }] } as never);
    await expect(isTwoFactorOverdue('u-1', false, NOW)).resolves.toBe(false);
    db.query.mockResolvedValue({ rows: [] } as never);
    await expect(isTwoFactorOverdue('u-1', false, NOW)).resolves.toBe(false);
  });

  test('fails closed: a lookup error counts as overdue', async () => {
    const consoleError = jest.spyOn(console, 'error').mockImplementation(() => undefined);
    db.query.mockRejectedValue(new Error('db down') as never);
    await expect(isTwoFactorOverdue('u-1', false, NOW)).resolves.toBe(true);
    expect(consoleError).toHaveBeenCalled();
    consoleError.mockRestore();
  });

  test('an enrolled account owes nothing and is not looked up', async () => {
    await expect(isTwoFactorOverdue('u-1', true, NOW)).resolves.toBe(false);
    expect(db.query).not.toHaveBeenCalled();
  });

  test('the read counts administrator seats as well as active member rows', async () => {
    db.query.mockResolvedValue({ rows: [] } as never);
    await readTwoFactorRequirement('u-1', NOW);
    const sql = String(db.query.mock.calls[0][0]);
    expect(sql).toContain('apiome.tenant_users mu');
    expect(sql).toContain("mu.status = 'active'");
    expect(sql).toContain('apiome.tenant_administrators ma');
    expect(sql).toContain('ma.user_id = $1');
  });
});
