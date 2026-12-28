import { DEFAULT_FREE_MAX_TENANTS } from '../auth/tenant-membership-context-mapping';

/**
 * The one meaning of a negative plan limit (RCU-5, #7809): `-1` (or any negative value) is
 * **unlimited**, for `max_tenants`, `max_projects`, `max_library_items` and `max_versions` alike. `0` allows none.
 */
export const UNLIMITED_LIMIT = -1;

/** The `plan_code` of an account with no license, or whose license is disabled. */
export const FREE_PLAN_CODE = 'free';

/** The plan limits that columns hold. */
export type EntitlementLimits = {
  max_tenants: number;
  max_projects: number;
  max_library_items: number;
  max_versions: number;
};

/**
 * The Free plan's limits (#8116): 5 projects, 5 API Library items (#8118) and unlimited versions. They are the column defaults
 * of `apiome.user_entitlements` (V071, raised by V508) and the values self-signup and first-tenant
 * provisioning write. They apply to an account with no
 * `user_entitlements` row, to one whose license was removed, and to one whose license is disabled.
 */
export const FREE_ENTITLEMENT_LIMITS: Readonly<EntitlementLimits> = Object.freeze({
  max_tenants: DEFAULT_FREE_MAX_TENANTS,
  max_projects: 5,
  max_library_items: 5,
  max_versions: UNLIMITED_LIMIT,
});

/**
 * Whether a plan limit means "no limit".
 *
 * @param limit A `max_tenants`, `max_projects`, `max_library_items` or `max_versions` value.
 * @returns True for any negative value ({@link UNLIMITED_LIMIT}).
 */
export function isUnlimitedLimit(limit: number): boolean {
  return limit < 0;
}

/**
 * Maps `licenses.seats` JSONB into the columns stored on `apiome.user_entitlements`.
 * Omitted keys fall back to the Free plan ({@link FREE_ENTITLEMENT_LIMITS}),
 * except `max_library_items`: a plan that does not name it allows as many as projects (#8118), as
 * `apiome.plan_item_room` reads it.
 * Any negative numeric value is kept as {@link UNLIMITED_LIMIT}.
 *
 * Kept outside `plan-entitlements.ts` so that file can remain a Server Actions module (`'use server'`)
 * with only async exports.
 *
 * @param seats The license's `seats`, as an object or the JSON string pg may return.
 * @returns The four limits.
 */
export function entitlementLimitsFromLicenseSeats(seats: unknown): EntitlementLimits {
  let raw: unknown = seats;
  if (typeof seats === 'string') {
    try {
      raw = JSON.parse(seats) as unknown;
    } catch {
      raw = {};
    }
  }
  const s =
    raw && typeof raw === 'object' && !Array.isArray(raw) ? (raw as Record<string, unknown>) : {};

  const pick = (key: string, fallback: number): number => {
    const v = s[key];
    if (v === undefined || v === null) return fallback;
    const n = typeof v === 'number' ? v : Number.parseInt(String(v), 10);
    if (!Number.isFinite(n)) return fallback;
    if (isUnlimitedLimit(n)) return UNLIMITED_LIMIT;
    return Math.min(Number.MAX_SAFE_INTEGER, Math.floor(n));
  };

  const maxProjects = pick('max_projects', FREE_ENTITLEMENT_LIMITS.max_projects);
  return {
    max_tenants: pick('max_tenants', FREE_ENTITLEMENT_LIMITS.max_tenants),
    max_projects: maxProjects,
    max_library_items: pick('max_library_items', maxProjects),
    max_versions: pick('max_versions', FREE_ENTITLEMENT_LIMITS.max_versions),
  };
}
