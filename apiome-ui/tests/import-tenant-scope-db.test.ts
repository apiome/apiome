/**
 * @jest-environment node
 *
 * The import pipeline's workspace checks against a real PostgreSQL (RCU-67, #7871).
 *
 * `tests/import-transaction-project-tenant.test.ts` pins the SQL these checks send; only a real
 * database proves the predicate itself — the right columns, the tenant match and the
 * `deleted_at` / no-version conditions. Covers RCU-29 (#7833: an import never writes into another
 * workspace's project) and the staged-project check (#7871: a new-project wizard import can write
 * its version into the project it just staged, and nothing else).
 *
 * Skipped unless `TENANT_SCOPE_TEST_DATABASE_URL` names a migrated database (required in CI):
 *
 *   createdb apiome_scope
 *   node apiome-db/dist/cli.js migrate --database-url postgresql://localhost:5432/apiome_scope
 *   TENANT_SCOPE_TEST_DATABASE_URL=postgresql://localhost:5432/apiome_scope \
 *     yarn workspace apiome-ui jest tests/import-tenant-scope-db.test.ts
 *
 * The suite creates its own workspaces, user and projects and removes everything it wrote.
 */

import { randomUUID } from 'crypto';
import { afterAll, beforeAll, expect, jest, test } from '@jest/globals';
import { databaseSuite } from './helpers/database-suite';

const { url: DATABASE_URL, describeDb } = databaseSuite('TENANT_SCOPE_TEST_DATABASE_URL');

jest.mock('../lib/db/plan-entitlements', () => ({
  getPlanBlockMessageForNewProject: jest.fn(async () => null),
  getPlanBlockMessageForNewVersion: jest.fn(async () => null),
}));

type Transaction = typeof import('../lib/db/import-transaction');
type Client = { query: (sql: string, params?: unknown[]) => Promise<{ rows: Record<string, unknown>[] }>; release: () => void };
type Pool = {
  query: Client['query'];
  connect: () => Promise<Client>;
  end: () => Promise<void>;
};

const RUN = randomUUID().slice(0, 8);
const USER = randomUUID();
/** Workspace A imports; workspace B owns the project A must never reach. */
const TENANT_A = randomUUID();
const TENANT_B = randomUUID();

