/**
 * Deleting a workspace (RCU-7, #7811): it is stamped and its keys are revoked in one transaction,
 * no reader or guard lets anyone into it, and it can be restored inside the 30-day window.
 */

import { describe, test, expect, jest, beforeEach, afterEach } from '@jest/globals';

/** What a `pg` query answers, as far as these functions read it. */
type Result = { rows: unknown[]; rowCount?: number };

const mockQuery = jest.fn<(sql: string, params?: unknown[]) => Promise<Result>>();
const mockClientQuery = jest.fn<(sql: string, params?: unknown[]) => Promise<Result>>();
const mockRelease = jest.fn();
jest.mock('../lib/db/db', () => ({
  query: (sql: string, params?: unknown[]) => mockQuery(sql, params),
  connect: async () => ({ query: mockClientQuery, release: mockRelease }),
}));

import { deleteTenant, getDeletedTenants, restoreTenant } from '../lib/db/admin-helper';
import { isTenantMember, tenantSlug } from '../lib/auth/action-guard';
import { memberTenantsSql } from '../lib/db/member-tenants';
import { getTenantById, getTenantMembershipsForUser } from '../lib/db/helper';
import { tenantPurgeGraceDays } from '../lib/db/tenant-purge';

const flat = (sql: unknown) => String(sql).replace(/\s+/g, ' ').trim();
const statements = () => mockClientQuery.mock.calls.map(([sql]) => flat(sql));
const found = async (sql: string) =>
  flat(sql).startsWith('UPDATE apiome.tenants') ? { rowCount: 1, rows: [{ id: 't-1' }] } : { rowCount: 0, rows: [] };

beforeEach(() => {
  mockQuery.mockReset();
  mockClientQuery.mockReset();
  mockRelease.mockReset();
});

afterEach(() => {
  delete process.env.APIOME_TENANT_PURGE_GRACE_DAYS;
});

describe('deleteTenant', () => {
  test('stamps the workspace and revokes its API and MCP keys in one transaction', async () => {
    mockClientQuery.mockImplementation(found);

    expect(JSON.parse(await deleteTenant('t-1')).success).toBe(true);

    const [begin, stamp, apiKeys, mcpKeys, commit] = statements();
    expect([begin, commit]).toEqual(['BEGIN', 'COMMIT']);
    expect(stamp).toContain('SET deleted_at = CURRENT_TIMESTAMP, enabled = false, updated_at = CURRENT_TIMESTAMP');
    expect(apiKeys).toContain('UPDATE apiome.api_keys SET deleted_at = CURRENT_TIMESTAMP, enabled = false');
    expect(apiKeys).toContain('WHERE tenant_id = $1 AND deleted_at IS NULL');
    expect(mcpKeys).toContain('UPDATE apiome.mcp_api_keys SET revoked_at = CURRENT_TIMESTAMP');
    expect(mcpKeys).toContain('WHERE tenant_id = $1 AND revoked_at IS NULL');
    for (const call of mockClientQuery.mock.calls.slice(1, 4)) expect(call[1]).toEqual(['t-1']);
  });

  test('revokes nothing for a missing or already deleted workspace', async () => {
    mockClientQuery.mockResolvedValue({ rowCount: 0, rows: [] });

    expect(JSON.parse(await deleteTenant('t-gone')).error).toBe('Tenant not found or already deleted');
    expect(statements()).toEqual(['BEGIN', expect.stringMatching(/^UPDATE apiome\.tenants/), 'ROLLBACK']);
  });

  test('leaves the workspace live when a key cannot be revoked', async () => {
    const error = jest.spyOn(console, 'error').mockImplementation(() => undefined);
    mockClientQuery.mockImplementation(async (sql) => {
      if (sql.includes('mcp_api_keys')) throw new Error('boom');
      return found(sql);
    });

    expect(JSON.parse(await deleteTenant('t-1')).success).toBe(false);
    expect(statements()).toContain('ROLLBACK');
    expect(statements()).not.toContain('COMMIT');
    error.mockRestore();
  });
});

