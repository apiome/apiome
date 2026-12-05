/**
 * Expiration and renewal of an agreement — CAG-2.3 (#6983): the shapes REST answers, the words the
 * **Renewal** tab shows, the checks of its settings form and the BFF's body pickers.
 *
 * * **Manual** renewal (the default): **Renew now** copies the agreement into a successor draft for
 *   the next period, which is negotiated and signed like any agreement.
 * * **Automatic** renewal: at the decision deadline the agreement is scheduled to renew with the same
 *   terms; any provider or consumer can opt out for 14 days; then the next period starts as a new
 *   version of the same agreement.
 * * **Notices** go out at the agreement's lead times (default 90, 60, 30 and 7 days before the end).
 *
 * Pure functions only — no React, no fetch.
 */

import { formatConsentDay } from './agreement-consent';
import type { AgreementStatus } from './agreements';

/** How an agreement renews. */
export type RenewalMode = 'manual' | 'auto';

/** A renewal's kind: the same agreement renewed by the engine, or a successor draft. */
export type RenewalType = 'auto' | 'manual';

/** Where a renewal stands. */
export type RenewalStatus = 'scheduled' | 'pending' | 'renewed' | 'opted_out' | 'cancelled';

/** One renewal as REST answers it (`RenewalOut`). */
export interface Renewal {
  id: string;
  agreement_id: string;
  agreement_title: string;
  new_agreement_id?: string | null;
  new_agreement_title?: string | null;
  new_agreement_status?: AgreementStatus | null;
  renewal_type: RenewalType;
  status: RenewalStatus;
  previous_end?: string | null;
  old_version: number;
  new_effective_start?: string | null;
  new_effective_end?: string | null;
  new_version?: number | null;
  opt_out_until?: string | null;
  requested_by?: string | null;
  created_at: string;
  renewed_at?: string | null;
  ended_at?: string | null;
  decided_by?: string | null;
  opted_out_party?: string | null;
  reason?: string | null;
}

/** An agreement's renewal state (`RenewalStateOut`). */
export interface RenewalState {
  agreement_id: string;
  title: string;
  status: AgreementStatus;
  version: number;
  mode: RenewalMode;
  notice_days: number[];
  decision_days: number;
  /** `false` while the agreement uses the default settings. */
  custom: boolean;
  updated_by?: string | null;
  updated_at?: string | null;
  effective_start?: string | null;
  effective_end?: string | null;
  days_left?: number | null;
  decision_deadline?: string | null;
  next_period?: { start: string; end: string } | null;
  opt_out_window_days: number;
  current?: Renewal | null;
  decided?: Renewal | null;
  renewed_from?: Renewal | null;
  opt_out_parties: string[];
  can_configure: boolean;
  can_renew: boolean;
  can_opt_out: boolean;
}

/** The body of `PUT …/renewal-config`. */
export interface RenewalConfigBody {
  mode: RenewalMode;
  notice_days: number[];
  decision_days: number;
}

/** The lead times of the renewal notices when an agreement does not say. */
export const DEFAULT_NOTICE_DAYS: readonly number[] = [90, 60, 30, 7];
/** The decision deadline, in days before the end, when an agreement does not say. */
export const DEFAULT_DECISION_DAYS = 30;
/** How long the parties have to opt out of a scheduled auto-renewal. */
export const OPT_OUT_WINDOW_DAYS = 14;
/** The most lead times, and the longest (REST checks the same). */
export const MAX_NOTICES = 6;
export const MAX_LEAD_DAYS = 365;
/** The longest reason REST keeps. */
export const MAX_REASON = 1000;

/** The modes in the order the radio group shows them. */
export const RENEWAL_MODE_IDS: readonly RenewalMode[] = ['manual', 'auto'];

/** A mode as the tab shows it. */
export const RENEWAL_MODES: Readonly<Record<RenewalMode, { label: string; hint: string }>> = {
  manual: {
    label: 'Manual renewal',
    hint: 'Somebody renews the agreement with Renew now: a draft for the next period, negotiated and signed again.',
  },
  auto: {
    label: 'Automatic renewal',
    hint: 'At the decision deadline it renews with the same terms, unless a provider or consumer opts out within 14 days.',
  },
};

/** A renewal status as the tab shows it, and the badge word that colours it. */
export const RENEWAL_STATUSES: Readonly<Record<RenewalStatus, { label: string; badge: string }>> = {
  scheduled: { label: 'Scheduled', badge: 'queued' },
  pending: { label: 'In negotiation', badge: 'pending' },
  renewed: { label: 'Renewed', badge: 'completed' },
  opted_out: { label: 'Opted out', badge: 'ignored' },
  cancelled: { label: 'Cancelled', badge: 'archived' },
};

