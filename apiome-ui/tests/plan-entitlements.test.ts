/**
 * @jest-environment node
 */

import { describe, it, expect, jest, beforeEach } from '@jest/globals';

jest.mock('../lib/db/db', () => ({
  query: jest.fn(),
}));

import { entitlementLimitsFromLicenseSeats } from '../lib/db/entitlement-limits-from-license-seats';
import {
  ENTITLEMENTS_SQL,
  getEntitlements,
  getMaxTenantsForUser,
  getPlanBlockMessageForNewProject,
  getPlanBlockMessageForNewVersion,
  insertFreeTierEntitlements,
  PROJECTS_AT_LIMIT_SQL,
  PROJECTS_COUNT_SQL,
  VERSIONS_AT_LIMIT_SQL,
  VERSIONS_COUNT_SQL,
} from '../lib/db/plan-entitlements';

const pool = require('../lib/db/db');

describe('plan-entitlements', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    pool.query.mockReset();
  });

  describe('entitlementLimitsFromLicenseSeats', () => {
    it('maps seats to entitlement columns', () => {
      expect(
        entitlementLimitsFromLicenseSeats({
          max_tenants: 2,
          max_projects: 999,
          max_versions: 999,
        })
      ).toEqual({ max_tenants: 2, max_projects: 999, max_versions: 999 });
    });

    it('uses free-tier defaults for missing keys (5 projects, unlimited versions; #8116)', () => {
      expect(entitlementLimitsFromLicenseSeats({})).toEqual({
        max_tenants: 1,
        max_projects: 5,
        max_versions: -1,
      });
    });

    it('parses JSON string seats from pg', () => {
      expect(entitlementLimitsFromLicenseSeats('{"max_projects":42}')).toEqual({
        max_tenants: 1,
        max_projects: 42,
        max_versions: -1,
      });
    });

    it('treats negative values as unlimited sentinel', () => {
      expect(entitlementLimitsFromLicenseSeats({ max_projects: -1 })).toEqual({
        max_tenants: 1,
        max_projects: -1,
        max_versions: -1,
      });
    });
  });

  describe('one source for every limit (RCU-5, #7809)', () => {
    const PAID_LICENSE = '550e8400-e29b-41d4-a716-446655440000';

    it('holds a user with no entitlement row to the Free plan, not to no limit', async () => {
      pool.query
        .mockImplementationOnce(async () => ({ rowCount: 0, rows: [] }))
        .mockImplementationOnce(async () => ({ rows: [{ '?column?': 1 }] }))
        .mockImplementationOnce(async () => ({ rows: [{ used: 5 }] }));
      const msg = await getPlanBlockMessageForNewProject('user-1');
      expect(msg).toBe(
        'You have 5 projects, and your free plan allows 5. ' +
          'The sample project and API Library items are not counted. ' +
          'Delete a project you no longer need, or upgrade your plan, to add another.'
      );
      expect(pool.query.mock.calls[1]).toEqual([PROJECTS_AT_LIMIT_SQL, ['user-1', 4]]);
      expect(pool.query.mock.calls[2]).toEqual([PROJECTS_COUNT_SQL, ['user-1']]);
    });

    it('gives a user with no entitlement row unlimited versions (#8116)', async () => {
      pool.query.mockImplementationOnce(async () => ({ rowCount: 0, rows: [] }));
      expect(await getPlanBlockMessageForNewVersion('user-1', 'project-1')).toBeNull();
      // Unlimited: the project's versions are never probed.
      expect(pool.query).toHaveBeenCalledTimes(1);
    });

    it('reads a missing row as Free', async () => {
      pool.query.mockImplementationOnce(async () => ({ rowCount: 0, rows: [] }));
      expect(await getEntitlements('user-1')).toEqual({
        plan_code: 'free',
        max_tenants: 1,
        max_projects: 5,
        max_versions: -1,
      });
    });

    it('joins only an enabled license', () => {
      expect(ENTITLEMENTS_SQL).toContain('LEFT JOIN apiome.licenses l ON l.id = ue.license_id AND l.enabled');
      expect(ENTITLEMENTS_SQL).toContain('l.id AS live_license_id');
    });

    it('gives a user whose license is disabled the Free plan, not the mirrored paid limits', async () => {
      pool.query.mockImplementationOnce(async () => ({
        rowCount: 1,
        rows: [
          {
            plan_code: 'paid',
            max_tenants: 5,
            max_projects: 100,
            max_versions: 100,
            license_id: PAID_LICENSE,
            live_license_id: null,
            license_seats: null,
          },
        ],
      }));
      expect(await getEntitlements('user-1')).toEqual({
        plan_code: 'free',
        max_tenants: 1,
        max_projects: 5,
        max_versions: -1,
      });
    });

    it('uses the row\'s own columns when no license is assigned', async () => {
      pool.query.mockImplementationOnce(async () => ({
        rowCount: 1,
        rows: [{ plan_code: 'free', max_tenants: 2, max_projects: 4, max_versions: 6, license_id: null }],
      }));
      expect(await getEntitlements('user-1')).toEqual({
        plan_code: 'free',
        max_tenants: 2,
        max_projects: 4,
        max_versions: 6,
      });
    });

    it('reads the tenant cap through the same source, preferring the license seats', async () => {
      pool.query.mockImplementationOnce(async () => ({
        rowCount: 1,
        rows: [
          {
            plan_code: 'paid',
            max_tenants: 1,
            max_projects: 1,
            max_versions: 3,
            license_id: PAID_LICENSE,
            live_license_id: PAID_LICENSE,
            license_seats: { max_tenants: 5 },
          },
        ],
      }));
      expect(await getMaxTenantsForUser('user-1')).toBe(5);
      expect(pool.query.mock.calls[0]).toEqual([ENTITLEMENTS_SQL, ['user-1']]);
    });

    it('gives a user with no row the Free tenant cap', async () => {
      pool.query.mockImplementationOnce(async () => ({ rowCount: 0, rows: [] }));
      expect(await getMaxTenantsForUser('user-1')).toBe(1);
    });

    it('keeps -1 as unlimited for tenants, as for projects and versions', async () => {
      pool.query.mockImplementationOnce(async () => ({
        rowCount: 1,
        rows: [
          {
            plan_code: 'sponsor',
            max_tenants: 1,
            max_projects: 1,
            max_versions: 3,
            license_id: PAID_LICENSE,
            live_license_id: PAID_LICENSE,
            license_seats: { max_tenants: -1, max_projects: -1, max_versions: -1 },
          },
        ],
      }));
      expect(await getMaxTenantsForUser('user-1')).toBe(-1);
    });

    it('gives a new account the Free row with the Free limits', async () => {
      pool.query.mockImplementationOnce(async () => ({ rowCount: 1, rows: [] }));
      await insertFreeTierEntitlements('user-9');
      const [sql, params] = pool.query.mock.calls[0];
      expect(sql).toContain('INSERT INTO apiome.user_entitlements');
      expect(sql).toContain("WHERE l.name = 'Free' AND l.license_type = 'free'");
      expect(sql).toContain('ON CONFLICT (user_id) DO NOTHING');
      expect(params).toEqual(['user-9', 1, 5, -1]);
    });
  });

  it('allows new projects when max_projects is unlimited', async () => {
    pool.query
      .mockImplementationOnce(async () => ({
        rowCount: 1,
        rows: [{ plan_code: 'paid', max_tenants: 1, max_projects: -1, max_versions: 3 }],
      }))
      .mockImplementationOnce(async () => ({ rows: [{ '?column?': 1 }] }));
    const msg = await getPlanBlockMessageForNewProject('user-1');
    expect(msg).toBeNull();
    // Unlimited: the plan is never probed.
    expect(pool.query).toHaveBeenCalledTimes(1);
  });

  it('uses joined license.seats when license_id is set (ignores stale user_entitlements max_*)', async () => {
    pool.query
      .mockImplementationOnce(async () => ({
        rowCount: 1,
        rows: [
          {
            plan_code: 'paid',
            max_tenants: 1,
            max_projects: 1,
            max_versions: 3,
            license_id: '550e8400-e29b-41d4-a716-446655440000',
            live_license_id: '550e8400-e29b-41d4-a716-446655440000',
            license_seats: { max_projects: 999, max_versions: 999, max_tenants: 5 },
          },
        ],
      }))
      // The probe skips 998 projects and finds no 999th: there is room.
      .mockImplementationOnce(async () => ({ rows: [] }));
    const msg = await getPlanBlockMessageForNewProject('user-1');
    expect(msg).toBeNull();
    expect(pool.query.mock.calls[1][1]).toEqual(['user-1', 998]);
  });

  it('blocks a new project when at max_projects, saying how many are used and allowed', async () => {
    pool.query
      .mockImplementationOnce(async () => ({
        rowCount: 1,
        rows: [{ plan_code: 'free', max_tenants: 1, max_projects: 1, max_versions: -1 }],
      }))
      .mockImplementationOnce(async () => ({ rows: [{ '?column?': 1 }] }))
      .mockImplementationOnce(async () => ({ rows: [{ used: 1 }] }));
    const msg = await getPlanBlockMessageForNewProject('user-1');
    expect(msg).toContain('You have 1 project, and your free plan allows 1.');
    expect(msg).toContain('upgrade your plan');
  });

  it('blocks a new version when the project is at an operator-set max_versions', async () => {
    pool.query
      .mockImplementationOnce(async () => ({
        rowCount: 1,
        rows: [{ plan_code: 'free', max_tenants: 1, max_projects: 5, max_versions: 3 }],
      }))
      .mockImplementationOnce(async () => ({ rows: [{ '?column?': 1 }] }))
      .mockImplementationOnce(async () => ({ rows: [{ used: 3 }] }));
    const msg = await getPlanBlockMessageForNewVersion('user-1', 'project-1');
    expect(msg).toBe(
      'This project has 3 versions, and your free plan allows 3 per project. ' +
        'Delete a version you no longer need, or upgrade your plan, to add another.'
    );
    expect(pool.query.mock.calls[2]).toEqual([VERSIONS_COUNT_SQL, ['project-1']]);
  });

  it('allows a sixtieth version on Free: versions are unlimited (#8116)', async () => {
    pool.query.mockImplementationOnce(async () => ({
      rowCount: 1,
      rows: [{ plan_code: 'free', max_tenants: 1, max_projects: 5, max_versions: -1 }],
    }));
    expect(await getPlanBlockMessageForNewVersion('user-1', 'project-with-59-versions')).toBeNull();
    expect(pool.query).toHaveBeenCalledTimes(1);
  });

  it('asks whether the limit is reached instead of counting every row (DBP-1.9, #7192)', async () => {
    pool.query
      .mockImplementationOnce(async () => ({
        rowCount: 1,
        rows: [{ plan_code: 'free', max_tenants: 1, max_projects: 5, max_versions: 3 }],
      }))
      .mockImplementationOnce(async () => ({ rows: [] }));
    expect(await getPlanBlockMessageForNewVersion('user-1', 'project-1')).toBeNull();
    const [sql, params] = pool.query.mock.calls[1];
    expect(sql).toBe(VERSIONS_AT_LIMIT_SQL);
    expect(sql).toContain('OFFSET $2 LIMIT 1');
    expect(sql).not.toMatch(/count\(/i);
    // Two rows skipped: a third live version of this project means the plan of three is full.
    expect(params).toEqual(['project-1', 2]);
    // Room: the count used to word a refusal is never read.
    expect(pool.query).toHaveBeenCalledTimes(2);
  });

  it('counts only live projects and versions, so a staged import does not use the plan', () => {
    expect(PROJECTS_AT_LIMIT_SQL).toContain('p.deleted_at IS NULL');
    expect(VERSIONS_AT_LIMIT_SQL).toContain('v.deleted_at IS NULL');
  });

  it('counts neither the sample project nor API Library items toward projects (#8116)', () => {
    for (const sql of [PROJECTS_AT_LIMIT_SQL, PROJECTS_COUNT_SQL]) {
      expect(sql).toContain('AND p.publishable');
      expect(sql).toContain('AND NOT p.is_sample');
    }
  });

  it("counts one project's versions, never another's, and not the sample's (#8116)", () => {
    for (const sql of [VERSIONS_AT_LIMIT_SQL, VERSIONS_COUNT_SQL]) {
      expect(sql).toContain('WHERE v.project_id = $1');
      expect(sql).toContain('NOT p.is_sample');
      expect(sql).not.toContain('tenant_users');
    }
  });

  it('blocks without probing when the plan allows none', async () => {
    pool.query
      .mockImplementationOnce(async () => ({
        rowCount: 1,
        rows: [{ plan_code: 'free', max_tenants: 1, max_projects: 0, max_versions: 0 }],
      }))
      .mockImplementationOnce(async () => ({ rows: [{ used: 0 }] }));
    expect(await getPlanBlockMessageForNewProject('user-1')).toContain('You have 0 projects, and your free plan allows 0.');
    // The entitlements and the count for the message; no OFFSET probe.
    expect(pool.query).toHaveBeenCalledTimes(2);
    expect(pool.query.mock.calls[1][0]).toBe(PROJECTS_COUNT_SQL);
  });
});
