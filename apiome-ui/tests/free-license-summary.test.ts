/**
 * @jest-environment node
 *
 * The onboarding wizard's plan card shows the limits the Free plan enforces (#8116).
 */

import { describe, expect, it } from '@jest/globals';

import { FREE_LICENSE_SUMMARY, formatPlanLimit } from '../lib/auth/free-license';
import { FREE_ENTITLEMENT_LIMITS } from '../lib/db/entitlement-limits-from-license-seats';

/** The card's limits, by label. */
function cardLimits(): Record<string, string> {
  return Object.fromEntries(FREE_LICENSE_SUMMARY.limits.map((limit) => [limit.label, limit.value]));
}

describe('the Free plan card', () => {
  it('shows 5 projects, 5 API Library items (#8118) and unlimited versions per project', () => {
    expect(cardLimits()).toEqual({
      Tenants: '1',
      Projects: '5',
      'API Library items': '5',
      'API versions per project': 'Unlimited',
    });
  });

  it('reads its numbers from the limits that are enforced', () => {
    expect(cardLimits()).toEqual({
      Tenants: String(FREE_ENTITLEMENT_LIMITS.max_tenants),
      Projects: formatPlanLimit(FREE_ENTITLEMENT_LIMITS.max_projects),
      'API Library items': formatPlanLimit(FREE_ENTITLEMENT_LIMITS.max_library_items),
      'API versions per project': formatPlanLimit(FREE_ENTITLEMENT_LIMITS.max_versions),
    });
  });

  it('says the sample project uses up no project', () => {
    expect(FREE_LICENSE_SUMMARY.includes.join(' ')).toContain('does not use up a project');
  });
});

describe('formatPlanLimit', () => {
  it('words a negative limit as Unlimited and keeps a number as it is', () => {
    expect(formatPlanLimit(-1)).toBe('Unlimited');
    expect(formatPlanLimit(0)).toBe('0');
    expect(formatPlanLimit(5)).toBe('5');
  });
});