/** A renewal kind as the tab shows it. */
export const RENEWAL_TYPES: Readonly<Record<RenewalType, string>> = {
  auto: 'Automatic',
  manual: 'Manual',
};

/**
 * A day as the tab shows it (`Jun 30, 2027`), or `—`.
 *
 * @param value - An ISO date or date-time.
 * @returns The day in words.
 */
export function formatRenewalDay(value: string | null | undefined): string {
  return formatConsentDay(value);
}

/**
 * A period as the tab shows it (`Jul 1, 2027 – Jun 30, 2028`), or `—` without both ends.
 *
 * @param start - The first day.
 * @param end - The last day.
 * @returns The period in words.
 */
export function periodText(
  start: string | null | undefined,
  end: string | null | undefined,
): string {
  if (!start || !end) return '—';
  return `${formatRenewalDay(start)} – ${formatRenewalDay(end)}`;
}

/**
 * How long is left until the end date, in words.
 *
 * @param days - `days_left` from REST.
 * @returns `Ends today`, `Ends in 1 day`, `Ends in 45 days`, `Ended 3 days ago`, or `No end date`.
 */
export function daysLeftText(days: number | null | undefined): string {
  if (days === null || days === undefined) return 'No end date';
  if (days === 0) return 'Ends today';
  if (days > 0) return `Ends in ${days} ${days === 1 ? 'day' : 'days'}`;
  const ago = -days;
  return `Ended ${ago} ${ago === 1 ? 'day' : 'days'} ago`;
}

/**
 * Lead times as one line (`90, 60, 30 and 7 days before the end`).
 *
 * @param days - The lead times.
 * @returns The line.
 */
export function noticeDaysText(days: readonly number[]): string {
  const sorted = [...days].sort((a, b) => b - a);
  if (!sorted.length) return 'No notices';
  const words =
    sorted.length === 1
      ? String(sorted[0])
      : `${sorted.slice(0, -1).join(', ')} and ${sorted[sorted.length - 1]}`;
  return `${words} ${sorted.length === 1 && sorted[0] === 1 ? 'day' : 'days'} before the end`;
}

/** A banner the tab shows about where the renewal stands. */
export interface RenewalBanner {
  tone: 'info' | 'warn' | 'ok' | 'neutral';
  text: string;
  /** A link to the successor draft or the agreement renewed, when there is one. */
  link?: { href: string; label: string };
  /** Whether the banner offers **Opt out**. */
  optOut?: boolean;
}

/**
 * The banner of the renewal in progress or decided, if any — what a reader needs first.
 *
 * @param state - The renewal state.
 * @param tabHref - Builds the link to another agreement's tab.
 * @returns The banner, or `null` when nothing is in progress or decided.
 */
export function renewalBanner(
  state: RenewalState,
  tabHref: (id: string) => string,
): RenewalBanner | null {
  const current = state.current;
  if (current?.status === 'scheduled') {
    return {
      tone: 'warn',
      text: `Renews automatically with the same terms for ${periodText(
        current.new_effective_start,
        current.new_effective_end,
      )}. Any provider or consumer can opt out until ${formatRenewalDay(current.opt_out_until)}.`,
      optOut: state.can_opt_out,
    };
  }
  if (current?.status === 'pending' && current.new_agreement_id) {
    return {
      tone: 'info',
      text: `A renewal for ${periodText(
        current.new_effective_start,
        current.new_effective_end,
      )} is being negotiated. It is complete when the renewal draft is signed.`,
      link: { href: tabHref(current.new_agreement_id), label: 'Open the renewal draft' },
    };
  }
  const decided = state.decided;
  if (decided?.status === 'opted_out') {
    return {
      tone: 'neutral',
      text: `${decided.opted_out_party ?? 'A party'} opted out of the renewal. The agreement ends on ${formatRenewalDay(
        decided.previous_end,
      )}.`,
    };
  }
  if (decided?.status === 'renewed' && decided.new_agreement_id) {
    return {
      tone: 'ok',
      text: `Renewed for ${periodText(decided.new_effective_start, decided.new_effective_end)} by a new agreement.`,
      link: { href: tabHref(decided.new_agreement_id), label: 'Open the renewed agreement' },
    };
  }
  if (state.renewed_from) {
    return {
      tone: 'info',
      text: `This agreement renews ${state.renewed_from.agreement_title} (version ${state.renewed_from.old_version}).`,
      link: { href: tabHref(state.renewed_from.agreement_id), label: 'Open the earlier agreement' },
    };
  }
  return null;
}

