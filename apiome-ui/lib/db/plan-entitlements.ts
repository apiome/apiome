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
  max_library_items: number;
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
       ue.max_library_items,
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
 * The one source of a user's plan limits (RCU-5, #7809), read by the version and
 * tenant checks. Projects and API Library items are decided by `apiome.plan_item_room` in the
 * database, which resolves the plan by the same rules ({@link getPlanBlockMessageForNewProject}).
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
 * @returns The plan code and the limits, never null.
 */
export async function getEntitlements(userId: string, client?: Queryable): Promise<UserEntitlementRow> {
  const db = client ?? connectionPool;
  const result = await db.query(ENTITLEMENTS_SQL, [userId]);
  const row = result.rows?.[0] as
    | {
        plan_code: string;
        max_tenants: number;
        max_projects: number;
        max_library_items: number;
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
    max_library_items: Number(row.max_library_items),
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
    `INSERT INTO apiome.user_entitlements (user_id, plan_code, max_tenants, max_projects, max_library_items, max_versions, license_id)
     SELECT $1, l.license_type, $2, $3, $4, $5, l.id
     FROM apiome.licenses l
     WHERE l.name = 'Free' AND l.license_type = 'free'
     LIMIT 1
     ON CONFLICT (user_id) DO NOTHING`,
    [
      userId,
      FREE_ENTITLEMENT_LIMITS.max_tenants,
      FREE_ENTITLEMENT_LIMITS.max_projects,
      FREE_ENTITLEMENT_LIMITS.max_library_items,
      FREE_ENTITLEMENT_LIMITS.max_versions,
    ]
  );
}

/**
 * The plan's answer about one more project or API Library item (V518, #8118): workspace, user,
 * whether it is a library item, and whether to hold the room until the transaction ends.
 */
export const PLAN_ITEM_ROOM_SQL =
  'SELECT plan_code, used, allowed, has_room FROM apiome.plan_item_room($1::uuid, $2::uuid, $3, $4)';

/**
 * The live versions of one project, unless that project is the sample (#8116). A version limit
 * is per project: one project's versions never use up another's.
 */
const COUNTED_VERSIONS_FROM = `FROM apiome.versions v
     INNER JOIN apiome.projects p ON p.id = v.project_id AND NOT p.is_sample
     WHERE v.project_id = $1
       AND v.deleted_at IS NULL`;

/**
 * Whether the project `$1` already has `$2 + 1` or more counted versions. `OFFSET $2 LIMIT 1`
 * answers after reading at most `$2 + 1` rows, where a count reads every one (DBP-1.9, #7192).
 */
export const VERSIONS_AT_LIMIT_SQL = `SELECT 1
     ${COUNTED_VERSIONS_FROM}
     OFFSET $2 LIMIT 1`;

/** The number of counted versions of the project `$1`, read only to word a refusal. */
export const VERSIONS_COUNT_SQL = `SELECT COUNT(*)::int AS used
     ${COUNTED_VERSIONS_FROM}`;

/**
 * Word a count for a refusal: "1 project", "5 projects".
 *
 * @param n The count.
 * @param noun The singular noun.
 * @returns The count and the noun, plural unless `n` is 1.
 */
function counted(n: number, noun: string): string {
  return `${n} ${noun}${n === 1 ? '' : 's'}`;
}

/** What would be added, for {@link getPlanBlockMessageForNewProject}. */
export type NewPlanItem = {
  /** The workspace it is added to. */
  tenantId: string;
  /** An API Library item rather than a project. */
  libraryItem?: boolean;
  /**
   * Hold the room until the caller's transaction ends, so two imports at one moment cannot both
   * take the last place. Pass it, with that transaction's client, where the row is added or made
   * visible; leave it out only to look (an import staged for approval claims when it is accepted).
   */
  claim?: boolean;
};

/**
 * Whether the user's plan has room for another project or API Library item (#8116, #8118).
 *
 * `apiome.plan_item_room` decides, for this app and for apiome-rest alike. The two kinds are
 * counted on their own, and the sample project is not counted. apiome-rest words the refusal the
 * same (`app/plan_limits.py`).
 *
 * @param userId The user adding it, whose plan applies.
 * @param item What would be added.
 * @param client The transaction client; required with `claim`. The pool when omitted.
 * @returns Null when there is room; otherwise the refusal: how many are used, how many the plan
 *   allows, and what to do.
 */
export async function getPlanBlockMessageForNewProject(
  userId: string,
  item: NewPlanItem,
  client?: Queryable,
): Promise<string | null> {
  if (item.claim && !client) throw new Error('A plan claim needs the transaction that adds the row.');
  const libraryItem = item.libraryItem === true;
  const db = client ?? connectionPool;
  const result = await db.query(PLAN_ITEM_ROOM_SQL, [item.tenantId, userId, libraryItem, item.claim === true]);
  const room = result.rows[0] as { plan_code: string; used: number | null; allowed: number; has_room: boolean };
  if (room.has_room) return null;
  const used = Number(room.used ?? 0);
  return (
    `You have ${counted(used, libraryItem ? 'API Library item' : 'project')}, and your ${room.plan_code} plan allows ${room.allowed}. ` +
    (libraryItem ? 'Projects are not counted. ' : 'The sample project and API Library items are not counted. ') +
    `Delete a ${libraryItem ? 'library item' : 'project'} you no longer need, or upgrade your plan, to add another.`
  );
}

/**
 * Whether the user's plan has room for another version of a project (#8116). Versions are counted
 * per project, and the sample project's versions are not counted. Every seeded plan has no version
 * limit; an operator may set one.
 *
 * @param userId The user whose plan applies.
 * @param projectId The project that would get the version.
 * @param client The transaction client, or the pool when omitted.
 * @returns Null when there is room; otherwise the refusal: how many versions the project has, how
 *   many the plan allows per project, and what to do.
 */
export async function getPlanBlockMessageForNewVersion(
  userId: string,
  projectId: string,
  client?: Queryable,
): Promise<string | null> {
  const ent = await getEntitlements(userId, client);
  if (isUnlimitedLimit(ent.max_versions)) return null;
  const db = client ?? connectionPool;
  if (ent.max_versions > 0) {
    const last = await db.query(VERSIONS_AT_LIMIT_SQL, [projectId, ent.max_versions - 1]);
    if (!last.rows?.length) return null;
  }
  const used = Number((await db.query(VERSIONS_COUNT_SQL, [projectId]))?.rows?.[0]?.used ?? 0);
  return (
    `This project has ${counted(used, 'version')}, and your ${ent.plan_code} plan allows ${ent.max_versions} per project. ` +
    'Delete a version you no longer need, or upgrade your plan, to add another.'
  );
}
