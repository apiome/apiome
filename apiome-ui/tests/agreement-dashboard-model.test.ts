/**
 * The agreements dashboard's model — CAG-1.6 (#6980): the views and their counts, the status
 * badge, the end-date hint, the compliance score in words, a row's action and the `view` check.
 */

import {
  DASHBOARD_VIEWS,
  DASHBOARD_VIEW_IDS,
  daysUntil,
  endHint,
  formatDay,
  pickView,
  rowAction,
  scoreText,
  scoreTone,
  statusBadge,
  viewCount,
  type DashboardSummary,
} from '../lib/agreement-dashboard';
import { AGREEMENT_STATUSES, type Agreement, type AgreementTerm } from '../lib/agreements';
import { STATUS_TONE, type StatusTone } from '../src/app/components/ui/statusVocabulary';

const SUMMARY: DashboardSummary = {
  total: 12,
  active: 7,
  expiring_this_month: 2,
  expiring_soon: 4,
  violations: 1,
  as_of: '2026-12-04',
};

const TERM: AgreementTerm = {
  type: 'uptime',
  metric: 'uptime_percent',
  target: 99.9,
  window: 'monthly',
  breach_consequence: { type: 'notification' },
};

/** The tone a badge word is drawn in. */
const tone = (word: string): StatusTone => (STATUS_TONE as Record<string, StatusTone>)[word];

describe('the views', () => {
  it('are all, expiring and violations, with a tab, a caption and an empty state each', () => {
    expect(DASHBOARD_VIEW_IDS).toEqual(['all', 'expiring', 'violations']);
    expect(DASHBOARD_VIEW_IDS.map((id) => DASHBOARD_VIEWS[id].label)).toEqual([
      'All agreements',
      'Expiring soon',
      'Violations',
    ]);
    for (const id of DASHBOARD_VIEW_IDS) {
      expect(DASHBOARD_VIEWS[id].caption).toBeTruthy();
      expect(DASHBOARD_VIEWS[id].empty).toBeTruthy();
      expect(DASHBOARD_VIEWS[id].emptyHint).toMatch(/\.$/);
    }
  });

  it('count from the summary, and not at all without one', () => {
    expect(DASHBOARD_VIEW_IDS.map((id) => viewCount(SUMMARY, id))).toEqual([12, 4, 1]);
    expect(viewCount(null, 'all')).toBeNull();
  });

  it('accept only a known view, defaulting to all', () => {
    expect(pickView(null)).toBe('all');
    expect(pickView('expiring')).toBe('expiring');
    expect(pickView('violations')).toBe('violations');
    expect(pickView('drafts')).toBeNull();
    expect(pickView('')).toBeNull();
  });
});

describe('statusBadge', () => {
  it.each([
    [{ status: 'active', health: 'compliant' }, 'Active', 'ok'],
    [{ status: 'active', health: 'warning' }, 'Expiring soon', 'warn'],
    [{ status: 'active', health: 'violated' }, 'Violated', 'danger'],
    [{ status: 'violated', health: 'violated' }, 'Violated', 'danger'],
    [{ status: 'violated', health: null }, 'Violated', 'danger'],
    [{ status: 'draft', health: null }, 'Draft', 'neutral'],
    [{ status: 'expired', health: null }, 'Expired', 'neutral'],
    [{ status: 'in_review', health: null }, 'In review', 'warn'],
    [{ status: 'terminated', health: null }, 'Terminated', 'outline'],
    [{ status: 'active' }, 'Active', 'ok'],
  ] as const)('%j reads %s in %s', (agreement, label, expected) => {
    const badge = statusBadge(agreement as Pick<Agreement, 'status' | 'health'>);
    expect(badge.label).toBe(label);
    expect(tone(badge.word)).toBe(expected);
  });

  it('gives every status a word of the shared vocabulary', () => {
    for (const status of AGREEMENT_STATUSES) {
      expect(tone(statusBadge({ status, health: null }).word)).toBeDefined();
    }
  });

  it('does not let a stale health recolour an agreement that is no longer in effect', () => {
    expect(statusBadge({ status: 'expired', health: 'violated' }).label).toBe('Expired');
    expect(statusBadge({ status: 'draft', health: 'warning' }).label).toBe('Draft');
  });
});

