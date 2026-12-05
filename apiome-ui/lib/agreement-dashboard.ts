/**
 * The agreements dashboard — CAG-1.6 (#6980).
 *
 * `/ade/dashboard/agreements` shows every agreement of the workspace with its status, parties,
 * dates and compliance score, under a summary bar (active, ending this month, violations) and
 * three views: **All agreements**, **Expiring soon** (in effect, ending within 90 days) and
 * **Violations** (violated, or with an open breach). apiome-rest decides what is in each view and
 * what each count is (`GET /agreements?view=…`, `GET /agreements/dashboard`); this module is the
 * screen's model, pure and shared by the screen, the BFF routes and the tests:
 *
 * - {@link DASHBOARD_VIEWS}: the views and how their tabs read;
 * - {@link statusBadge}: the badge of a row — green for an active agreement in good standing,
 *   yellow when it ends within 90 days, red when it is violated, gray for a draft or an expired one;
 * - {@link endHint}: "in 12 days" beside an end date that is near;
 * - {@link scoreTone} / {@link scoreText}: how a compliance score is drawn and read;
 * - {@link rowAction}: where a row's action leads, by status;
 * - {@link pickView}: the BFF's check of the `view` parameter.
 */

import { STATUS_LABELS, isInEffect, type Agreement, type AgreementStatus } from '@lib/agreements';

/** The dashboard's views (REST's `view`). */
export const DASHBOARD_VIEW_IDS = ['all', 'expiring', 'violations'] as const;

/** One view of the dashboard. */
export type DashboardView = (typeof DASHBOARD_VIEW_IDS)[number];

/** The counts REST answers (`AgreementDashboardOut`). */
export interface DashboardSummary {
  /** Every agreement of the workspace. */
  total: number;
  /** Agreements whose status is `active`. */
  active: number;
  /** Agreements in effect ending between today and the end of this calendar month. */
  expiring_this_month: number;
  /** Agreements in effect ending within 90 days — the Expiring soon view. */
  expiring_soon: number;
  /** Agreements that are violated or have an open breach — the Violations view. */
  violations: number;
  /** The day (UTC, `YYYY-MM-DD`) the counts were taken on. */
  as_of: string;
}

/** How each view's tab reads, what its table is called and what it says when it is empty. */
export const DASHBOARD_VIEWS: Readonly<
  Record<DashboardView, { label: string; caption: string; empty: string; emptyHint: string }>
> = {
  all: {
    label: 'All agreements',
    caption: 'Agreements in this workspace',
    empty: 'No agreements yet',
    emptyHint: 'Start one from a template, or create one with the REST API.',
  },
  expiring: {
    label: 'Expiring soon',
    caption: 'Agreements ending within 90 days',
    empty: 'Nothing is expiring soon',
    emptyHint: 'No agreement in effect ends within the next 90 days.',
  },
  violations: {
    label: 'Violations',
    caption: 'Agreements with an open breach',
    empty: 'No violations',
    emptyHint: 'No agreement has an open breach of one of its clauses.',
  },
};

/**
 * How many agreements a view holds, from the summary.
 *
 * @param summary - The dashboard counts, or `null` while they are not read.
 * @param view - The view.
 * @returns The count, or `null` when it is not known.
 */
export function viewCount(summary: DashboardSummary | null, view: DashboardView): number | null {
  if (!summary) return null;
  if (view === 'expiring') return summary.expiring_soon;
  if (view === 'violations') return summary.violations;
  return summary.total;
}

/** A row's badge: the status-vocabulary word (its colour) and the text. */
export interface StatusBadge {
  /** A word of `ui/statusVocabulary.ts`. */
  word: string;
  /** What the badge says. */
  label: string;
}

/** The badge word of each status when the agreement's health adds nothing. */
const STATUS_WORDS: Readonly<Record<AgreementStatus, string>> = {
  draft: 'draft',
  in_review: 'review',
  active: 'active',
  expired: 'paused',
  terminated: 'archived',
  violated: 'failed',
  partially_active: 'partial',
};

/**
 * The badge of an agreement on the dashboard.
 *
 * An agreement in effect is drawn by its health: **Active** in green when it is compliant,
 * **Expiring soon** in yellow when it ends within 90 days, **Violated** in red when a breach is
 * open (also while the lifecycle engine has not moved its status yet). **Partially active** (a
 * consent revocation suspended a shared class, CAG-2.5) reads in yellow. Every other status reads
 * as itself: a draft and an expired agreement in gray.
 *
 * @param agreement - Its `status` and `health`.
 * @returns The badge.
 */
export function statusBadge(agreement: Pick<Agreement, 'status' | 'health'>): StatusBadge {
  const inEffect = isInEffect(agreement.status);
  if (inEffect && agreement.health === 'violated') return { word: 'failed', label: 'Violated' };
  if (agreement.status === 'active' && agreement.health === 'warning')
    return { word: 'needs_attention', label: 'Expiring soon' };
  return { word: STATUS_WORDS[agreement.status], label: STATUS_LABELS[agreement.status] };
}

