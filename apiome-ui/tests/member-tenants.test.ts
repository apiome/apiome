/**
 * The one membership subquery Home and the project helpers share (RCU-35, #7839).
 *
 * `tests/home-membership-db.test.ts` runs these statements against PostgreSQL; here, without one, it
 * is pinned that the subquery has every rule, that each cross-workspace statement is scoped by it
 * alone, and that recent activity cannot be asked for without a bound.
 *
 * @jest-environment node
 */

import { memberTenantsSql } from '../lib/db/member-tenants';
import { LINT_ATTENTION_COUNT_SQL } from '../lib/db/lint-attention-query';
import { DASHBOARD_COUNTS_REFRESH_SQL, DASHBOARD_STATS_SQL } from '../lib/db/dashboard-stats-query';
import { PINNED_PROJECTS_SQL } from '../lib/db/pinned-projects-query';

const query = jest.fn<Promise<{ rows: unknown[] }>, [string, unknown[]]>(async () => ({ rows: [] }));
jest.mock('../lib/db/db', () => ({ query: (sql: string, params: unknown[]) => query(sql, params) }));

import { getRecentActivity } from '../lib/db/helper';

/** Any read of the member table that forgets the membership's status. */
const UNSCOPED_MEMBERSHIP = /tenant_users WHERE user_id = \$\d(::uuid)?(?! AND status = 'active')/;

describe('memberTenantsSql', () => {
  it('counts active members and administrators, of live and enabled workspaces only', () => {
    const sql = memberTenantsSql();
    expect(sql).toContain("FROM apiome.tenant_users WHERE user_id = $1 AND status = 'active'");
    expect(sql).toContain('FROM apiome.tenant_administrators WHERE user_id = $1');
    expect(sql).toContain('mt.deleted_at IS NULL AND mt.enabled');
  });

  it('binds the reader to the placeholder the statement uses', () => {
    expect(memberTenantsSql('$2::uuid').match(/user_id = \$2::uuid/g)).toHaveLength(2);
    expect(memberTenantsSql('$2::uuid')).not.toContain('$1');
  });
});

describe('the statements that read across workspaces', () => {
  it.each([
    ['the lint count', LINT_ATTENTION_COUNT_SQL],
    ['the counters refresh', DASHBOARD_COUNTS_REFRESH_SQL],
    ['the counters', DASHBOARD_STATS_SQL],
    ['the pinned projects', PINNED_PROJECTS_SQL],
  ])('%s use the shared subquery and no other membership test', (_name, sql) => {
    expect(sql).toContain(memberTenantsSql());
    expect(sql).not.toMatch(UNSCOPED_MEMBERSHIP);
  });
});

describe('getRecentActivity', () => {
  beforeEach(() => query.mockClear());

  it('scopes each kind of row to the current workspaces, not to the creator alone', async () => {
    await getRecentActivity('user-1', 10);
    const [sql, params] = query.mock.calls[0];
    expect(sql.split(memberTenantsSql())).toHaveLength(5);
    expect(params).toEqual(['user-1', 10]);
  });

  it.each([
    [undefined, 10],
    [1_000_000, 50],
    [Number.POSITIVE_INFINITY, 50],
    [0, 1],
    [-5, 1],
    ['all' as unknown as number, 50],
  ])('clamps a limit of %p to %p', async (limit, expected) => {
    await getRecentActivity('user-1', limit);
    expect(query.mock.calls[0][1]).toEqual(['user-1', expected]);
  });
});
