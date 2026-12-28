/**
 * Display model of the Free license shown by the first-tenant onboarding
 * wizard's summary step (OLO-4.1, #4205).
 *
 * The values mirror what provisioning actually grants: the free-tier
 * entitlements seeded by `insertFreeTierEntitlements` (`FREE_ENTITLEMENT_LIMITS`
 * — 1 tenant, 5 projects, 5 API Library items, unlimited versions; #8116, #8118) plus the
 * curated sample project, which counts toward no limit. Once the license REST surface
 * lands (OLO-5.4, `GET /v1/tenants/{slug}/license`) this constant should be replaced by
 * live plan data.
 */

import { FREE_ENTITLEMENT_LIMITS, isUnlimitedLimit } from '../db/entitlement-limits-from-license-seats';

/**
 * Word a plan limit for the summary card.
 *
 * @param limit A plan limit; negative is unlimited.
 * @returns "Unlimited" for a negative limit, otherwise the number.
 */
export function formatPlanLimit(limit: number): string {
  return isUnlimitedLimit(limit) ? 'Unlimited' : String(limit);
}

/** One quota line of the plan summary. */
export interface FreeLicenseLimit {
  /** Human-readable name of the quota (e.g. "Projects"). */
  label: string;
  /** Granted amount, as display text (e.g. "1"). */
  value: string;
}

/** Static description of the Free plan for pre-confirmation display. */
export interface FreeLicenseSummary {
  /** Plan name as shown on the summary card. */
  planName: string;
  /** One-line explanation of what being on this plan means. */
  description: string;
  /** Quota lines granted by the plan. */
  limits: readonly FreeLicenseLimit[];
  /** Non-quota extras included with the plan. */
  includes: readonly string[];
}

/** The Free plan every first tenant is created on. */
export const FREE_LICENSE_SUMMARY: FreeLicenseSummary = {
  planName: 'Free',
  description:
    'Your organization starts on the Free plan — no payment details required.',
  limits: [
    { label: 'Tenants', value: String(FREE_ENTITLEMENT_LIMITS.max_tenants) },
    { label: 'Projects', value: formatPlanLimit(FREE_ENTITLEMENT_LIMITS.max_projects) },
    { label: 'API Library items', value: formatPlanLimit(FREE_ENTITLEMENT_LIMITS.max_library_items) },
    { label: 'API versions per project', value: formatPlanLimit(FREE_ENTITLEMENT_LIMITS.max_versions) },
  ],
  includes: [
    'Curated sample project so your workspace is not empty (it does not use up a project)',
  ],
};
