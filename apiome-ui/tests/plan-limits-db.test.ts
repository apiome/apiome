/**
 * @jest-environment node
 *
 * The Free plan against a real PostgreSQL (REL-23, #8116): a new person on Free, whose first
 * workspace holds the Pet Store sample, can import. The sample and API Library items use up no
 * project, versions are unlimited, an operator's version limit is counted per project, and the
 * migration keeps a limit an operator changed. Projects and API Library items each have a limit of
 * their own, on every write path of the app (REL-24, #8118).
 *
 * Sign-up is followed as the app does it: the Free entitlement row (`insertFreeTierEntitlements`,
 * which self sign-up calls), a workspace with its owner (the V183 trigger attaches the Free
 * licence), then `apiome.provision_sample_project`, which first-tenant provisioning calls.
 *
 * Skipped unless `PLAN_LIMITS_TEST_DATABASE_URL` names a migrated database (V518 or later;
 * required in CI):
 *
 *   createdb apiome_plan_limits
 *   node apiome-db/dist/cli.js migrate --database-url postgresql://localhost:5432/apiome_plan_limits
 *   PLAN_LIMITS_TEST_DATABASE_URL=postgresql://localhost:5432/apiome_plan_limits \
 *     yarn workspace apiome-ui jest tests/plan-limits-db.test.ts
 *
 * The suite creates its own user and workspace and removes everything it wrote. Every change to
 * shared rows (the Free licence) happens in a transaction that is rolled back.
 */

import fs from 'node:fs';
import path from 'node:path';
import { randomUUID } from 'crypto';
import { afterAll, beforeAll, expect, jest, test } from '@jest/globals';
import { databaseSuite } from './helpers/database-suite';

// Skipped locally without the variable; required in CI (RCU-67, #7871).
const { url: DATABASE_URL, describeDb } = databaseSuite('PLAN_LIMITS_TEST_DATABASE_URL');

jest.mock('../lib/db/helper', () => ({
  deleteImportedProject: jest.fn(),
  getTenantById: jest.fn(),
}));

/** Who the project actions run as; set once the workspace exists. */
const mockAccess = { ok: true, userId: '', tenantId: '' };
jest.mock('../lib/db/project-access', () => ({
  authorizeProjectAction: jest.fn(async () => mockAccess),
}));

const TENANT = randomUUID();
const USER = randomUUID();
const RUN = randomUUID().slice(0, 8);

/** The migration under test, re-run inside rolled-back transactions. */
const V508 = path.resolve(
  __dirname,
  '../../apiome-db/scripts/V508__free_plan_five_projects_sample_uncounted_8116.sql',
);

/** The refusal for a sixth project on Free. */
const SIXTH_PROJECT_REFUSAL =
  'You have 5 projects, and your free plan allows 5. ' +
  'The sample project and API Library items are not counted. ' +
  'Delete a project you no longer need, or upgrade your plan, to add another.';

/** The refusal for a sixth library item on Free. */
const SIXTH_LIBRARY_ITEM_REFUSAL =
  'You have 5 API Library items, and your free plan allows 5. ' +
  'Projects are not counted. ' +
  'Delete a library item you no longer need, or upgrade your plan, to add another.';

type Actions = typeof import('../lib/db/helper');
type Helper = typeof import('../lib/db/import-helper');
type Plan = typeof import('../lib/db/plan-entitlements');
type Transaction = typeof import('../lib/db/import-transaction');
type Client = {
  query: (sql: string, params?: unknown[]) => Promise<{ rows: Record<string, any>[] }>; // eslint-disable-line @typescript-eslint/no-explicit-any
  release: () => void;
};
type Pool = Client & { connect: () => Promise<Client>; end: () => Promise<void> };

/**
 * A small OpenAPI document.
 *
 * @param title The API's title.
 * @returns The document.
 */
