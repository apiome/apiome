/**
 * Consent revocation and data recall — CAG-2.5 (#6985): the shapes REST answers, the words the
 * Consent tab shows, the checks of the **Revoke consent** and recall-step forms and the BFF's body
 * pickers.
 *
 * Revoking a consent grant sends a **data recall notice** to the agreement's consumer parties: they
 * must delete or return the data shared under the grant by a compliance deadline (30 days unless the
 * revocation says otherwise). A consumer party **acknowledges** the notice and **confirms the
 * deletion**; a notice not confirmed by its deadline is escalated to the workspace administrators as
 * a compliance violation. A shared class whose last consent was revoked is **suspended**, and the
 * agreement becomes **Partially active**. Pure functions only — no React, no fetch.
 */

import type { ConsentGrantDetail } from './agreement-consent';

/** How a recall notice reads. */
export type RecallStatus = 'pending' | 'acknowledged' | 'completed' | 'overdue';

/** The `state` filter of the notice list. */
export type RecallState = 'open' | 'overdue' | 'completed' | 'all';

/** One data recall notice as REST answers it. */
export interface RecallNotice {
  id: string;
  grant_id: string;
  revocation_id: string;
  class_schema_id: string;
  project_slug: string;
  version_label: string;
  class_name: string;
  granting_party: string;
  consumer_parties: string[];
  reason: string;
  deadline_days: number;
  deadline_at: string;
  sent_by?: string | null;
  sent_at: string;
  status: RecallStatus;
  late: boolean;
  acknowledged_at?: string | null;
  acknowledged_party?: string | null;
  acknowledged_by?: string | null;
  acknowledged_note?: string | null;
  deletion_confirmed_at?: string | null;
  deletion_party?: string | null;
  deletion_confirmed_by?: string | null;
  deletion_note?: string | null;
  deletion_evidence_url?: string | null;
  escalated_at?: string | null;
  breach_id?: string | null;
}

/** What `POST …/consent/[grantId]/revoke` answers: the grant and what the revocation set off. */
export interface ConsentRevocation extends ConsentGrantDetail {
  recall_notice: RecallNotice;
  agreement_status: string;
  moved?: 'suspend' | 'terminate' | 'violate' | 'restore' | 'reinstate' | null;
}

/** The compliance deadline a revocation sets when nobody changes it, in days. */
export const DEFAULT_DEADLINE_DAYS = 30;

/** The longest deadline REST takes, in days. */
export const MAX_DEADLINE_DAYS = 365;

/** The longest reason or note REST takes, in characters. */
export const MAX_TEXT = 1000;

/** A notice status as the tab shows it, the badge word that colours it and what it means. */
export const RECALL_STATUSES: Readonly<
  Record<RecallStatus, { label: string; badge: string; hint: string }>
> = {
  pending: {
    label: 'Awaiting acknowledgement',
    badge: 'pending',
    hint: 'No consumer party has acknowledged the recall yet.',
  },
  acknowledged: {
    label: 'Acknowledged',
    badge: 'review',
    hint: 'Acknowledged; the deletion is not confirmed yet.',
  },
  completed: {
    label: 'Deletion confirmed',
    badge: 'active',
    hint: 'A consumer party confirmed the data is deleted or returned.',
  },
  overdue: {
    label: 'Overdue',
    badge: 'failed',
    hint: 'The deadline passed without a deletion confirmation: escalated as a compliance violation.',
  },
};

/** The notice list's filters, in the order the tab offers them. */
export const RECALL_STATE_IDS: readonly RecallState[] = ['open', 'overdue', 'completed', 'all'];
export const RECALL_STATES: Readonly<Record<RecallState, string>> = {
  open: 'Open',
  overdue: 'Overdue',
  completed: 'Completed',
  all: 'All notices',
};

/** How a status move a revocation made reads, for the toast after it. */
export const REVOCATION_MOVES: Readonly<Record<string, string>> = {
  suspend:
    'The class has no consent left: its sharing is suspended and the agreement is partially active.',
  terminate: 'No shared class has consent and the agreement has no clause: it is terminated.',
};

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * Whether a string is a recall notice id.
 *
 * @param value - The path segment.
 * @returns `true` for a UUID.
 */
export function isRecallNoticeId(value: string): boolean {
  return UUID.test(value);
}

/**
 * The names of an agreement's consumer parties, in their order.
 *
 * @param parties - The agreement's parties.
 * @returns The names of those whose role is `consumer`.
 */
export function consumerParties(parties: ReadonlyArray<{ name: string; role: string }>): string[] {
  return parties.filter((party) => party.role === 'consumer').map((party) => party.name);
}

/** What the **Revoke consent** dialog holds. */
export interface RevokeForm {
  reason: string;
  /** The deadline in days, as typed. */
  days: string;
}