/** A `YYYY-MM-DD` day as a UTC timestamp, or `null` when it is not one. */
function dayMs(day: string | null | undefined): number | null {
  if (!day || !/^\d{4}-\d{2}-\d{2}$/.test(day)) return null;
  const ms = Date.parse(`${day}T00:00:00Z`);
  return Number.isNaN(ms) ? null : ms;
}

/**
 * A day as the dashboard shows it, the same for every reader.
 *
 * @param day - `YYYY-MM-DD`, or nothing.
 * @returns E.g. `Dec 31, 2027`; an em dash when there is no date.
 */
export function formatDay(day: string | null | undefined): string {
  const ms = dayMs(day);
  if (ms === null) return '—';
  return new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeZone: 'UTC' }).format(ms);
}

/**
 * Whole days from `asOf` to `day`.
 *
 * @param day - `YYYY-MM-DD`.
 * @param asOf - `YYYY-MM-DD`, the day counted from (REST's `as_of`).
 * @returns The days (negative when `day` has passed), or `null` when either is not a day.
 */
export function daysUntil(
  day: string | null | undefined,
  asOf: string | null | undefined,
): number | null {
  const end = dayMs(day);
  const start = dayMs(asOf);
  if (end === null || start === null) return null;
  return Math.round((end - start) / 86_400_000);
}

/**
 * What to say beside the end date of an agreement in effect that ends soon.
 *
 * @param agreement - Its `status` and `effective_end`.
 * @param asOf - The day counted from.
 * @returns `Ends today`, `In 1 day`, `In 12 days`, `Ended` (the engine has not expired it yet) — or
 *   `null` when the agreement is not in effect or ends more than 90 days from now.
 */
export function endHint(
  agreement: Pick<Agreement, 'status' | 'effective_end'>,
  asOf: string | null | undefined,
): string | null {
  if (!isInEffect(agreement.status)) return null;
  const days = daysUntil(agreement.effective_end, asOf);
  if (days === null || days > 90) return null;
  if (days < 0) return 'Ended';
  if (days === 0) return 'Ends today';
  return days === 1 ? 'In 1 day' : `In ${days} days`;
}

/**
 * The tone a compliance score is drawn in.
 *
 * @param score - 0 to 100.
 * @returns `ok` at 100, `danger` below 50, `warn` between.
 */
export function scoreTone(score: number): 'ok' | 'warn' | 'danger' {
  if (score >= 100) return 'ok';
  return score < 50 ? 'danger' : 'warn';
}

/**
 * A compliance score in words, for assistive tech and the cell's title.
 *
 * @param agreement - Its `compliance_score`, `open_breaches` and `terms`.
 * @returns E.g. `75%: 1 of 4 clauses has an open breach`; why there is none otherwise.
 */
export function scoreText(
  agreement: Pick<Agreement, 'status' | 'compliance_score' | 'open_breaches' | 'terms'>,
): string {
  const score = agreement.compliance_score;
  if (score === null || score === undefined) {
    const inEffect = isInEffect(agreement.status);
    return inEffect ? 'No clauses to score' : 'Scored once the agreement is in effect';
  }
  const clauses = agreement.terms.length;
  if (score >= 100)
    return `100%: no open breach in ${clauses} ${clauses === 1 ? 'clause' : 'clauses'}`;
  const breached = Math.max(1, Math.round((clauses * (100 - score)) / 100));
  return `${score}%: ${breached} of ${clauses} clauses ${breached === 1 ? 'has' : 'have'} an open breach`;
}

/** Where a row's action leads. */
export interface RowAction {
  /** The link's text. */
  label: string;
  /** The agreement tab it opens. */
  tab: 'terms' | 'negotiate' | 'sign' | 'preview';
}

/**
 * The action of a row, by status: a draft is edited, an agreement in review negotiated, anything
 * else read.
 *
 * @param status - The agreement's status.
 * @returns The action.
 */
export function rowAction(status: AgreementStatus): RowAction {
  if (status === 'draft') return { label: 'Edit terms', tab: 'terms' };
  if (status === 'in_review') return { label: 'Negotiate', tab: 'negotiate' };
  return { label: 'View', tab: 'preview' };
}

/**
 * Read the `view` the browser asked for.
 *
 * @param value - The query value, or `null` when it was not sent.
 * @returns The view (`all` when not sent), or `null` when it is not one.
 */
export function pickView(value: string | null): DashboardView | null {
  if (value === null) return 'all';
  return (DASHBOARD_VIEW_IDS as readonly string[]).includes(value)
    ? (value as DashboardView)
    : null;
}