function specification(title: string): Record<string, unknown> {
  return {
    openapi: '3.1.0',
    info: { title, version: '1.0.0' },
    paths: {
      '/pets': {
        get: {
          operationId: 'listPets',
          responses: { '200': { description: 'OK', content: { 'application/json': { schema: { $ref: '#/components/schemas/Pet' } } } } },
        },
      },
    },
    components: { schemas: { Pet: { type: 'object', properties: { petName: { type: 'string' } } } } },
  };
}

describeDb('the Free plan against PostgreSQL (#8116)', () => {
  let actions: Actions;
  let helper: Helper;
  let plan: Plan;
  let tx: Transaction;
  let pool: Pool;
  /** The sample project `provision_sample_project` made at sign-up. */
  let sampleId: string;
  /** The projects imported so far, in order. */
  const imported: string[] = [];

  /**
   * Run `work` inside a transaction that is always rolled back.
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
   * Import an OpenAPI document as a new project, as the import wizard does: stage it, then accept.
   *
   * @param slug The new project's slug.
   * @returns The new project's id, or the reason the import was refused.
   */
  async function importProject(slug: string): Promise<{ projectId?: string; error?: string }> {
    const { jobId } = await helper.startImport({
      tenantId: TENANT,
      userId: USER,
      sourceKind: 'openapi',
      document: specification(slug),
      project: { name: slug, slug },
      version: { versionId: '1.0.0' },
      options: { selectedSchemas: ['Pet'] },
    } as never);
    let status = await helper.getImportStatus(jobId);
    while (status.state === 'queued' || status.state === 'running') {
      await new Promise((resolve) => setTimeout(resolve, 10));
      status = await helper.getImportStatus(jobId);
    }
    if (status.state !== 'pending-approval') {
      return { error: status.events.map((event) => event.message).join('\n') };
    }
    const committed = await helper.commitImport(jobId);
    if (!committed.success) return { error: committed.error };
    const projectId = (status as { result?: { projectId: string } }).result?.projectId;
    if (projectId) imported.push(projectId);
    return { projectId };
  }

  /**
   * Add live versions to a project directly.
   *
   * @param client The client to write with.
   * @param projectId The project.
   * @param count How many versions to add (`0.0.1` … `0.0.<count>`).
   */
  async function addVersions(client: Client | Pool, projectId: string, count: number): Promise<void> {
    await client.query(
      `INSERT INTO apiome.versions (project_id, creator_id, version_id)
       SELECT $1, $2, '0.0.' || g FROM generate_series(1, $3::int) g`,
      [projectId, USER, count],
    );
  }

  beforeAll(async () => {
    process.env.DATABASE_URL = DATABASE_URL;
    jest.spyOn(console, 'error').mockImplementation(() => undefined);
    jest.resetModules();
    /* eslint-disable @typescript-eslint/no-require-imports */
    helper = require('../lib/db/import-helper');
    actions = jest.requireActual('../lib/db/helper');
    plan = require('../lib/db/plan-entitlements');
    tx = require('../lib/db/import-transaction');
    pool = require('../lib/db/db');
    /* eslint-enable @typescript-eslint/no-require-imports */

    Object.assign(mockAccess, { userId: USER, tenantId: TENANT });
    // Sign-up: the account and its Free row.
    await pool.query(`INSERT INTO apiome.users (id, name, email, password) VALUES ($1, 'Plan test', $2, 'x')`, [
      USER,
      `plan-${RUN}@example.test`,
    ]);
    await plan.insertFreeTierEntitlements(USER);
    // First workspace: the owner, then the sample project.
    await pool.query(`INSERT INTO apiome.tenants (id, name, slug, enabled) VALUES ($1, 'Plan test', $2, true)`, [
      TENANT,
      `plan-${RUN}`,
    ]);
    await pool.query(`INSERT INTO apiome.tenant_users (tenant_id, user_id, status) VALUES ($1, $2, 'active')`, [
      TENANT,
      USER,
    ]);
    const { rows } = await pool.query('SELECT apiome.provision_sample_project($1, $2) AS id', [TENANT, USER]);
    sampleId = rows[0].id as string;
  });

  afterAll(async () => {
    if (!pool) return;
    const projects = 'SELECT id FROM apiome.projects WHERE tenant_id = $1';
    const versions = `SELECT id FROM apiome.versions WHERE project_id IN (${projects})`;
    const classes = `SELECT id FROM apiome.classes WHERE version_id IN (${versions})`;
    await pool.query(`DELETE FROM apiome.class_schema WHERE version_id IN (${versions})`, [TENANT]);
    await pool.query(`DELETE FROM apiome.class_properties WHERE class_id IN (${classes})`, [TENANT]);
    await pool.query(`DELETE FROM apiome.version_path WHERE version_id IN (${versions})`, [TENANT]);
    await pool.query(`DELETE FROM apiome.classes WHERE version_id IN (${versions})`, [TENANT]);
    await pool.query(`DELETE FROM apiome.versions WHERE project_id IN (${projects})`, [TENANT]);
    await pool.query(`DELETE FROM apiome.properties WHERE project_id IN (${projects})`, [TENANT]);
    await pool.query('DELETE FROM apiome.projects WHERE tenant_id = $1', [TENANT]);
    await pool.query('DELETE FROM apiome.tenant_users WHERE tenant_id = $1', [TENANT]);
    await pool.query('DELETE FROM apiome.tenants WHERE id = $1', [TENANT]);
    await pool.query('DELETE FROM apiome.user_entitlements WHERE user_id = $1', [USER]);
    await pool.query('DELETE FROM apiome.users WHERE id = $1', [USER]);
    await pool.end();
  });

  test('sign-up leaves the account on Free with the sample, marked as the sample', async () => {
    expect(sampleId).toBeTruthy();
    const { rows } = await pool.query('SELECT is_sample FROM apiome.projects WHERE id = $1', [sampleId]);
    expect(rows[0].is_sample).toBe(true);
    expect(await plan.getEntitlements(USER)).toEqual({
      plan_code: 'free',
      max_tenants: 1,
      max_projects: 5,
      max_library_items: 5,
      max_versions: -1,
    });
  });

  test('a new person on Free, with the sample in place, imports an OpenAPI file and gets a project', async () => {
    const result = await importProject(`plan-first-${RUN}`);
    expect(result.error).toBeUndefined();
    const { rows } = await pool.query('SELECT deleted_at FROM apiome.projects WHERE id = $1', [result.projectId]);
    expect(rows).toHaveLength(1);
    expect(rows[0].deleted_at).toBeNull();
  });

  test('library items use up no project: the fifth import succeeds and the sixth is refused, saying why', async () => {
    for (const n of [2, 3, 4]) {
      expect((await importProject(`plan-${n}-${RUN}`)).error).toBeUndefined();
    }
    // Two API Library items (`publishable = false`) beside four projects and the sample.
    for (const n of [1, 2]) {
      await pool.query(
        `INSERT INTO apiome.projects (tenant_id, creator_id, name, slug, publishable) VALUES ($1, $2, $3, $3, false)`,
        [TENANT, USER, `plan-library-${n}-${RUN}`],
      );
    }
    expect((await importProject(`plan-5-${RUN}`)).error).toBeUndefined();
    expect(imported).toHaveLength(5);

    const sixth = await importProject(`plan-6-${RUN}`);
    expect(sixth.error).toContain(SIXTH_PROJECT_REFUSAL);
    expect(await plan.getPlanBlockMessageForNewProject(USER, { tenantId: TENANT })).toBe(SIXTH_PROJECT_REFUSAL);
  });

  test('the project form refuses the sixth project and adds nothing', async () => {
    const refused = JSON.parse(await actions.createProject(TENANT, USER, 'Sixth', '', `plan-form-${RUN}`));
    expect(refused).toMatchObject({ success: false, error: SIXTH_PROJECT_REFUSAL });
    const { rows } = await pool.query('SELECT 1 FROM apiome.projects WHERE slug = $1', [`plan-form-${RUN}`]);
    expect(rows).toHaveLength(0);
  });

  test('an incremental import of a sixth project is refused', async () => {
    const client = await pool.connect();
    try {
      const refused = JSON.parse(await tx.createProjectTx(client as never, TENANT, USER, 'Sixth', '', `plan-inc-${RUN}`));
      expect(refused).toMatchObject({ success: false, error: SIXTH_PROJECT_REFUSAL });
    } finally {
      client.release();
    }
  });

  test('two projects added at one moment cannot both take the last place', async () => {
    await pool.query('UPDATE apiome.projects SET deleted_at = now() WHERE id = $1', [imported[4]]);
    const answers = (
      await Promise.all(
        [1, 2].map((n) => actions.createProject(TENANT, USER, `Race ${n}`, '', `plan-race-${n}-${RUN}`)),
      )
    ).map((answer) => JSON.parse(answer));
    expect(answers.filter((answer) => answer.success)).toHaveLength(1);
    expect(answers.find((answer) => !answer.success).error).toBe(SIXTH_PROJECT_REFUSAL);

    // The deleted one stays in Deleted until there is room again.
    expect(JSON.parse(await actions.restoreProject(imported[4])).error).toBe(SIXTH_PROJECT_REFUSAL);
    const added = answers.find((answer) => answer.success).project.id;
    await pool.query('UPDATE apiome.projects SET deleted_at = now() WHERE id = $1', [added]);
    expect(JSON.parse(await actions.restoreProject(imported[4])).success).toBe(true);
  });

  test('library items have a limit of their own, and restoring one needs room', async () => {
    const { rows } = await pool.query(
      `INSERT INTO apiome.projects (tenant_id, creator_id, name, slug, publishable, deleted_at)
       SELECT $1, $2, 'More ' || g, 'plan-more-' || g || '-' || $3::text, false, CASE WHEN g = 4 THEN now() END
         FROM generate_series(1, 4) g RETURNING id::text AS id, deleted_at`,
      [TENANT, USER, RUN],
    );
    const deleted = rows.find((row) => row.deleted_at !== null)!.id;
    expect(JSON.parse(await actions.restoreProject(deleted)).error).toBe(SIXTH_LIBRARY_ITEM_REFUSAL);
    expect(await plan.getPlanBlockMessageForNewProject(USER, { tenantId: TENANT, libraryItem: true })).toBe(
      SIXTH_LIBRARY_ITEM_REFUSAL,
    );
  });

  test('a project on Free takes a sixtieth version', async () => {
    await rolledBack(async (client) => {
      await addVersions(client, imported[0], 58); // 1.0.0 from the import, then 58 more.
      const added = JSON.parse(
        await tx.createVersionTx(client as never, imported[0], USER, '2.0.0', '', '', { tenantId: TENANT }),
      );
      expect(added.success).toBe(true);
      const { rows } = await client.query(
        'SELECT count(*)::int AS n FROM apiome.versions WHERE project_id = $1 AND deleted_at IS NULL',
        [imported[0]],
      );
      expect(rows[0].n).toBe(60);
    });
  });

  test("an operator's version limit counts each project's versions on their own", async () => {
    await rolledBack(async (client) => {
      await client.query(
        `UPDATE apiome.user_entitlements SET license_id = NULL, plan_code = 'free', max_versions = 2 WHERE user_id = $1`,
        [USER],
      );
      await addVersions(client, imported[0], 1); // Two versions: full.
      expect(await plan.getPlanBlockMessageForNewVersion(USER, imported[0], client)).toBe(
        'This project has 2 versions, and your free plan allows 2 per project. ' +
          'Delete a version you no longer need, or upgrade your plan, to add another.',
      );
      // Another project's single version is not used up by the first's.
      expect(await plan.getPlanBlockMessageForNewVersion(USER, imported[1], client)).toBeNull();
      // The sample's versions are not counted.
      await addVersions(client, sampleId, 3);
      expect(await plan.getPlanBlockMessageForNewVersion(USER, sampleId, client)).toBeNull();
    });
  });

  test('the migration moves the seeded limits and keeps the ones an operator changed', async () => {
    const migration = fs.readFileSync(V508, 'utf8');
    const freeSeats = `SELECT seats FROM apiome.licenses WHERE name = 'Free' AND license_type = 'free'`;

    // As seeded before V508: Free 1 project / 3 versions, on the licence and on the account.
    await rolledBack(async (client) => {
      await client.query(
        `UPDATE apiome.licenses SET seats = seats || '{"max_projects":1,"max_versions":3}'::jsonb
          WHERE name = 'Free' AND license_type = 'free'`,
      );
      await client.query(`UPDATE apiome.user_entitlements SET max_projects = 1, max_versions = 3 WHERE user_id = $1`, [USER]);
      await client.query(migration);
      const seats = (await client.query(freeSeats)).rows[0].seats;
      expect(seats.max_projects).toBe(5);
      expect(seats.max_versions).toBe(-1);
      const row = (await client.query('SELECT max_projects, max_versions FROM apiome.user_entitlements WHERE user_id = $1', [USER])).rows[0];
      expect(row).toEqual({ max_projects: 5, max_versions: -1 });
    });

    // Changed by an operator: left alone.
    await rolledBack(async (client) => {
      await client.query(
        `UPDATE apiome.licenses SET seats = seats || '{"max_projects":7,"max_versions":12}'::jsonb
          WHERE name = 'Free' AND license_type = 'free'`,
      );
      await client.query(`UPDATE apiome.user_entitlements SET max_projects = 2, max_versions = 4 WHERE user_id = $1`, [USER]);
      await client.query(migration);
      const seats = (await client.query(freeSeats)).rows[0].seats;
      expect(seats.max_projects).toBe(7);
      expect(seats.max_versions).toBe(12);
      const row = (await client.query('SELECT max_projects, max_versions FROM apiome.user_entitlements WHERE user_id = $1', [USER])).rows[0];
      expect(row).toEqual({ max_projects: 2, max_versions: 4 });
    });
  });

  test('the Free licence, the column defaults and the plan card hold the limits that are enforced', async () => {
    /* eslint-disable @typescript-eslint/no-require-imports */
    const { entitlementLimitsFromLicenseSeats, FREE_ENTITLEMENT_LIMITS } = require('../lib/db/entitlement-limits-from-license-seats');
    const { FREE_LICENSE_SUMMARY } = require('../lib/auth/free-license');
    /* eslint-enable @typescript-eslint/no-require-imports */
    const { rows } = await pool.query(`SELECT seats FROM apiome.licenses WHERE name = 'Free' AND license_type = 'free'`);
    expect(entitlementLimitsFromLicenseSeats(rows[0].seats)).toEqual(FREE_ENTITLEMENT_LIMITS);

    const defaults = await pool.query(
      `SELECT column_name, column_default FROM information_schema.columns
        WHERE table_schema = 'apiome' AND table_name = 'user_entitlements'
          AND column_name IN ('max_projects', 'max_library_items', 'max_versions')`,
    );
    const byName = Object.fromEntries(defaults.rows.map((r) => [r.column_name, String(r.column_default)]));
    expect(byName.max_projects).toBe('5');
    expect(byName.max_library_items).toBe('5');
    // PostgreSQL shows a negative default as `'-1'::integer`.
    expect(byName.max_versions).toMatch(/^'?-1'?(::integer)?$/);

    const card = Object.fromEntries(
      (FREE_LICENSE_SUMMARY.limits as { label: string; value: string }[]).map((l) => [l.label, l.value]),
    );
    expect(card.Projects).toBe('5');
    expect(card['API Library items']).toBe('5');
    expect(card['API versions per project']).toBe('Unlimited');
  });
});
