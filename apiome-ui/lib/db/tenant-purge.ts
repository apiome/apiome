/**
 * How long a deleted workspace can be restored before it is purged (RCU-7, #7811; owner decision on
 * #7782: soft delete, then purge after 30 days).
 *
 * `APIOME_TENANT_PURGE_GRACE_DAYS` is read by this app (the restore window) and by apiome-rest (when
 * the workspace's stored files and rows are deleted), so set the same value for both.
 */

/** The waiting period when the setting is absent or unusable. */
export const DEFAULT_TENANT_PURGE_GRACE_DAYS = 30;

/**
 * Read the waiting period from the environment.
 *
 * @param value The raw setting; `APIOME_TENANT_PURGE_GRACE_DAYS` when omitted.
 * @returns Whole days, at least 1; {@link DEFAULT_TENANT_PURGE_GRACE_DAYS} for anything else.
 */
export function tenantPurgeGraceDays(value: string | undefined = process.env.APIOME_TENANT_PURGE_GRACE_DAYS): number {
  const days = Number(value);
  return Number.isInteger(days) && days >= 1 ? days : DEFAULT_TENANT_PURGE_GRACE_DAYS;
}