describeDb('import workspace checks against PostgreSQL (#7833, #7871)', () => {
  let tx: Transaction;
  let pool: Pool;
  /** A live project of workspace B. */
  let projectOfB: string;

  /**
   * Run `work` inside a transaction that is always rolled back, so a test leaves nothing behind.
   *
   * @param work Receives the transaction client.
   * @returns Whatever `work` returns.
   */
  async function rolledBack<T>(work: (client: Client) => Promise<T>): Promise<T> {
    const client = await pool.connect();
    try {
      await client.query('BEGIN');
      return await work(client);
    } finally {
      await client.query('ROLLBACK');
      client.release();
    }
  }

  /**
   * Create a project the way an import does.
   *
   * @param client The transaction client.
   * @param tenantId The owning workspace.
   * @param pending Stage it (hidden) like a transaction-mode import.
   * @returns The new project's id.
   */
  async function createProject(client: Client, tenantId: string, pending: boolean): Promise<string> {
    const slug = `scope-${randomUUID().slice(0, 8)}`;
    const res = JSON.parse(
      await tx.createProjectTx(client as never, tenantId, USER, slug, '', slug, undefined, { pending }),
    );
    expect(res.success).toBe(true);
    return res.project.id as string;
  }

  /**
   * Count the versions of a project, whatever their state.
   *
   * @param client The transaction client.
   * @param projectId The project id.
   * @returns The number of `apiome.versions` rows.
   */
  async function versionCount(client: Client, projectId: string): Promise<number> {
    const { rows } = await client.query('SELECT count(*)::int AS n FROM apiome.versions WHERE project_id = $1', [projectId]);
    return rows[0].n as number;
  }

  beforeAll(async () => {
    process.env.DATABASE_URL = DATABASE_URL;
    jest.resetModules();
    /* eslint-disable @typescript-eslint/no-require-imports */
    tx = require('../lib/db/import-transaction');
    pool = require('../lib/db/db');
    /* eslint-enable @typescript-eslint/no-require-imports */
    await pool.query(`INSERT INTO apiome.users (id, name, email, password) VALUES ($1, 'Scope test', $2, 'x')`, [
      USER,
      `scope-${RUN}@example.test`,
    ]);
    for (const [id, label] of [[TENANT_A, 'a'], [TENANT_B, 'b']]) {
      await pool.query(`INSERT INTO apiome.tenants (id, name, slug) VALUES ($1, 'Scope test', $2)`, [id, `scope-${label}-${RUN}`]);
      await pool.query(`INSERT INTO apiome.tenant_users (tenant_id, user_id) VALUES ($1, $2)`, [id, USER]);
    }
    const { rows } = await pool.query(
      `INSERT INTO apiome.projects (tenant_id, creator_id, name, slug) VALUES ($1, $2, 'Scope B', $3) RETURNING id`,
      [TENANT_B, USER, `scope-b-${RUN}`],
    );
    projectOfB = rows[0].id as string;
  });

  afterAll(async () => {
    const projects = 'SELECT id FROM apiome.projects WHERE tenant_id = ANY($1::uuid[])';
    await pool.query(`DELETE FROM apiome.versions WHERE project_id IN (${projects})`, [[TENANT_A, TENANT_B]]);
    await pool.query(`DELETE FROM apiome.projects WHERE tenant_id = ANY($1::uuid[])`, [[TENANT_A, TENANT_B]]);
    await pool.query(`DELETE FROM apiome.tenant_users WHERE tenant_id = ANY($1::uuid[])`, [[TENANT_A, TENANT_B]]);
    await pool.query(`DELETE FROM apiome.tenants WHERE id = ANY($1::uuid[])`, [[TENANT_A, TENANT_B]]);
    await pool.query(`DELETE FROM apiome.users WHERE id = $1`, [USER]);
    await pool.end();
  });

  test('a live project belongs only to its own workspace', async () => {
    await expect(tx.isProjectInTenantTx(pool as never, projectOfB, TENANT_B)).resolves.toBe(true);
    await expect(tx.isProjectInTenantTx(pool as never, projectOfB, TENANT_A)).resolves.toBe(false);
    await expect(tx.isImportTargetProjectInTenant(projectOfB, TENANT_B)).resolves.toBe(true);
    await expect(tx.isImportTargetProjectInTenant(projectOfB, TENANT_A)).resolves.toBe(false);
  });

  test("an import of workspace A writes no version into workspace B's project", async () => {
    await rolledBack(async (client) => {
      for (const opts of [{ tenantId: TENANT_A }, { tenantId: TENANT_A, pending: true, stagedProject: true }]) {
        const res = JSON.parse(await tx.createVersionTx(client as never, projectOfB, USER, '1.0.0', '', '', opts));
        expect(res).toEqual({ success: false, error: 'Project not found' });
      }
      expect(await versionCount(client, projectOfB)).toBe(0);
    });
  });

  test('a new-project import writes its staged version into the project it just staged', async () => {
    await rolledBack(async (client) => {
      const staged = await createProject(client, TENANT_A, true);
      await expect(tx.isProjectInTenantTx(client as never, staged, TENANT_A)).resolves.toBe(false);
      await expect(tx.isStagedProjectInTenantTx(client as never, staged, TENANT_A)).resolves.toBe(true);
      await expect(tx.isStagedProjectInTenantTx(client as never, staged, TENANT_B)).resolves.toBe(false);

      const opts = { tenantId: TENANT_A, pending: true, stagedProject: true };
      const res = JSON.parse(await tx.createVersionTx(client as never, staged, USER, '1.0.0', '', '', opts));
      expect(res.success).toBe(true);
      expect(await versionCount(client, staged)).toBe(1);
    });
  });

  test('the staged check refuses a live project and a deleted project that has a version', async () => {
    await rolledBack(async (client) => {
      const live = await createProject(client, TENANT_A, false);
      await expect(tx.isStagedProjectInTenantTx(client as never, live, TENANT_A)).resolves.toBe(false);

      const res = JSON.parse(await tx.createVersionTx(client as never, live, USER, '1.0.0', '', '', { tenantId: TENANT_A }));
      expect(res.success).toBe(true);
      await client.query('UPDATE apiome.projects SET deleted_at = CURRENT_TIMESTAMP WHERE id = $1', [live]);
      await expect(tx.isStagedProjectInTenantTx(client as never, live, TENANT_A)).resolves.toBe(false);
    });
  });
});