describe('dates', () => {
  it('formats a day the same for every reader', () => {
    expect(formatDay('2027-12-31')).toBe('Dec 31, 2027');
    expect(formatDay('2027-01-01')).toBe('Jan 1, 2027');
    expect(formatDay(null)).toBe('—');
    expect(formatDay('soon')).toBe('—');
  });

  it('counts whole days between two days', () => {
    expect(daysUntil('2026-12-16', '2026-12-04')).toBe(12);
    expect(daysUntil('2026-12-04', '2026-12-04')).toBe(0);
    expect(daysUntil('2026-12-01', '2026-12-04')).toBe(-3);
    // Across a daylight-saving change the count is still whole.
    expect(daysUntil('2027-04-01', '2027-03-01')).toBe(31);
    expect(daysUntil(null, '2026-12-04')).toBeNull();
    expect(daysUntil('2026-12-16', null)).toBeNull();
  });

  it.each([
    ['active', '2026-12-16', 'In 12 days'],
    ['violated', '2026-12-05', 'In 1 day'],
    ['active', '2026-12-04', 'Ends today'],
    ['active', '2026-12-01', 'Ended'],
    ['active', '2027-03-04', 'In 90 days'],
    ['active', '2027-03-05', null],
    ['active', null, null],
    ['draft', '2026-12-16', null],
    ['expired', '2026-12-01', null],
  ] as const)('a %s agreement ending %s says %s', (status, effective_end, expected) => {
    expect(endHint({ status, effective_end }, '2026-12-04')).toBe(expected);
  });

  it('says nothing when the day counted from is unknown', () => {
    expect(endHint({ status: 'active', effective_end: '2026-12-16' }, null)).toBeNull();
  });
});

describe('the compliance score', () => {
  it('is green only at 100, red below 50', () => {
    expect([100, 99, 75, 50, 49, 0].map(scoreTone)).toEqual([
      'ok',
      'warn',
      'warn',
      'warn',
      'danger',
      'danger',
    ]);
  });

  it('reads as how many clauses have an open breach', () => {
    const four = [TERM, TERM, TERM, TERM];
    const base = { status: 'violated', open_breaches: 1, terms: four } as const;
    expect(scoreText({ ...base, status: 'active', compliance_score: 100, open_breaches: 0 })).toBe(
      '100%: no open breach in 4 clauses',
    );
    expect(scoreText({ ...base, compliance_score: 75 })).toBe(
      '75%: 1 of 4 clauses has an open breach',
    );
    expect(scoreText({ ...base, compliance_score: 50 })).toBe(
      '50%: 2 of 4 clauses have an open breach',
    );
    expect(scoreText({ ...base, compliance_score: 66, terms: [TERM, TERM, TERM] })).toBe(
      '66%: 1 of 3 clauses has an open breach',
    );
    expect(
      scoreText({ status: 'active', compliance_score: 100, open_breaches: 0, terms: [TERM] }),
    ).toBe('100%: no open breach in 1 clause');
  });

  it('says why there is none', () => {
    expect(
      scoreText({ status: 'draft', compliance_score: null, open_breaches: 0, terms: [TERM] }),
    ).toBe('Scored once the agreement is in effect');
    expect(
      scoreText({ status: 'active', compliance_score: null, open_breaches: 0, terms: [] }),
    ).toBe('No clauses to score');
    expect(scoreText({ status: 'expired', open_breaches: 0, terms: [TERM] })).toBe(
      'Scored once the agreement is in effect',
    );
  });
});

describe('rowAction', () => {
  it('edits a draft, negotiates a review and views the rest', () => {
    expect(rowAction('draft')).toEqual({ label: 'Edit terms', tab: 'terms' });
    expect(rowAction('in_review')).toEqual({ label: 'Negotiate', tab: 'negotiate' });
    for (const status of ['active', 'violated', 'expired', 'terminated'] as const) {
      expect(rowAction(status)).toEqual({ label: 'View', tab: 'preview' });
    }
  });
});
