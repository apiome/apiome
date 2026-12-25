/**
 * @jest-environment node
 *
 * Who Home reads for, against a real PostgreSQL (RCU-35, #7839): a suspended member, a pending
 * invitee, a stranger and everybody in a disabled or soft-deleted workspace get none of that
 * workspace's names, counts or history, while an active member and an administrator of a live
 * workspace do. API-key rows also need `api_keys:view`, and reviewer candidates are live accounts.
 *
 * Skipped unless `HOME_MEMBERSHIP_TEST_DATABASE_URL` names a migrated database:
 *
 *   createdb apiome_home
 *   node apiome-db/dist/cli.js migrate --database-url postgresql://localhost:5432/apiome_home
 *   HOME_MEMBERSHIP_TEST_DATABASE_URL=postgresql://localhost:5432/apiome_home \
 *     yarn workspace apiome-ui jest tests/home-membership-db.test.ts
 *
 * The suite creates its own workspaces and users and removes everything it wrote.
 * `tests/member-tenants.test.ts` covers the statements without a database.
 */

import { randomUUID } from 'crypto';
import { afterAll, beforeAll, beforeEach, expect, jest, test } from '@jest/globals';
import { databaseSuite } from './helpers/database-suite';

// Skipped locally without the variable; required in CI (RCU-67, #7871).
const { url: DATABASE_URL, describeDb } = databaseSuite('HOME_MEMBERSHIP_TEST_DATABASE_URL');

jest.mock('next/headers', () => ({ cookies: jest.fn(), headers: jest.fn(() => null) }));
jest.mock('../lib/auth/admin-session', () => ({ verifyAdminSessionToken: jest.fn() }));
jest.mock('../lib/auth/server-session', () => ({ getAuthSession: jest.fn() }));
jest.mock('../lib/rest-auth', () => ({
  REST_API_BASE_URL: 'http://rest.test/v1',
  createRestAuthHeaders: jest.fn(() => ({})),
}));

type Row = Record<string, unknown>;
type Pool = { query: (sql: string, params?: unknown[]) => Promise<{ rows: Row[] }>; end: () => Promise<void> };

const RUN = randomUUID().slice(0, 8);

/** The workspaces the suite creates, by lifecycle state. */
const TENANTS = { live: randomUUID(), disabled: randomUUID(), deleted: randomUUID() };
type TenantState = keyof typeof TENANTS;

/** The readers, by their role in every workspace; `admin` has no member row, `stranger` has nothing. */
const USERS = {
  active: randomUUID(),
  admin: randomUUID(),
  pending: randomUUID(),
  suspended: randomUUID(),
  stranger: randomUUID(),
};
type Role = keyof typeof USERS;
const ROLES = Object.keys(USERS) as Role[];

/** Active members of the live workspace whose accounts are switched off or deleted. */
const DEAD_ACCOUNTS = { off: randomUUID(), gone: randomUUID() };