describe('restoreTenant', () => {
  test('clears the stamp, enables the workspace and revokes keys that are still live', async () => {
    mockClientQuery.mockImplementation(found);

    expect(JSON.parse(await restoreTenant('t-1')).success).toBe(true);

    const [, restore, apiKeys, mcpKeys, commit] = statements();
    expect(restore).toContain('SET deleted_at = NULL, enabled = true, updated_at = CURRENT_TIMESTAMP');
    expect(restore).toContain('deleted_at > CURRENT_TIMESTAMP - make_interval(days => $2::int)');
    expect(mockClientQuery.mock.calls[1][1]).toEqual(['t-1', 30]);
    // A workspace whose files are already deleted is not restored.
    expect(restore).toContain('NOT EXISTS (SELECT 1 FROM apiome.document_tenant_purges p WHERE p.tenant_id = tenants.id)');
    // Nor one that is being purged (#7782).
    expect(restore).toContain('NOT EXISTS (SELECT 1 FROM apiome.tenant_purges g WHERE g.tenant_id = tenants.id)');
    // Keys of a workspace deleted some other way do not come back to life.
    expect(apiKeys).toContain('UPDATE apiome.api_keys SET deleted_at = CURRENT_TIMESTAMP, enabled = false');
    expect(apiKeys).toContain('WHERE tenant_id = $1 AND deleted_at IS NULL');
    expect(mcpKeys).toContain('UPDATE apiome.mcp_api_keys SET revoked_at = CURRENT_TIMESTAMP');
    expect(mcpKeys).toContain('WHERE tenant_id = $1 AND revoked_at IS NULL');
    expect(commit).toBe('COMMIT');
  });

  test('refuses a live workspace or one past its window', async () => {
    mockClientQuery.mockResolvedValue({ rowCount: 0, rows: [] });

    expect(JSON.parse(await restoreTenant('t-1'))).toEqual({
      success: false,
      error: 'Tenant is not deleted, or its restore window has ended',
    });
    expect(statements()).toContain('ROLLBACK');
  });
});

describe('getDeletedTenants', () => {
  test('lists only deleted workspaces, with the waiting period that is set', async () => {
    process.env.APIOME_TENANT_PURGE_GRACE_DAYS = '45';
    mockQuery.mockResolvedValue({ rows: [{ id: 't-1', cursor_ts: '2026-12-01T00:00:00Z', cursor_id: 't-1' }] });

    const data = JSON.parse(await getDeletedTenants());

    expect(data).toEqual(expect.objectContaining({ success: true, purgeAfterDays: 45, hasMore: false }));
    expect(data.tenants).toEqual([{ id: 't-1' }]);
    expect(flat(mockQuery.mock.calls[0][0])).toContain('WHERE t.deleted_at IS NOT NULL');
    expect(mockQuery.mock.calls[0][1]?.[0]).toBe(45);
    expect(flat(mockQuery.mock.calls[0][0])).toContain(
      'AND NOT EXISTS (SELECT 1 FROM apiome.document_tenant_purges p WHERE p.tenant_id = t.id) ' +
        'AND NOT EXISTS (SELECT 1 FROM apiome.tenant_purges g WHERE g.tenant_id = t.id) AS restorable',
    );
  });
});

describe('tenantPurgeGraceDays', () => {
  test.each([
    [undefined, 30],
    ['', 30],
    ['0', 30],
    ['-3', 30],
    ['1.5', 30],
    ['soon', 30],
    ['1', 1],
    ['90', 90],
  ])('reads %p as %p days', (value, days) => {
    expect(tenantPurgeGraceDays(value)).toBe(days);
  });
});

describe('readers of a deleted workspace', () => {
  test('the shared action guard lets nobody into one', async () => {
    mockQuery.mockResolvedValue({ rows: [] });

    expect(await isTenantMember('t-1', 'u-1')).toBe(false);
    expect(await tenantSlug('t-1')).toBeNull();

    for (const [sql] of mockQuery.mock.calls) expect(flat(sql)).toContain('t.deleted_at IS NULL AND t.enabled');
  });

  test('the current tenant of a session is picked only from live workspaces', async () => {
    mockQuery.mockResolvedValue({ rows: [] });

    await getTenantMembershipsForUser('u-1');
    await getTenantById('t-1');

    for (const [sql] of mockQuery.mock.calls) expect(flat(sql)).toMatch(/deleted_at IS NULL/);
    expect(flat(memberTenantsSql())).toContain('mt.deleted_at IS NULL AND mt.enabled');
  });
});
