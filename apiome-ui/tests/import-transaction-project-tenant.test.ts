/**
 * RCU-29 (#7833): an import never reads from or writes to another workspace's project.
 *
 * `isImportTargetProjectInTenant` is the `startImport` action's check; `createVersionTx` refuses a
 * project outside the importing workspace on its own, so the helper is safe without the action.
 */

import { describe, test, expect, jest, beforeEach } from '@jest/globals';

const mockPoolQuery = jest.fn<(...args: unknown[]) => Promise<{ rows: unknown[] }>>(async () => ({ rows: [] }));
jest.mock('../lib/db/db', () => ({ query: (...args: unknown[]) => mockPoolQuery(...args) }));
jest.mock('../lib/db/plan-entitlements', () => ({
  getPlanBlockMessageForNewProject: jest.fn(async () => null),
  getPlanBlockMessageForNewVersion: jest.fn(async () => null),
}));

import { createVersionTx, isImportTargetProjectInTenant, isProjectInTenantTx } from '../lib/db/import-transaction';

const PROJECT = '11111111-1111-4111-8111-111111111111';
const TENANT_A = '22222222-2222-4222-8222-222222222222';

/** A client whose project check returns `projectRows`; every other query returns one version row. */
function client(projectRows: unknown[]) {
  const query = jest.fn<(sql: string, params?: unknown[]) => Promise<{ rows: unknown[] }>>(async (sql) =>
    /^SELECT 1 FROM apiome\.projects/.test(sql.trim()) ? { rows: projectRows } : { rows: [{ id: 'v-1' }] },
  );
  return { query, release: jest.fn() };
}

beforeEach(() => mockPoolQuery.mockReset().mockImplementation(async () => ({ rows: [] })));

describe('isProjectInTenantTx', () => {
  test('matches on project, tenant and not deleted', async () => {
    const c = client([{}]);
    await expect(isProjectInTenantTx(c, PROJECT, TENANT_A)).resolves.toBe(true);
    const [sql, params] = c.query.mock.calls[0];
    expect(sql).toMatch(/id = \$1 AND tenant_id = \$2 AND deleted_at IS NULL/);
    expect(params).toEqual([PROJECT, TENANT_A]);
  });

  test('no row means another workspace’s (or a missing) project', async () => {
    await expect(isProjectInTenantTx(client([]), PROJECT, TENANT_A)).resolves.toBe(false);
  });
});

describe('isImportTargetProjectInTenant', () => {
  test('asks the pool with the trimmed ids', async () => {
    mockPoolQuery.mockImplementation(async () => ({ rows: [{}] }));
    await expect(isImportTargetProjectInTenant(` ${PROJECT} `, TENANT_A)).resolves.toBe(true);
    expect(mockPoolQuery.mock.calls[0][1]).toEqual([PROJECT, TENANT_A]);
  });

  test('refuses a project of another workspace', async () => {
    await expect(isImportTargetProjectInTenant(PROJECT, TENANT_A)).resolves.toBe(false);
  });

  test.each([
    ['a malformed project id', 'not-a-uuid', TENANT_A],
    ['a malformed tenant id', PROJECT, 'tenant-a'],
    ['an empty project id', '', TENANT_A],
  ])('refuses %s without querying', async (_label, projectId, tenantId) => {
    await expect(isImportTargetProjectInTenant(projectId, tenantId)).resolves.toBe(false);
    expect(mockPoolQuery).not.toHaveBeenCalled();
  });
});

describe('createVersionTx', () => {
  test('inserts nothing into another workspace’s project', async () => {
    const c = client([]);
    const res = JSON.parse(await createVersionTx(c, PROJECT, 'user-1', '1.0.0', '', '', { tenantId: TENANT_A }));
    expect(res).toEqual({ success: false, error: 'Project not found' });
    expect(c.query.mock.calls.some(([sql]) => /INSERT INTO apiome\.versions/.test(sql))).toBe(false);
  });

  test('inserts into a project of the importing workspace', async () => {
    const c = client([{}]);
    const res = JSON.parse(await createVersionTx(c, PROJECT, 'user-1', '1.0.0', '', '', { tenantId: TENANT_A }));
    expect(res).toEqual({ success: true, version: { id: 'v-1' } });
    expect(c.query.mock.calls[0][1]).toEqual([PROJECT, TENANT_A]);
  });
});
