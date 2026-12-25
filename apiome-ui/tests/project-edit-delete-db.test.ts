/**
 * @jest-environment node
 *
 * Permanent delete and the Edit project save against a real PostgreSQL (RCU-34, #7838).
 *
 * The defects were rules only the database knows: `version_branches` and `merge_sessions` refuse to
 * let their versions go, audit rows refuse for good, and `metadata = $5` replaced a whole column.
 * `tests/db-helper.test.ts` pins the statements; this suite proves them on the migrated schema.
 *
 * Skipped unless `PROJECT_WRITES_TEST_DATABASE_URL` names a migrated database (required in CI):
 *
 *   createdb apiome_projects
 *   node apiome-db/dist/cli.js migrate --database-url postgresql://localhost:5432/apiome_projects
 *   PROJECT_WRITES_TEST_DATABASE_URL=postgresql://localhost:5432/apiome_projects \
 *     yarn workspace apiome-ui jest tests/project-edit-delete-db.test.ts
 *
 * The suite creates its own workspace, user and projects and removes everything it wrote.
 */

import { randomUUID } from 'crypto';
import { afterAll, beforeAll, expect, jest, test } from '@jest/globals';
import { databaseSuite } from './helpers/database-suite';

const { url: DATABASE_URL, describeDb } = databaseSuite('PROJECT_WRITES_TEST_DATABASE_URL');

const RUN = randomUUID().slice(0, 8);
const mockUser = randomUUID();
const mockTenant = randomUUID();

// Who may write is `project-access`'s own suite; here the caller is always allowed.
jest.mock('../lib/db/project-access', () => ({
  authorizeProjectAction: jest.fn(async () => ({ ok: true, userId: mockUser, tenantId: mockTenant })),
}));

type Helper = typeof import('../lib/db/helper');
type Row = Record<string, unknown>;
type Pool = {
  query: (sql: string, params?: unknown[]) => Promise<{ rows: Row[] }>;
  end: () => Promise<void>;
};

