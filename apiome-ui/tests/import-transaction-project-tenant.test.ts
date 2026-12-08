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

import {
  createVersionTx,
  isImportTargetProjectInTenant,
  isProjectInTenantTx,
  isStagedProjectInTenantTx,
} from '../lib/db/import-transaction';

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

/**
 * RCU-67 (#7871): a transaction-mode import into a new project stages the project hidden
 * (`deleted_at` set), so the live-project check above refused it and every new-project wizard
 * import answered "Project not found". The staged check sees it — and only it.
 */
describe('isStagedProjectInTenantTx', () => {
  test('matches a hidden project of the workspace that has no version yet', async () => {
    const c = client([{}]);
    await expect(isStagedProjectInTenantTx(c, PROJECT, TENANT_A)).resolves.toBe(true);
    const [sql, params] = c.query.mock.calls[0];
    expect(sql).toMatch(/p\.id = \$1 AND p\.tenant_id = \$2 AND p\.deleted_at IS NOT NULL/);
    expect(sql).toMatch(/NOT EXISTS \(SELECT 1 FROM apiome\.versions v WHERE v\.project_id = p\.id\)/);
    expect(params).toEqual([PROJECT, TENANT_A]);
  });

  test('no row means another workspace’s, a live, or a used project', async () => {
    await expect(isStagedProjectInTenantTx(client([]), PROJECT, TENANT_A)).resolves.toBe(false);
  });
});

describe('createVersionTx for a project the import staged', () => {
  const STAGED = { tenantId: TENANT_A, pending: true, stagedProject: true };

  test('inserts the staged version into the staged project', async () => {
    const c = client([{}]);
    const res = JSON.parse(await createVersionTx(c, PROJECT, 'user-1', '1.0.0', '', '', STAGED));
    expect(res).toEqual({ success: true, version: { id: 'v-1' } });
    expect(c.query.mock.calls[0][0]).toMatch(/p\.deleted_at IS NOT NULL/);
    expect(c.query.mock.calls[0][1]).toEqual([PROJECT, TENANT_A]);
  });

  test('still refuses a staged project of another workspace', async () => {
    const c = client([]);
    const res = JSON.parse(await createVersionTx(c, PROJECT, 'user-1', '1.0.0', '', '', STAGED));
    expect(res).toEqual({ success: false, error: 'Project not found' });
    expect(c.query.mock.calls.some(([sql]) => /INSERT INTO apiome\.versions/.test(sql))).toBe(false);
  });

  test('ignores stagedProject on a live (not pending) import', async () => {
    const c = client([{}]);
    await createVersionTx(c, PROJECT, 'user-1', '1.0.0', '', '', { tenantId: TENANT_A, stagedProject: true });
    expect(c.query.mock.calls[0][0]).toMatch(/deleted_at IS NULL/);
  });
});