describeDb('Home reads only current memberships of live workspaces (#7839)', () => {
  let pool: Pool;
  let session: { getAuthSession: jest.Mock };
  let getDashboardHomeForSession: typeof import('../lib/db/dashboard-home').getDashboardHomeForSession;
  let helper: typeof import('../lib/db/helper');
  let countLintAttention: typeof import('../lib/db/lint-attention-query').countLintAttention;
  let listReviewerCandidates: typeof import('../lib/db/merge-request-project').listReviewerCandidates;
  let pinProjectForSession: typeof import('../lib/db/project-pins').pinProjectForSession;
  let recordProjectViewForSession: typeof import('../lib/db/project-views').recordProjectViewForSession;
  let recordProjectTimeForSession: typeof import('../lib/db/project-time').recordProjectTimeForSession;
  const sharedProject = {} as Record<TenantState, string>;
  const originalFetch = global.fetch;

  /** Sign in with a workspace selected. */
  function signIn(role: Role, state: TenantState = 'live') {
    session.getAuthSession.mockResolvedValue({
      user: { user_id: USERS[role], current_tenant_id: TENANTS[state] },
    } as never);
  }

  /** Script apiome-rest's answer to `permissions/me`. */
  function grant(permissions: string[]) {
    global.fetch = jest.fn(async () => ({ ok: true, json: async () => ({ is_admin: false, permissions }) })) as never;
  }

  /** Insert a row and return its id. */
  async function insert(sql: string, params: unknown[]): Promise<string> {
    return String((await pool.query(`${sql} RETURNING id`, params)).rows[0].id);
  }

  /** One workspace with every kind of row Home reads, each named after the workspace's state. */
  async function seedTenant(state: TenantState) {
    const tenant = TENANTS[state];
    await pool.query(
      `INSERT INTO apiome.tenants (id, name, slug, enabled, deleted_at)
       VALUES ($1, $2, $3, $4, CASE WHEN $5 THEN now() END)`,
      [tenant, `Home ${state}`, `home-${state}-${RUN}`, state !== 'disabled', state === 'deleted'],
    );
    for (const status of ['active', 'pending', 'suspended'] as const) {
      await pool.query('INSERT INTO apiome.tenant_users (tenant_id, user_id, status) VALUES ($1, $2, $3)', [
        tenant, USERS[status], status,
      ]);
    }
    await pool.query('INSERT INTO apiome.tenant_administrators (tenant_id, user_id) VALUES ($1, $2)', [
      tenant, USERS.admin,
    ]);

    // One project per reader, for recent activity, then the shared one, touched last.
    for (const role of ROLES) {
      await insert('INSERT INTO apiome.projects (tenant_id, creator_id, name, slug) VALUES ($1, $2, $3, $4)', [
        tenant, USERS[role], `own-${role}-${state}`, `own-${role}-${RUN}`,
      ]);
    }
    const project = await insert(
      'INSERT INTO apiome.projects (tenant_id, creator_id, name, slug) VALUES ($1, $2, $3, $4)',
      [tenant, USERS.active, `shared-${state}`, `shared-${RUN}`],
    );
    sharedProject[state] = project;
    const draft = await insert(
      `INSERT INTO apiome.versions (project_id, creator_id, version_id, metadata, quality_report)
       VALUES ($1, $2, '2.0.0', $3, '{"severity_counts": {"error": 2}}')`,
      [project, USERS.active, JSON.stringify({ sunsetAt: new Date(Date.now() + 5 * 86_400_000).toISOString() })],
    );
    await insert(
      `INSERT INTO apiome.versions (project_id, creator_id, version_id, published, published_at)
       VALUES ($1, $2, '1.0.0', true, now())`,
      [project, USERS.active],
    );
    const review = await insert(
      `INSERT INTO apiome.reviews (tenant_id, project_id, version_id, requested_by, spec_fingerprint, state, round)
       VALUES ($1, $2, $3, $4, 'fp', 'in_review', 1)`,
      [tenant, project, draft, USERS.active],
    );
    for (const role of ROLES) {
      await pool.query(
        `INSERT INTO apiome.review_reviewers (review_id, round, user_id, decision) VALUES ($1, 1, $2, 'pending')`,
        [review, USERS[role]],
      );
      await pool.query('INSERT INTO apiome.project_pins (user_id, project_id, tenant_id) VALUES ($1, $2, $3)', [
        USERS[role], project, tenant,
      ]);
      await pool.query('INSERT INTO apiome.project_views (user_id, project_id, tenant_id) VALUES ($1, $2, $3)', [
        USERS[role], project, tenant,
      ]);
      await pool.query(
        `INSERT INTO apiome.project_time (user_id, project_id, tenant_id, day, active_seconds)
         VALUES ($1, $2, $3, (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date, 60)`,
        [USERS[role], project, tenant],
      );
    }
    for (const [name, deleted] of [['key', false], ['removed-key', true]] as const) {
      await pool.query(
        `INSERT INTO apiome.api_keys (tenant_id, name, key_hash, key_prefix, expires_at, deleted_at)
         VALUES ($1, $2, $3, 'sk_home', now() + interval '2 days', CASE WHEN $4 THEN now() END)`,
        [tenant, `${name}-${state}`, `${name}-${state}-${RUN}`, deleted],
      );
    }
  }

  beforeAll(async () => {
    process.env.DATABASE_URL = DATABASE_URL;
    /* eslint-disable @typescript-eslint/no-require-imports */
    pool = require('../lib/db/db');
    session = require('../lib/auth/server-session');
    ({ getDashboardHomeForSession } = require('../lib/db/dashboard-home'));
    helper = require('../lib/db/helper');
    ({ countLintAttention } = require('../lib/db/lint-attention-query'));
    ({ listReviewerCandidates } = require('../lib/db/merge-request-project'));
    ({ pinProjectForSession } = require('../lib/db/project-pins'));
    ({ recordProjectViewForSession } = require('../lib/db/project-views'));
    ({ recordProjectTimeForSession } = require('../lib/db/project-time'));
    /* eslint-enable @typescript-eslint/no-require-imports */

    for (const [name, id] of Object.entries({ ...USERS, ...DEAD_ACCOUNTS })) {
      await pool.query(
        `INSERT INTO apiome.users (id, name, email, password, enabled, deleted_at)
         VALUES ($1, $2, $3, 'x', $4, CASE WHEN $5 THEN now() END)`,
        [id, `Home ${name}`, `home-${name}-${RUN}@example.test`, name !== 'off', name === 'gone'],
      );
    }
    for (const state of Object.keys(TENANTS) as TenantState[]) await seedTenant(state);
    for (const id of Object.values(DEAD_ACCOUNTS)) {
      await pool.query(`INSERT INTO apiome.tenant_users (tenant_id, user_id, status) VALUES ($1, $2, 'active')`, [
        TENANTS.live, id,
      ]);
    }
  });

  afterAll(async () => {
    global.fetch = originalFetch;
    if (!pool) return;
    await pool.query('DELETE FROM apiome.tenants WHERE id = ANY($1::uuid[])', [Object.values(TENANTS)]);
    await pool.query('DELETE FROM apiome.users WHERE id = ANY($1::uuid[])', [
      [...Object.values(USERS), ...Object.values(DEAD_ACCOUNTS)],
    ]);
    await pool.end();
  });

  beforeEach(() => {
    session.getAuthSession.mockReset();
    helper.clearDashboardStatsCache();
    grant(['api_keys:view']);
  });

  test.each(['active', 'admin'] as const)('an %s reader sees the live workspace on every panel', async (role) => {
    signIn(role);
    const home = await getDashboardHomeForSession();

    expect(home.workspaceName).toBe('Home live');
    expect(home.continueProjects.map((p) => p.projectName)).toEqual(['shared-live']);
    expect(home.pinnedProjects.map((p) => p.projectName)).toEqual(['shared-live']);
    expect(home.recentlyViewed.map((p) => p.projectName)).toEqual(['shared-live']);
    expect(home.timeSpent.projects.map((p) => p.projectName)).toEqual(['shared-live']);
    expect(home.attention.map((item) => item.kind).sort()).toEqual(['key', 'lint', 'review', 'sunset']);
    expect(home.pulse.reduce((total, week) => total + week.count, 0)).toBe(1);
    expect(JSON.stringify(home)).not.toMatch(/disabled|deleted|removed-key/);
  });

  test.each(['pending', 'suspended', 'stranger'] as const)('a %s reader sees nothing on any panel', async (role) => {
    signIn(role);
    const home = await getDashboardHomeForSession();

    expect(home).toMatchObject({
      workspaceName: null,
      continueProjects: [],
      pinnedProjects: [],
      recentlyViewed: [],
      timeSpent: { projects: [], total7: 0, total30: 0 },
      attention: [],
    });
    expect(home.pulse.every((week) => week.count === 0)).toBe(true);
  });

  test.each(['disabled', 'deleted'] as const)('a session still in a %s workspace gets no name for it', async (state) => {
    for (const role of ['active', 'admin'] as const) {
      signIn(role, state);
      const home = await getDashboardHomeForSession();
      expect(home.workspaceName).toBeNull();
      expect(home.pinnedProjects).toEqual([]);
      expect(home.recentlyViewed).toEqual([]);
      expect(home.timeSpent.projects).toEqual([]);
    }
  });

  test('a member without api_keys:view gets no key names, and still gets the rest', async () => {
    signIn('active');
    grant(['projects:view']);
    const home = await getDashboardHomeForSession();
    expect(home.attention.map((item) => item.kind).sort()).toEqual(['lint', 'review', 'sunset']);
  });

  test('the counters and the lint count cover the same workspaces', async () => {
    const query = (sql: string, params: unknown[]) => pool.query(sql, params);
    for (const role of ROLES) {
      const inside = role === 'active' || role === 'admin';
      const stats = JSON.parse(await helper.getDashboardStats(USERS[role]));
      expect({ role, tenants: Number(stats.total_tenants), projects: Number(stats.total_projects) }).toEqual({
        role,
        tenants: inside ? 1 : 0,
        projects: inside ? ROLES.length + 1 : 0,
      });
      expect(Number(stats.admin_tenants)).toBe(role === 'admin' ? 1 : 0);
      expect(Number(stats.created_projects)).toBe({ active: 2, admin: 1 }[role as string] ?? 0);
      expect(Number(stats.created_versions)).toBe(role === 'active' ? 2 : 0);
      await expect(countLintAttention(query, USERS[role])).resolves.toBe(inside ? 1 : 0);
    }
  });

  test('recent activity names only what is in a current workspace, however many rows are asked for', async () => {
    for (const role of ROLES) {
      const names = JSON.parse(await helper.getRecentActivity(USERS[role], 1_000_000)).map((row: Row) => row.name);
      const expected = { active: ['1.0.0', '2.0.0', 'own-active-live', 'shared-live'], admin: ['own-admin-live'] };
      expect(names.sort()).toEqual(expected[role as keyof typeof expected] ?? []);
    }
  });

  test('only a current member can pin a project, or add to its history', async () => {
    for (const role of ROLES) {
      const inside = role === 'active' || role === 'admin';
      signIn(role);
      await expect(pinProjectForSession(sharedProject.live)).resolves.toBe(inside ? 'already_pinned' : 'not_found');
      await expect(recordProjectViewForSession(sharedProject.live)).resolves.toBe(inside);
      await expect(pinProjectForSession(sharedProject.disabled)).resolves.toBe('not_found');
      await expect(recordProjectViewForSession(sharedProject.deleted)).resolves.toBe(false);
      await expect(recordProjectTimeForSession(sharedProject.disabled)).resolves.toBe(false);
    }
  });

  test('reviewer candidates are active or pending members whose accounts are live', async () => {
    const candidates = await listReviewerCandidates(TENANTS.live, USERS.active);
    expect(candidates.map((candidate) => candidate.user_id)).toEqual([USERS.pending]);
  });
});
