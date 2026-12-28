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
  PLAN_ITEM_ROOM_SQL,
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
      ).toEqual({ max_tenants: 2, max_projects: 999, max_library_items: 999, max_versions: 999 });
    });

    it('uses free-tier defaults for missing keys (5 projects, unlimited versions; #8116)', () => {
      expect(entitlementLimitsFromLicenseSeats({})).toEqual({
        max_tenants: 1,
        max_projects: 5,
        max_library_items: 5,
        max_versions: -1,
      });
    });

    it('parses JSON string seats from pg', () => {
      expect(entitlementLimitsFromLicenseSeats('{"max_projects":42}')).toEqual({
        max_tenants: 1,
        max_projects: 42,
        max_library_items: 42,
        max_versions: -1,
      });
    });

    it('reads a library limit of its own, and as many as projects when there is none (#8118)', () => {
      expect(entitlementLimitsFromLicenseSeats({ max_projects: 10, max_library_items: 3 }).max_library_items).toBe(3);
      expect(entitlementLimitsFromLicenseSeats({ max_projects: 3, max_library_items: -1 }).max_library_items).toBe(-1);
      expect(entitlementLimitsFromLicenseSeats({ max_projects: 10 }).max_library_items).toBe(10);
    });

    it('treats negative values as unlimited sentinel', () => {
      expect(entitlementLimitsFromLicenseSeats({ max_projects: -1 })).toEqual({
        max_tenants: 1,
        max_projects: -1,
        max_library_items: -1,
        max_versions: -1,
      });
    });
  });

  describe('one source for every limit (RCU-5, #7809)', () => {
    const PAID_LICENSE = '550e8400-e29b-41d4-a716-446655440000';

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
        max_library_items: 5,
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
        max_library_items: 5,
        max_versions: -1,
      });
    });

    it('uses the row\'s own columns when no license is assigned', async () => {
      pool.query.mockImplementationOnce(async () => ({
        rowCount: 1,
        rows: [{ plan_code: 'free', max_tenants: 2, max_projects: 4, max_library_items: 3, max_versions: 6, license_id: null }],
      }));
      expect(await getEntitlements('user-1')).toEqual({
        plan_code: 'free',
        max_tenants: 2,
        max_projects: 4,
        max_library_items: 3,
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
      expect(params).toEqual(['user-9', 1, 5, 5, -1]);
    });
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

  it('counts only live versions, so a staged import does not use the plan', () => {
    expect(VERSIONS_AT_LIMIT_SQL).toContain('v.deleted_at IS NULL');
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
        rows: [{ plan_code: 'free', max_tenants: 1, max_projects: 0, max_library_items: 0, max_versions: 0 }],
      }))
      .mockImplementationOnce(async () => ({ rows: [{ used: 0 }] }));
    expect(await getPlanBlockMessageForNewVersion('user-1', 'project-1')).toContain('This project has 0 versions');
    // The entitlements and the count for the message; no OFFSET probe.
    expect(pool.query).toHaveBeenCalledTimes(2);
    expect(pool.query.mock.calls[1][0]).toBe(VERSIONS_COUNT_SQL);
  });

  describe('projects and API Library items are decided in the database (#8118)', () => {
    /** Answer the next question as `apiome.plan_item_room` does. */
    const answer = (room: Record<string, unknown>) =>
      pool.query.mockImplementationOnce(async () => ({ rowCount: 1, rows: [room] }));

    it('says how many projects are used and allowed', async () => {
      answer({ plan_code: 'free', used: 5, allowed: 5, has_room: false });
      expect(await getPlanBlockMessageForNewProject('user-1', { tenantId: 'tenant-1' })).toBe(
        'You have 5 projects, and your free plan allows 5. ' +
          'The sample project and API Library items are not counted. ' +
          'Delete a project you no longer need, or upgrade your plan, to add another.'
      );
      expect(pool.query.mock.calls).toEqual([[PLAN_ITEM_ROOM_SQL, ['tenant-1', 'user-1', false, false]]]);
    });

    it('names the library limit when that is the one reached', async () => {
      answer({ plan_code: 'free', used: 1, allowed: 1, has_room: false });
      expect(await getPlanBlockMessageForNewProject('user-1', { tenantId: 'tenant-1', libraryItem: true })).toBe(
        'You have 1 API Library item, and your free plan allows 1. ' +
          'Projects are not counted. ' +
          'Delete a library item you no longer need, or upgrade your plan, to add another.'
      );
      expect(pool.query.mock.calls[0][1]).toEqual(['tenant-1', 'user-1', true, false]);
    });

    it('lets an unlimited plan, and one with room, add', async () => {
      answer({ plan_code: 'sponsor', used: null, allowed: -1, has_room: true });
      expect(await getPlanBlockMessageForNewProject('user-1', { tenantId: 'tenant-1' })).toBeNull();
      answer({ plan_code: 'free', used: 4, allowed: 5, has_room: true });
      expect(await getPlanBlockMessageForNewProject('user-1', { tenantId: 'tenant-1' })).toBeNull();
    });

    it('claims only on the transaction that adds the row', async () => {
      const client = { query: jest.fn(async () => ({ rows: [{ plan_code: 'free', used: 0, allowed: 5, has_room: true }] })) };
      await getPlanBlockMessageForNewProject('user-1', { tenantId: 'tenant-1', claim: true }, client);
      expect(client.query).toHaveBeenCalledWith(PLAN_ITEM_ROOM_SQL, ['tenant-1', 'user-1', false, true]);
      await expect(getPlanBlockMessageForNewProject('user-1', { tenantId: 'tenant-1', claim: true })).rejects.toThrow(
        'needs the transaction'
      );
      expect(pool.query).not.toHaveBeenCalled();
    });
  });
});