/** The problems a revocation form can have, by field. */
export type RevokeFormProblems = Partial<Record<'reason' | 'days', string>>;

/**
 * Check the revocation form before it is sent.
 *
 * @param form - The form.
 * @returns The problems by field; empty when it can be sent.
 */
export function checkRevokeForm(form: RevokeForm): RevokeFormProblems {
  const problems: RevokeFormProblems = {};
  if (!form.reason.trim()) problems.reason = 'Say why consent is revoked.';
  else if (form.reason.trim().length > MAX_TEXT)
    problems.reason = `The reason is at most ${MAX_TEXT} characters.`;
  const days = Number(form.days);
  if (!/^\d+$/.test(form.days.trim()) || days < 1 || days > MAX_DEADLINE_DAYS)
    problems.days = `Enter a whole number of days from 1 to ${MAX_DEADLINE_DAYS}.`;
  return problems;
}

/**
 * The day a deadline falls on, as the dialog previews it.
 *
 * @param days - Days from now.
 * @param now - The current time (ms).
 * @returns E.g. `Jan 3, 2027`; an em dash for a number that is not a deadline.
 */
export function deadlineFromNow(days: number, now: number): string {
  if (!Number.isInteger(days) || days < 1 || days > MAX_DEADLINE_DAYS) return '—';
  return formatRecallDay(new Date(now + days * 86_400_000).toISOString());
}

/**
 * A time as the tab shows it — its UTC day, the same for every reader.
 *
 * @param value - An ISO time, or nothing.
 * @returns E.g. `Dec 31, 2027`; an em dash when there is none.
 */
export function formatRecallDay(value: string | null | undefined): string {
  const ms = value ? Date.parse(value) : NaN;
  if (Number.isNaN(ms)) return '—';
  return new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeZone: 'UTC' }).format(ms);
}

/**
 * What to say about a notice's deadline.
 *
 * @param notice - The notice.
 * @param now - The current time (ms).
 * @returns E.g. `Due Jan 3, 2027 · 30 days left`, `Due today`, `Was due Jan 3, 2027`,
 *   `Confirmed Dec 10, 2026` (`… after the deadline` when late).
 */
export function recallDeadlineLine(notice: RecallNotice, now: number): string {
  if (notice.status === 'completed') {
    const day = formatRecallDay(notice.deletion_confirmed_at);
    return notice.late ? `Confirmed ${day}, after the deadline` : `Confirmed ${day}`;
  }
  const due = formatRecallDay(notice.deadline_at);
  const left = Math.ceil((Date.parse(notice.deadline_at) - now) / 86_400_000);
  if (Number.isNaN(left) || left < 0 || notice.status === 'overdue') return `Was due ${due}`;
  if (left === 0) return 'Due today';
  return `Due ${due} · ${left} ${left === 1 ? 'day' : 'days'} left`;
}

/** Which step a recall dialog records. */
export type RecallStep = 'acknowledge' | 'confirm';

/** What a recall-step dialog holds. */
export interface RecallStepForm {
  party: string;
  note: string;
  /** Only when confirming the deletion. */
  evidence: string;
}

/** The problems a recall-step form can have, by field. */
export type RecallStepProblems = Partial<Record<'party' | 'note' | 'evidence', string>>;

/**
 * Whether a string is an `http` or `https` URL with a host.
 *
 * @param value - The text.
 * @returns `true` for a link REST accepts as evidence.
 */
function isHttpUrl(value: string): boolean {
  if (value.length > 2048) return false;
  try {
    const url = new URL(value);
    return (url.protocol === 'http:' || url.protocol === 'https:') && Boolean(url.host);
  } catch {
    return false;
  }
}

/**
 * Check a recall-step form before it is sent.
 *
 * @param form - The form.
 * @param parties - The agreement's consumer parties.
 * @returns The problems by field; empty when it can be sent.
 */
export function checkRecallStep(
  form: RecallStepForm,
  parties: readonly string[],
): RecallStepProblems {
  const problems: RecallStepProblems = {};
  if (!parties.includes(form.party)) problems.party = 'Choose the consumer party this is for.';
  if (form.note.trim().length > MAX_TEXT)
    problems.note = `The note is at most ${MAX_TEXT} characters.`;
  const evidence = form.evidence.trim();
  if (evidence && !isHttpUrl(evidence))
    problems.evidence = `“${evidence}” is not an http or https link.`;
  return problems;
}

/**
 * The request body for a checked recall-step form.
 *
 * @param step - Which step.
 * @param form - A form `checkRecallStep` passed.
 * @returns `{ party, note?, evidence_url? }` (the link only when confirming).
 */