/**
 * What one history row says beyond its status: who opted out and why, the successor, the version.
 *
 * @param renewal - The renewal.
 * @param agreementId - The agreement whose tab is open (a row may be the one it is the successor of).
 * @returns The line.
 */
export function renewalDetail(renewal: Renewal, agreementId: string): string {
  if (renewal.new_agreement_id === agreementId) {
    return `Renewal of ${renewal.agreement_title} (version ${renewal.old_version})`;
  }
  if (renewal.status === 'opted_out') {
    return `${renewal.opted_out_party ?? 'A party'} opted out${renewal.reason ? `: ${renewal.reason}` : ''}`;
  }
  if (renewal.status === 'renewed' && renewal.renewal_type === 'auto') {
    return `Version ${renewal.new_version ?? '—'} carries the new period`;
  }
  if (renewal.renewal_type === 'manual' && renewal.new_agreement_title) {
    return `Draft: ${renewal.new_agreement_title}${renewal.reason ? ` — ${renewal.reason}` : ''}`;
  }
  return renewal.reason ?? '';
}

// ------------------------------------------------------------------------------- settings form

/** The settings form as typed: numbers stay text until saved. */
export interface RenewalForm {
  mode: RenewalMode;
  noticeDays: string[];
  decisionDays: string;
}

/** What is wrong with the form. */
export interface RenewalFormProblems {
  noticeDays?: string;
  decisionDays?: string;
}

/**
 * The form filled from the saved settings.
 *
 * @param state - The renewal state.
 * @returns The form.
 */
export function formFromState(
  state: Pick<RenewalState, 'mode' | 'notice_days' | 'decision_days'>,
): RenewalForm {
  return {
    mode: state.mode,
    noticeDays: state.notice_days.map(String),
    decisionDays: String(state.decision_days),
  };
}

/** A whole number of days written in a field, or `NaN`. */
function wholeDays(text: string): number {
  return /^\s*\d+\s*$/.test(text) ? Number.parseInt(text, 10) : Number.NaN;
}

/**
 * Check the form as REST would.
 *
 * @param form - The form.
 * @returns The problems; empty when it can be saved.
 */
export function checkRenewalForm(form: RenewalForm): RenewalFormProblems {
  const problems: RenewalFormProblems = {};
  const days = form.noticeDays.map(wholeDays);
  if (!days.length) {
    problems.noticeDays = 'Keep at least one notice.';
  } else if (days.length > MAX_NOTICES) {
    problems.noticeDays = `At most ${MAX_NOTICES} notices.`;
  } else if (days.some((day) => Number.isNaN(day) || day < 1 || day > MAX_LEAD_DAYS)) {
    problems.noticeDays = `Each notice is a whole number of days from 1 to ${MAX_LEAD_DAYS}.`;
  } else if (new Set(days).size !== days.length) {
    problems.noticeDays = 'Each notice needs a different number of days.';
  }
  const decision = wholeDays(form.decisionDays);
  if (Number.isNaN(decision) || decision < 1 || decision > MAX_LEAD_DAYS) {
    problems.decisionDays = `A whole number of days from 1 to ${MAX_LEAD_DAYS}.`;
  } else if (form.mode === 'auto' && decision < OPT_OUT_WINDOW_DAYS) {
    problems.decisionDays = `At least ${OPT_OUT_WINDOW_DAYS} days for automatic renewal, so the opt-out window closes before the end.`;
  }
  return problems;
}

/**
 * The body to save; call after {@link checkRenewalForm} found nothing.
 *
 * @param form - The form.
 * @returns The body, lead times longest first.
 */
export function toRenewalBody(form: RenewalForm): RenewalConfigBody {
  return {
    mode: form.mode,
    notice_days: form.noticeDays.map(wholeDays).sort((a, b) => b - a),
    decision_days: wholeDays(form.decisionDays),
  };
}

/**
 * Whether the form says what is saved (nothing to save).
 *
 * @param form - The form.
 * @param state - The saved settings.
 * @returns `true` when nothing changed.
 */
export function sameSettings(
  form: RenewalForm,
  state: Pick<RenewalState, 'mode' | 'notice_days' | 'decision_days'>,
): boolean {
  if (Object.keys(checkRenewalForm(form)).length) return false;
  const body = toRenewalBody(form);
  const saved = [...state.notice_days].sort((a, b) => b - a);
  return (
    body.mode === state.mode &&
    body.decision_days === state.decision_days &&
    body.notice_days.length === saved.length &&
    body.notice_days.every((day, index) => day === saved[index])
  );
}