describeDb('project edit and permanent delete against PostgreSQL (#7838)', () => {
  let helper: Helper;
  let pool: Pool;

  /**
   * Insert one row and return its id.
   *
   * @param table The table, without its schema.
   * @param values The columns to set.
   * @returns The new row's id.
   */
  async function insert(table: string, values: Row): Promise<string> {
    const columns = Object.keys(values);
    const { rows } = await pool.query(
      `INSERT INTO apiome.${table} (${columns.join(', ')})
       VALUES (${columns.map((_, i) => `$${i + 1}`).join(', ')}) RETURNING id`,
      Object.values(values),
    );
    return rows[0].id as string;
  }

  /**
   * Create a project with one version that holds a class and a property.
   *
   * @param extra Columns to set on the project besides the required ones.
   * @returns The project's and version's ids.
   */
  async function createProject(extra: Row = {}): Promise<{ projectId: string; versionId: string }> {
    const slug = `writes-${randomUUID().slice(0, 8)}`;
    const projectId = await insert('projects', {
      tenant_id: mockTenant,
      creator_id: mockUser,
      name: slug,
      slug,
      ...extra,
    });
    const versionId = await insert('versions', {
      project_id: projectId,
      creator_id: mockUser,
      version_id: '1.0.0',
      description: '',
    });
    const classId = await insert('classes', { version_id: versionId, name: 'Pet', schema: '{"type":"object"}' });
    const propertyId = await insert('properties', { project_id: projectId, name: 'name', data: '{"type":"string"}' });
    await insert('class_properties', { class_id: classId, property_id: propertyId, name: 'name', data: '{"type":"string"}' });
    return { projectId, versionId };
  }

  /**
   * Move a project to Deleted.
   *
   * @param projectId The project.
   */
  async function softDelete(projectId: string): Promise<void> {
    expect(JSON.parse(await helper.deleteProject(projectId)).success).toBe(true);
  }

  /**
   * Whether a project row exists, in any state.
   *
   * @param projectId The project.
   * @returns `true` while the row exists.
   */
  async function exists(projectId: string): Promise<boolean> {
    return (await pool.query('SELECT 1 FROM apiome.projects WHERE id = $1', [projectId])).rows.length > 0;
  }

  /**
   * A project's stored metadata.
   *
   * @param projectId The project.
   * @returns The `metadata` column.
   */
  async function metadataOf(projectId: string): Promise<Row> {
    return (await pool.query('SELECT metadata FROM apiome.projects WHERE id = $1', [projectId])).rows[0].metadata as Row;
  }

  beforeAll(async () => {
    process.env.DATABASE_URL = DATABASE_URL;
    jest.resetModules();
    /* eslint-disable @typescript-eslint/no-require-imports */
    helper = require('../lib/db/helper');
    pool = require('../lib/db/db');
    /* eslint-enable @typescript-eslint/no-require-imports */
    await pool.query(`INSERT INTO apiome.users (id, name, email, password) VALUES ($1, 'Writes test', $2, 'x')`, [
      mockUser,
      `writes-${RUN}@example.test`,
    ]);
    await pool.query(`INSERT INTO apiome.tenants (id, name, slug) VALUES ($1, 'Writes test', $2)`, [
      mockTenant,
      `writes-${RUN}`,
    ]);
  });

  afterAll(async () => {
    const projects = 'SELECT id FROM apiome.projects WHERE tenant_id = $1';
    const versions = `SELECT id FROM apiome.versions WHERE project_id IN (${projects})`;
    await pool.query(`DELETE FROM apiome.mcp_access_audit WHERE spec_id IN (${versions})`, [mockTenant]);
    await pool.query(`DELETE FROM apiome.merge_sessions WHERE project_id IN (${projects})`, [mockTenant]);
    await pool.query(`DELETE FROM apiome.version_branches WHERE project_id IN (${projects})`, [mockTenant]);
    await pool.query(`DELETE FROM apiome.classes WHERE version_id IN (${versions})`, [mockTenant]);
    await pool.query(`DELETE FROM apiome.versions WHERE project_id IN (${projects})`, [mockTenant]);
    await pool.query(`DELETE FROM apiome.properties WHERE project_id IN (${projects})`, [mockTenant]);
    await pool.query('DELETE FROM apiome.projects WHERE tenant_id = $1', [mockTenant]);
    await pool.query('DELETE FROM apiome.tenants WHERE id = $1', [mockTenant]);
    await pool.query('DELETE FROM apiome.users WHERE id = $1', [mockUser]);
    await pool.end();
  });

  test('permanently deletes a project that has a version branch and a merge session', async () => {
    const { projectId, versionId } = await createProject();
    const branchId = await insert('version_branches', { project_id: projectId, name: 'main', tip_version_id: versionId });
    await insert('merge_sessions', {
      project_id: projectId,
      source_branch_id: branchId,
      source_branch_name: 'main',
      target_branch_name: 'next',
      merge_base_version_id: versionId,
      source_tip_version_id: versionId,
      target_tip_version_id: versionId,
    });
    await softDelete(projectId);

    expect(JSON.parse(await helper.permanentDeleteProject(projectId))).toEqual({ success: true });

    expect(await exists(projectId)).toBe(false);
    const { rows } = await pool.query('SELECT 1 FROM apiome.versions WHERE id = $1', [versionId]);
    expect(rows).toHaveLength(0);
  });

  test('permanently deletes a conversion source and keeps the target’s provenance row', async () => {
    const source = await createProject();
    const target = await createProject();
    const provenanceId = await insert('conversion_provenance', {
      tenant_id: mockTenant,
      source_project_id: source.projectId,
      source_version_id: source.versionId,
      target_project_id: target.projectId,
      target_version_id: target.versionId,
    });
    await softDelete(source.projectId);

    expect(JSON.parse(await helper.permanentDeleteProject(source.projectId))).toEqual({ success: true });

    const { rows } = await pool.query(
      'SELECT source_project_id, target_project_id FROM apiome.conversion_provenance WHERE id = $1',
      [provenanceId],
    );
    expect(rows).toEqual([{ source_project_id: null, target_project_id: target.projectId }]);
  });

  test('refuses a project whose audit history must be kept, in a sentence, and deletes nothing', async () => {
    const { projectId, versionId } = await createProject();
    await insert('mcp_access_audit', { tool: 'get_spec', spec_id: versionId, success: true });
    await softDelete(projectId);

    const answer = JSON.parse(await helper.permanentDeleteProject(projectId));

    expect(answer.success).toBe(false);
    expect(answer.error).toMatch(/must be kept/);
    expect(answer.error).not.toMatch(/foreign key|constraint/i);
    expect(await exists(projectId)).toBe(true);
    const { rows } = await pool.query('SELECT 1 FROM apiome.classes WHERE version_id = $1', [versionId]);
    expect(rows).toHaveLength(1);
  });

  test('refuses a live project', async () => {
    const { projectId } = await createProject();

    const answer = JSON.parse(await helper.permanentDeleteProject(projectId));

    expect(answer.success).toBe(false);
    expect(answer.error).toMatch(/Delete the project first/);
    expect(await exists(projectId)).toBe(true);
  });

  test('refuses a project an import awaiting approval has staged', async () => {
    const { projectId, versionId } = await createProject();
    await pool.query('UPDATE apiome.projects SET deleted_at = CURRENT_TIMESTAMP WHERE id = $1', [projectId]);
    // In the future, so the sweeper `import-staging-db.test.ts` runs on the same database skips it.
    await pool.query(
      `UPDATE apiome.versions
          SET deleted_at = CURRENT_TIMESTAMP, import_pending_at = CURRENT_TIMESTAMP + INTERVAL '1 day'
        WHERE id = $1`,
      [versionId],
    );

    const answer = JSON.parse(await helper.permanentDeleteProject(projectId));

    expect(answer.success).toBe(false);
    expect(answer.error).toMatch(/awaiting approval/);
    expect(await exists(projectId)).toBe(true);
  });

  test('undoing an import deletes the live project it created', async () => {
    const { projectId } = await createProject();

    expect(JSON.parse(await helper.deleteImportedProject(projectId))).toEqual({ success: true });

    expect(await exists(projectId)).toBe(false);
  });

  test('a rename keeps the metadata an import wrote', async () => {
    const imported = {
      summary: 'Pets',
      contact: { name: 'Ada' },
      'x-logo': { url: 'https://example.com/logo.svg' },
      'x-apiome-tag-taxonomy': [{ name: 'pets' }],
      domain: 'Retail',
    };
    const { projectId } = await createProject({ metadata: JSON.stringify(imported) });

    // The dialog sends every form field it holds; here only the name changed.
    const answer = JSON.parse(
      await helper.updateProject(projectId, 'Renamed', '', `renamed-${RUN}`, true, {
        summary: 'Pets',
        contact: { name: 'Ada' },
      }),
    );

    expect(answer).toEqual({ success: true });
    expect(await metadataOf(projectId)).toEqual(imported);
  });

  test('a cleared form field goes, a changed one is stored, and everything else stays', async () => {
    const { projectId } = await createProject({
      metadata: JSON.stringify({ summary: 'Old', contact: { name: 'Ada' }, domainCategory: 'finance', domain: 'Retail' }),
    });

    await helper.updateProject(projectId, 'Edited', '', `edited-${RUN}`, true, { summary: 'New' });

    expect(await metadataOf(projectId)).toEqual({ summary: 'New', domain: 'Retail' });
  });

  test('a project with no metadata yet takes the form’s', async () => {
    const { projectId } = await createProject({ metadata: null });

    await helper.updateProject(projectId, 'Filled', '', `filled-${RUN}`, true, { summary: 'New' });

    expect(await metadataOf(projectId)).toEqual({ summary: 'New' });
  });
});