export function toRecallStepBody(step: RecallStep, form: RecallStepForm): Record<string, string> {
  const body: Record<string, string> = { party: form.party };
  if (form.note.trim()) body.note = form.note.trim();
  if (step === 'confirm' && form.evidence.trim()) body.evidence_url = form.evidence.trim();
  return body;
}

/**
 * The steps still open on a notice: acknowledging until somebody has, confirming until it is done.
 *
 * @param notice - The notice.
 * @returns `{ acknowledge, confirm }`.
 */
export function openSteps(notice: RecallNotice): { acknowledge: boolean; confirm: boolean } {
  return {
    acknowledge: !notice.acknowledged_at && !notice.deletion_confirmed_at,
    confirm: !notice.deletion_confirmed_at,
  };
}

// ------------------------------------------------------------------------------- BFF pickers

/**
 * Check a `POST /api/agreements/[id]/consent/[grantId]/revoke` body: a non-blank `reason` and an
 * optional `recall_deadline_days` (1–365).
 *
 * @param body - The parsed request body.
 * @returns The body to send, or why it is refused.
 */
export function pickRevocation(
  body: unknown,
):
  | { ok: true; body: { reason: string; recall_deadline_days?: number } }
  | { ok: false; error: string } {
  if (!body || typeof body !== 'object' || Array.isArray(body))
    return { ok: false, error: 'Send a JSON object.' };
  const doc = body as Record<string, unknown>;
  const extra = Object.keys(doc).find((key) => key !== 'reason' && key !== 'recall_deadline_days');
  if (extra) return { ok: false, error: `${extra} is not a field of a revocation.` };
  if (typeof doc.reason !== 'string' || !doc.reason.trim())
    return { ok: false, error: 'Say why consent is revoked.' };
  if (doc.reason.length > MAX_TEXT)
    return { ok: false, error: `The reason is at most ${MAX_TEXT} characters.` };
  const out: { reason: string; recall_deadline_days?: number } = { reason: doc.reason.trim() };
  if (doc.recall_deadline_days !== undefined && doc.recall_deadline_days !== null) {
    const days = doc.recall_deadline_days;
    if (typeof days !== 'number' || !Number.isInteger(days) || days < 1 || days > MAX_DEADLINE_DAYS)
      return {
        ok: false,
        error: `recall_deadline_days is a whole number from 1 to ${MAX_DEADLINE_DAYS}.`,
      };
    out.recall_deadline_days = days;
  }
  return { ok: true, body: out };
}

/**
 * Check an acknowledge or confirm-deletion body: `party`, optional `note` and — when confirming —
 * an optional `evidence_url`. REST checks that the party is a consumer of the agreement.
 *
 * @param step - Which step the route records.
 * @param body - The parsed request body.
 * @returns The body to send, or why it is refused.
 */
export function pickRecallStep(
  step: RecallStep,
  body: unknown,
): { ok: true; body: Record<string, string> } | { ok: false; error: string } {
  if (!body || typeof body !== 'object' || Array.isArray(body))
    return { ok: false, error: 'Send a JSON object.' };
  const doc = body as Record<string, unknown>;
  const allowed = step === 'confirm' ? ['party', 'note', 'evidence_url'] : ['party', 'note'];
  const extra = Object.keys(doc).find((key) => !allowed.includes(key));
  if (extra) return { ok: false, error: `${extra} is not a field of this step.` };
  if (typeof doc.party !== 'string' || !doc.party.trim())
    return { ok: false, error: 'Name the consumer party.' };
  const out: Record<string, string> = { party: doc.party.trim() };
  for (const key of ['note', 'evidence_url']) {
    const value = doc[key];
    if (value === undefined || value === null || value === '') continue;
    if (typeof value !== 'string') return { ok: false, error: `${key} must be text.` };
    out[key] = value;
  }
  return { ok: true, body: out };
}

/**
 * The query a `GET /api/agreements/[id]/recall-notices` passes to REST: `state`, `limit` and
 * `cursor`, each checked; anything else is dropped.
 *
 * @param params - The request's search params.
 * @returns The query string (without `?`), or why it is refused.
 */
export function pickRecallListQuery(
  params: URLSearchParams,
): { ok: true; query: string } | { ok: false; error: string } {
  const out = new URLSearchParams();
  const state = params.get('state');
  if (state) {
    if (!(RECALL_STATE_IDS as readonly string[]).includes(state))
      return { ok: false, error: 'state is open, overdue, completed or all.' };
    out.set('state', state);
  }
  const limit = params.get('limit');
  if (limit) {
    const n = Number(limit);
    if (!Number.isInteger(n) || n < 1 || n > 200)
      return { ok: false, error: 'limit is a whole number from 1 to 200.' };
    out.set('limit', String(n));
  }
  const cursor = params.get('cursor');
  if (cursor) out.set('cursor', cursor);
  return { ok: true, query: out.toString() };
}
