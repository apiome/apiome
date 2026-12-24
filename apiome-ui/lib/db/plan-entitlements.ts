const connectionPool = require('./db');
import {
  entitlementLimitsFromLicenseSeats,
  FREE_ENTITLEMENT_LIMITS,
  FREE_PLAN_CODE,
  isUnlimitedLimit,
} from './entitlement-limits-from-license-seats';

export type UserEntitlementRow = {
  plan_code: string;
  max_tenants: number;
  max_projects: number;
  max_versions: number;
};

/** Minimal query interface satisfied by both the global pool and a transaction client. */
type Queryable = { query: (text: string, params?: any[]) => Promise<any> };

/**
 * The user's entitlement row joined to their license, when that license is enabled. Selecting
 * `l.id` tells an assigned-but-disabled license (`license_id` set, `live_license_id` null) apart
 * from no license at all.
 */
export const ENTITLEMENTS_SQL = `SELECT
       ue.plan_code,
       ue.max_tenants,
       ue.max_projects,
       ue.max_versions,
       ue.license_id,
       l.id AS live_license_id,
       l.seats AS license_seats
     FROM apiome.user_entitlements ue
     LEFT JOIN apiome.licenses l ON l.id = ue.license_id AND l.enabled
     WHERE ue.user_id = $1`;

/** The Free plan, as an entitlement. */
function freeEntitlements(): UserEntitlementRow {
  return { plan_code: FREE_PLAN_CODE, ...FREE_ENTITLEMENT_LIMITS };
}

/**
 * The one source of a user's plan limits (RCU-5, #7809), read by every limit check: projects,
 * versions and tenants.
 *
 * - No `user_entitlements` row: the Free plan (never "no limit").
 * - An assigned license that is disabled (`licenses.enabled = false`): the Free plan; a disabled
 *   license grants nothing.
 * - An assigned, enabled license with `seats`: the limits in `seats`. The mirrored columns on
 *   `user_entitlements` can lag, so the license row wins.
 * - Otherwise (no license): the row's own columns, which removing a license resets to Free.
 *
 * A negative limit is unlimited ({@link isUnlimitedLimit}).
 *
 * @param userId The `apiome.users.id`.
 * @param client The transaction client, or the pool when omitted.
 * @returns The plan code and the three limits, never null.
 */
export async function getEntitlements(userId: string, client?: Queryable): Promise<UserEntitlementRow> {
  const db = client ?? connectionPool;
  const result = await db.query(ENTITLEMENTS_SQL, [userId]);
  const row = result.rows?.[0] as
    | {
        plan_code: string;
        max_tenants: number;
        max_projects: number;
        max_versions: number;
        license_id?: string | null;
        live_license_id?: string | null;
        license_seats?: unknown;
      }
    | undefined;
  if (!row) return freeEntitlements();

  if (row.license_id != null) {
    if (row.live_license_id == null) return freeEntitlements();
    if (row.license_seats != null) {
      return { plan_code: row.plan_code, ...entitlementLimitsFromLicenseSeats(row.license_seats) };
    }
  }

  return {
    plan_code: row.plan_code,
    max_tenants: Number(row.max_tenants),
    max_projects: Number(row.max_projects),
    max_versions: Number(row.max_versions),
  };
}

/**
 * The user's `max_tenants` entitlement for the tenant-cap gate (OLO-6.1, #4218).
 *
 * Read through {@link getEntitlements}, the same source as the project and version limits; the
 * apiome-rest guard (`provision_first_tenant`) resolves the limit by the same rules, so the
 * header never invites a "Create tenant" click the transaction would 403.
 *
 * @param userId The `apiome.users.id` of the authenticated user.
 * @returns The maximum tenants the user may belong to/create; negative is unlimited.
 */
export async function getMaxTenantsForUser(userId: string): Promise<number> {
  return (await getEntitlements(userId)).max_tenants;
}