// --------------------------------------------------------------------------------- BFF pickers

/** A picker's answer: the checked value, or why it was refused. */
type Picked<T> = ({ ok: true } & T) | { ok: false; error: string };

/**
 * Check a `PUT …/renewal-config` body before it goes to REST.
 *
 * @param raw - The parsed JSON.
 * @returns `{ ok, body }` with only the known fields, or the refusal.
 */
export function pickRenewalConfig(raw: unknown): Picked<{ body: RenewalConfigBody }> {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw))
    return { ok: false, error: 'Send the renewal settings.' };
  const value = raw as Record<string, unknown>;
  if (value.mode !== 'manual' && value.mode !== 'auto') {
    return { ok: false, error: 'mode must be manual or auto.' };
  }
  const days = value.notice_days;
  if (
    !Array.isArray(days) ||
    !days.length ||
    days.length > MAX_NOTICES ||
    days.some((day) => !Number.isInteger(day) || day < 1 || day > MAX_LEAD_DAYS)
  ) {
    return {
      ok: false,
      error: `notice_days must be 1 to ${MAX_NOTICES} whole numbers of days from 1 to ${MAX_LEAD_DAYS}.`,
    };
  }
  const decision = value.decision_days;
  if (
    !Number.isInteger(decision) ||
    (decision as number) < 1 ||
    (decision as number) > MAX_LEAD_DAYS
  ) {
    return { ok: false, error: `decision_days must be a whole number from 1 to ${MAX_LEAD_DAYS}.` };
  }
  return {
    ok: true,
    body: { mode: value.mode, notice_days: days as number[], decision_days: decision as number },
  };
}

/** Trim an optional reason; `undefined` when blank. Refuses a non-string or one that is too long. */
function pickReason(value: unknown): Picked<{ reason?: string }> {
  if (value === undefined || value === null) return { ok: true };
  if (typeof value !== 'string') return { ok: false, error: 'reason must be text.' };
  const reason = value.trim();
  if (reason.length > MAX_REASON)
    return { ok: false, error: `reason is at most ${MAX_REASON} characters.` };
  return reason ? { ok: true, reason } : { ok: true };
}

/**
 * Check a `POST …/renew` body (optional `reason`).
 *
 * @param raw - The parsed JSON, or `null` for no body.
 * @returns `{ ok, body }`, or the refusal.
 */
export function pickRenewBody(raw: unknown): Picked<{ body: { reason?: string } }> {
  if (raw === null || raw === undefined) return { ok: true, body: {} };
  if (typeof raw !== 'object' || Array.isArray(raw))
    return { ok: false, error: 'Send a JSON object.' };
  const reason = pickReason((raw as Record<string, unknown>).reason);
  if (!reason.ok) return reason;
  return { ok: true, body: reason.reason ? { reason: reason.reason } : {} };
}

/**
 * Check a `POST …/opt-out-renewal` body (`party`, optional `reason`).
 *
 * @param raw - The parsed JSON.
 * @returns `{ ok, body }`, or the refusal.
 */
export function pickOptOutBody(raw: unknown): Picked<{ body: { party: string; reason?: string } }> {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw))
    return { ok: false, error: 'Name the party opting out.' };
  const value = raw as Record<string, unknown>;
  const party = typeof value.party === 'string' ? value.party.trim() : '';
  if (!party || party.length > 200) return { ok: false, error: 'Name the party opting out.' };
  const reason = pickReason(value.reason);
  if (!reason.ok) return reason;
  return { ok: true, body: reason.reason ? { party, reason: reason.reason } : { party } };
}

/**
 * Check the history query: `limit` (1–200) and `cursor` pass through.
 *
 * @param params - The request's search parameters.
 * @returns `{ ok, query }` with only the known parameters, or the refusal.
 */
export function pickRenewalListQuery(params: URLSearchParams): Picked<{ query: string }> {
  const out = new URLSearchParams();
  const limit = params.get('limit');
  if (limit !== null) {
    if (!/^\d+$/.test(limit) || Number(limit) < 1 || Number(limit) > 200) {
      return { ok: false, error: 'limit must be from 1 to 200.' };
    }
    out.set('limit', limit);
  }
  const cursor = params.get('cursor');
  if (cursor) {
    if (cursor.length > 512) return { ok: false, error: 'That is not a cursor.' };
    out.set('cursor', cursor);
  }
  return { ok: true, query: out.toString() };
}
