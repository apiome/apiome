/**
 * Retention policy for backups.
 *
 * A policy is two independent guards, both optional:
 *   - keepDays:  delete backups older than N days.
 *   - keepLast:  always keep the N most-recent backups regardless of age.
 *
 * The two compose conservatively: a backup is pruned only when it is BOTH older than `keepDays`
 * AND not among the `keepLast` most recent. That ordering means a quiet system that takes one
 * backup a week never prunes its only good copies just because they aged out. With neither guard
 * set, nothing is ever pruned (a deliberate, safe default).
 *
 * The policy is applied **per group** — one group per backup kind and scope (`full`, each tenant,
 * each project) — so frequent backups of one scope never count against another's `keepLast`
 * (RDB-4 / #7773: hourly tenant backups used to push the daily full out of the newest N). The
 * caller can also name backups that must survive whatever the policy says (`protectedIds`); the
 * engine uses that for the newest full backup whose checksum still verifies.
 */

import { CliError } from "../errors.js";

export type RetentionPolicy = {
  /** Delete backups strictly older than this many days. Undefined disables the age guard. */
  keepDays?: number;
  /** Always keep this many most-recent backups. Undefined disables the count guard. */
  keepLast?: number;
};

/** Default policy mirrored in the docs/runbook: 30-day window, never drop below 7 copies. */
export const DEFAULT_RETENTION: RetentionPolicy = { keepDays: 30, keepLast: 7 };

/** Parse a positive-integer option (keep-days / keep-last); undefined passes through. */
export function parseCount(value: string | undefined, label: string): number | undefined {
  if (value === undefined) return undefined;
  const n = Number(value);
  if (!Number.isInteger(n) || n < 0) {
    throw new CliError(`${label} must be a non-negative integer (got "${value}").`);
  }
  return n;
}

/** A minimal view of a backup needed for retention decisions. */
export type Retainable = {
  id: string;
  /** ISO 8601 creation timestamp. */
  createdAt: string;
  /** What the backup covers; backups of different kinds are retained independently. */
  kind?: string;
  /** Tenant of a scoped backup. */
  tenant?: string | null;
  /** Project of a project-scoped backup. */
  project?: string | null;
};

/** The retention group of a backup: its kind and scope. Backups without a kind share one group. */
export function retentionGroup(backup: Retainable): string {
  return JSON.stringify([backup.kind ?? "", backup.tenant ?? "", backup.project ?? ""]);
}

/**
 * Decide which backups to prune under `policy` as of `now`.
 *
 * Backups are split into groups (`retentionGroup`) and each group is evaluated on its own, newest
 * first: its `keepLast` newest are always retained, and of the remainder only those older than
 * `keepDays` are pruned. Items with an unparseable `createdAt` are never pruned (fail safe), and
 * neither is any id in `protectedIds`.
 *
 * @param backups - every backup in the directory.
 * @param policy - the guards to apply to each group.
 * @param now - the instant ages are measured from.
 * @param protectedIds - backups to keep regardless of the policy.
 * @returns the items to delete, newest first (the complement is what is kept).
 */
export function selectExpired<T extends Retainable>(
  backups: T[],
  policy: RetentionPolicy,
  now: Date,
  protectedIds: ReadonlySet<string> = new Set(),
): T[] {
  if (policy.keepDays === undefined && policy.keepLast === undefined) {
    return [];
  }
  const cutoffMs =
    policy.keepDays === undefined ? null : now.getTime() - policy.keepDays * 24 * 60 * 60 * 1000;

  // Newest first so, within a group, index < keepLast identifies the protected copies.
  const ordered = [...backups].sort((a, b) => b.createdAt.localeCompare(a.createdAt));
  const seenInGroup = new Map<string, number>();
  const expired: T[] = [];
  for (const backup of ordered) {
    const group = retentionGroup(backup);
    const index = seenInGroup.get(group) ?? 0;
    seenInGroup.set(group, index + 1);
    if (policy.keepLast !== undefined && index < policy.keepLast) {
      continue; // protected by the group's count guard
    }
    if (cutoffMs === null) {
      continue; // only a count guard is set, and this copy survived it
    }
    if (protectedIds.has(backup.id)) {
      continue; // named by the caller
    }
    const createdMs = Date.parse(backup.createdAt);
    if (Number.isNaN(createdMs)) {
      continue; // unparseable timestamp → never prune
    }
    if (createdMs < cutoffMs) {
      expired.push(backup);
    }
  }
  return expired;
}

/** True when a policy has at least one guard set (an empty policy prunes nothing). */
export function hasGuards(policy: RetentionPolicy): boolean {
  return policy.keepDays !== undefined || policy.keepLast !== undefined;
}

/** Human-readable description of a policy for status output. */
export function describeRetention(policy: RetentionPolicy): string {
  const parts: string[] = [];
  if (policy.keepDays !== undefined) parts.push(`keep ${policy.keepDays}d`);
  if (policy.keepLast !== undefined) parts.push(`keep last ${policy.keepLast}`);
  return parts.length > 0 ? parts.join(" · ") : "retain forever";
}