/**
 * Give a new account the Free plan: a `user_entitlements` row on the catalog's Free license with
 * the Free limits. Does nothing when the account already has a row, or when the catalog has no
 * Free license (the account then has no row, which {@link getEntitlements} also reads as Free).
 *
 * @param userId The new account's `apiome.users.id`.
 * @param client The transaction client, or the pool when omitted.
 */
export async function insertFreeTierEntitlements(userId: string, client?: Queryable): Promise<void> {
  const db = client ?? connectionPool;
  await db.query(
    `INSERT INTO apiome.user_entitlements (user_id, plan_code, max_tenants, max_projects, max_versions, license_id)
     SELECT $1, l.license_type, $2, $3, $4, l.id
     FROM apiome.licenses l
     WHERE l.name = 'Free' AND l.license_type = 'free'
     LIMIT 1
     ON CONFLICT (user_id) DO NOTHING`,
    [
      userId,
      FREE_ENTITLEMENT_LIMITS.max_tenants,
      FREE_ENTITLEMENT_LIMITS.max_projects,
      FREE_ENTITLEMENT_LIMITS.max_versions,
    ]
  );
}

/**
 * The live projects of the tenants a user belongs to, one row per project. `OFFSET $2 LIMIT 1`
 * over it answers "does the user already have `$2` or more?" after reading at most `$2 + 1`
 * rows, where the count it replaces read every one (DBP-1.9, #7192).
 */
export const PROJECTS_AT_LIMIT_SQL = `SELECT 1
     FROM apiome.projects p
     INNER JOIN apiome.tenant_users tu ON tu.tenant_id = p.tenant_id AND tu.user_id = $1
     WHERE p.deleted_at IS NULL
     OFFSET $2 LIMIT 1`;

/** As {@link PROJECTS_AT_LIMIT_SQL}, for live versions of live projects. */
export const VERSIONS_AT_LIMIT_SQL = `SELECT 1
     FROM apiome.versions v
     INNER JOIN apiome.projects p ON p.id = v.project_id AND p.deleted_at IS NULL
     INNER JOIN apiome.tenant_users tu ON tu.tenant_id = p.tenant_id AND tu.user_id = $1
     WHERE v.deleted_at IS NULL
     OFFSET $2 LIMIT 1`;

/**
 * Whether a user already has at least `max` rows of a kind (projects or versions).
 *
 * A user is a member of a tenant once, so each project or version is read once. A project or
 * version staged by an import awaiting approval is not live and does not count until accepted.
 *
 * @param sql {@link PROJECTS_AT_LIMIT_SQL} or {@link VERSIONS_AT_LIMIT_SQL}.
 * @param userId The user.
 * @param max The plan's limit (0 or more).
 * @param client The transaction client, or the pool when omitted.
 * @returns True when another one would exceed the plan.
 */
async function atLimit(sql: string, userId: string, max: number, client?: Queryable): Promise<boolean> {
  if (max <= 0) return true;
  const db = client ?? connectionPool;
  const result = await db.query(sql, [userId, max - 1]);
  return (result.rows?.length ?? 0) > 0;
}

/** Returns an error message if another project would exceed the plan, otherwise null. */
export async function getPlanBlockMessageForNewProject(userId: string, client?: Queryable): Promise<string | null> {
  const ent = await getEntitlements(userId, client);
  if (isUnlimitedLimit(ent.max_projects)) return null;
  if (await atLimit(PROJECTS_AT_LIMIT_SQL, userId, ent.max_projects, client)) {
    return `Your ${ent.plan_code} plan allows up to ${ent.max_projects} project(s). Upgrade or remove a project to add another.`;
  }
  return null;
}

/** Returns an error message if another version would exceed the plan, otherwise null. */
export async function getPlanBlockMessageForNewVersion(userId: string, client?: Queryable): Promise<string | null> {
  const ent = await getEntitlements(userId, client);
  if (isUnlimitedLimit(ent.max_versions)) return null;
  if (await atLimit(VERSIONS_AT_LIMIT_SQL, userId, ent.max_versions, client)) {
    return `Your ${ent.plan_code} plan allows up to ${ent.max_versions} version(s). Upgrade or remove a version to add another.`;
  }
  return null;
}
