/**
 * The negotiation of an agreement in review — CAG-1.4 (#6978): the shapes REST answers, the pure
 * rules the **Negotiate** tab draws from, and the checks the BFF runs before a body is sent on.
 *
 * - **Threads** — comments are flat in REST (`parent_id` names the comment that opened a thread);
 *   {@link buildThreads} groups them, {@link threadsOn} picks one clause's or the agreement's.
 * - **Diff** — {@link diffAgreement} compares two contents clause by clause (matched by term `id`)
 *   and field by field, for "current vs. proposed" before a proposal is sent and "what changed in
 *   version N" after.
 * - **History** — {@link historyEntries} merges lifecycle events and comments into one timeline.
 *
 * Pure: no React, no fetch.
 */

import {
  STATUS_LABELS,
  summarizeTerm,
  termHeading,
  type AgreementParty,
  type AgreementStatus,
  type AgreementTerm,
} from '@lib/agreements';

/** The longest comment, summary and approval note REST accepts. */
export const MAX_COMMENT_BODY = 4000;
export const MAX_SUMMARY = 1000;
export const MAX_NOTE = 1000;

/** The most comments the Negotiate tab reads (five pages of 200). */
export const MAX_COMMENTS_SHOWN = 1000;

/** One negotiation comment as REST answers it (`AgreementCommentOut`). */
export interface AgreementComment {
  id: string;
  /** The clause it is on; `null` for the agreement as a whole. */
  term_id: string | null;
  /** The comment that opened its thread; `null` for one that opens a thread. */
  parent_id: string | null;
  /** The version the agreement was at when it was written. */
  version: number;
  body: string;
  author?: string | null;
  created_at: string;
}

/** One party's row of the approval checklist (`AgreementPartyApprovalOut`). */
export interface PartyApproval {
  party: string;
  role: AgreementParty['role'];
  required: boolean;
  approved: boolean;
  approved_by?: string | null;
  approved_at?: string | null;
  note?: string | null;
  last_approved_version?: number | null;
}

/** An agreement's approval state (`AgreementApprovalsOut`). */
export interface ApprovalState {
  status: AgreementStatus;
  version: number;
  complete: boolean;
  missing: string[];
  parties: PartyApproval[];
}

/** One lifecycle event (`AgreementEventOut`); `renew` and `opt_out` come from CAG-2.3 (#6983). */
export interface AgreementEvent {
  id: string;
  action:
    | 'create'
    | 'update'
    | 'submit'
    | 'activate'
    | 'terminate'
    | 'propose'
    | 'approve'
    | 'sign'
    | 'expire'
    | 'violate'
    | 'restore'
    | 'renew'
    | 'opt_out';
  from_status?: AgreementStatus | null;
  to_status: AgreementStatus;
  version: number;
  reason?: string | null;
  party?: string | null;
  actor?: string | null;
  at: string;
}

/** The content two versions are compared by: an agreement, or a version snapshot. */
export interface AgreementContentLike {
  title: string;
  description?: string | null;
  parties: AgreementParty[];
  terms: AgreementTerm[];
  effective_start?: string | null;
  effective_end?: string | null;
  renewal_date?: string | null;
  legal_text?: string | null;
}

// ------------------------------------------------------------------------------------- threads

/** A comment that opened a thread, with its replies oldest first. */
export interface CommentThread {
  root: AgreementComment;
  replies: AgreementComment[];
}

/**
 * Group flat comments into threads, in the order their opening comments were written.
 *
 * @param comments - The comments, oldest first.
 * @returns The threads. A reply whose opening comment was not read (beyond the page cap) opens a
 *   thread of its own, so nothing read is hidden.
 */
export function buildThreads(comments: readonly AgreementComment[]): CommentThread[] {
  const threads = new Map<string, CommentThread>();
  for (const comment of comments) {
    if (!comment.parent_id) threads.set(comment.id, { root: comment, replies: [] });
  }
  for (const comment of comments) {
    if (!comment.parent_id) continue;
    const thread = threads.get(comment.parent_id);
    if (thread) thread.replies.push(comment);
    else threads.set(comment.id, { root: comment, replies: [] });
  }
  return [...threads.values()];
}

/**
 * The threads on one clause, or on the agreement as a whole.
 *
 * @param threads - Every thread ({@link buildThreads}).
 * @param termId - The clause's id, or `null` for the agreement's general discussion.
 * @returns The matching threads.
 */
export function threadsOn(
  threads: readonly CommentThread[],
  termId: string | null,
): CommentThread[] {
  return threads.filter((thread) => (thread.root.term_id ?? null) === termId);
}

/**
 * How many comments a set of threads holds, replies included.
 *
 * @param threads - The threads.
 * @returns The count.
 */
export function countComments(threads: readonly CommentThread[]): number {
  return threads.reduce((sum, thread) => sum + 1 + thread.replies.length, 0);
}

// ---------------------------------------------------------------------------------------- diff

/** How one clause differs between two versions. */
export interface TermChange {
  kind: 'added' | 'removed' | 'changed' | 'unchanged';
  /** The clause before (absent for `added`). */
  before?: AgreementTerm;
  /** The clause after (absent for `removed`). */
  after?: AgreementTerm;
}

/** One field of the agreement that differs. */
export interface FieldChange {
  label: string;
  before: string;
  after: string;
}

/** Everything that differs between two contents. */
export interface AgreementDiff {
  terms: TermChange[];
  fields: FieldChange[];
  /** Whether anything differs at all. */
  changed: boolean;
}

/**
 * A clause's content as comparable text: its fields in a fixed order, unset optional ones left out.
 *
 * @param term - The clause.
 * @returns The canonical text.
 */
function termKey(term: AgreementTerm): string {
  const entries = Object.entries(term as unknown as Record<string, unknown>)
    .filter(([, value]) => value !== undefined && value !== null && value !== '')
    .sort(([a], [b]) => a.localeCompare(b));
  return JSON.stringify(entries);
}

/**
 * Compare two lists of clauses. Clauses are matched by `id`; a clause without one is matched by its
 * whole content.
 *
 * @param before - The current clauses.
 * @param after - The proposed clauses.
 * @returns One change per clause: the proposed clauses in their order, then the removed ones.
 */
export function diffTerms(
  before: readonly AgreementTerm[],
  after: readonly AgreementTerm[],
): TermChange[] {
  const handle = (term: AgreementTerm) => (term.id ? `id:${term.id}` : `content:${termKey(term)}`);
  const old = new Map(before.map((term) => [handle(term), term]));
  const changes: TermChange[] = [];
  for (const term of after) {
    const was = old.get(handle(term));
    if (!was) {
      changes.push({ kind: 'added', after: term });
      continue;
    }
    old.delete(handle(term));
    changes.push({
      kind: termKey(was) === termKey(term) ? 'unchanged' : 'changed',
      before: was,
      after: term,
    });
  }
  for (const term of old.values()) changes.push({ kind: 'removed', before: term });
  return changes;
}

/**
 * Compare two contents of an agreement.
 *
 * @param before - The current content.
 * @param after - The proposed (or newer) content.
 * @returns The clause changes, the other fields that differ, and whether anything does. Moving a
 *   clause without changing it counts as a change of the agreement (`Clause order`).
 */
export function diffAgreement(
  before: AgreementContentLike,
  after: AgreementContentLike,
): AgreementDiff {
  const terms = diffTerms(before.terms, after.terms);
  const fields: FieldChange[] = [];
  const text = (value: string | null | undefined, empty: string) => value?.trim() || empty;
  const compare = (label: string, was: string, now: string) => {
    if (was !== now) fields.push({ label, before: was, after: now });
  };
  compare('Title', before.title, after.title);
  compare('Description', text(before.description, 'None'), text(after.description, 'None'));
  compare(
    'Parties',
    partiesWithRoles(before.parties) || 'None',
    partiesWithRoles(after.parties) || 'None',
  );
  compare(
    'Starts',
    text(before.effective_start, 'Not set'),
    text(after.effective_start, 'Not set'),
  );
  compare('Ends', text(before.effective_end, 'Not set'), text(after.effective_end, 'Not set'));
  compare('Renewal', text(before.renewal_date, 'Not set'), text(after.renewal_date, 'Not set'));
  if (text(before.legal_text, '') !== text(after.legal_text, '')) {
    fields.push({
      label: 'Legal text',
      before: legalTextSize(before.legal_text),
      after: legalTextSize(after.legal_text),
    });
  }
  const order = (list: readonly AgreementTerm[]) => list.map((term) => term.id ?? '').join('\n');
  const kept = terms.every((change) => change.kind === 'unchanged');
  if (kept && order(before.terms) !== order(after.terms)) {
    fields.push({
      label: 'Clause order',
      before: before.terms.map(termHeading).join(', '),
      after: after.terms.map(termHeading).join(', '),
    });
  }
  return { terms, fields, changed: fields.length > 0 || !kept };
}

/**
 * The parties with their roles, for a diff row (`Acme (provider), Globex (consumer)`).
 *
 * @param parties - The parties.
 * @returns The line.
 */
function partiesWithRoles(parties: readonly AgreementParty[]): string {
  return parties.map((party) => `${party.name} (${party.role})`).join(', ');
}

/**
 * A legal text's size in words, for a diff row (the text itself is read on the Preview tab).
 *
 * @param text - The legal text.
 * @returns `None`, or its paragraph and character counts.
 */
function legalTextSize(text: string | null | undefined): string {
  const clean = text?.trim();
  if (!clean) return 'None';
  const paragraphs = clean.split(/\n\s*\n/).length;
  return `${paragraphs} ${paragraphs === 1 ? 'paragraph' : 'paragraphs'}, ${clean.length.toLocaleString('en-US')} characters`;
}

/**
 * A change's label on its diff row.
 *
 * @param change - The clause change.
 * @returns `Added`, `Removed`, `Changed` or `Unchanged`.
 */
export function changeLabel(change: TermChange): string {
  return {
    added: 'Added',
    removed: 'Removed',
    changed: 'Changed',
    unchanged: 'Unchanged',
  }[change.kind];
}

// ----------------------------------------------------------------------------------- approvals

/**
 * The line above the approval checklist.
 *
 * @param state - The approval state.
 * @returns E.g. `1 of 2 required parties have approved version 3.`
 */
export function approvalSummary(state: ApprovalState): string {
  const required = state.parties.filter((party) => party.required);
  const done = required.filter((party) => party.approved).length;
  if (required.length === 0) return 'This agreement has no party that must approve.';
  if (state.complete)
    return `Every required party has approved version ${state.version}. The agreement can be signed.`;
  return `${done} of ${required.length} required ${required.length === 1 ? 'party has' : 'parties have'} approved version ${state.version}.`;
}

/**
 * What a checklist row says under the party's name.
 *
 * @param row - The party's row.
 * @param version - The agreement's current version.
 * @param when - Formats a timestamp for display.
 * @returns The line.
 */
export function partyApprovalLine(
  row: PartyApproval,
  version: number,
  when: (iso: string) => string,
): string {
  if (!row.required) return 'Observer: follows the agreement and does not approve.';
  if (row.approved) {
    const by = row.approved_by ? `, recorded by ${row.approved_by}` : '';
    const at = row.approved_at ? ` on ${when(row.approved_at)}` : '';
    return `Approved version ${version}${by}${at}.`;
  }
  if (row.last_approved_version)
    return `Approved version ${row.last_approved_version}; version ${version} is waiting for approval.`;
  return `Version ${version} is waiting for approval.`;
}

// ------------------------------------------------------------------------------------- history

/** One line of the negotiation timeline. */
export interface HistoryEntry {
  /** Unique within the timeline. */
  key: string;
  kind: 'event' | 'comment';
  at: string;
  /** Who acted, or `Someone`. */
  actor: string;
  /** What happened, after the actor (`submitted the agreement for review`). */
  text: string;
  /** The comment's text or the event's reason, when there is one. */
  detail?: string;
  version: number;
}

/**
 * What an event did, in words.
 *
 * @param event - The event.
 * @returns The phrase after the actor's name.
 */
function eventText(event: AgreementEvent): string {
  switch (event.action) {
    case 'create':
      return 'created the draft';
    case 'update':
      return `edited the draft (version ${event.version})`;
    case 'submit':
      return `submitted version ${event.version} for review`;
    case 'propose':
      return `proposed changes (version ${event.version})`;
    case 'approve':
      return `recorded the approval of version ${event.version} for ${event.party ?? 'a party'}`;
    case 'sign':
      return `signed version ${event.version} for ${event.party ?? 'a party'}`;
    case 'activate':
      return `activated the agreement at version ${event.version}`;
    case 'terminate':
      return 'terminated the agreement';
    case 'renew':
      return `renewed the agreement for the next period (version ${event.version})`;
    case 'opt_out':
      return `recorded that ${event.party ?? 'a party'} opted out of the renewal`;
    default:
      return `moved the agreement to ${STATUS_LABELS[event.to_status] ?? event.to_status}`;
  }
}

/**
 * The negotiation timeline: every event and comment, newest first.
 *
 * @param events - The agreement's events.
 * @param comments - Its comments.
 * @param terms - The current clauses, to name the clause a comment is on.
 * @returns The entries.
 */
export function historyEntries(
  events: readonly AgreementEvent[],
  comments: readonly AgreementComment[],
  terms: readonly AgreementTerm[],
): HistoryEntry[] {
  const headings = new Map(
    terms.filter((term) => term.id).map((term) => [term.id, termHeading(term)]),
  );
  const entries: HistoryEntry[] = events.map((event) => ({
    key: `event-${event.id}`,
    kind: 'event',
    at: event.at,
    actor: event.actor || 'Someone',
    text: eventText(event),
    ...(event.reason ? { detail: event.reason } : {}),
    version: event.version,
  }));
  for (const comment of comments) {
    const where = comment.term_id
      ? `on ${headings.get(comment.term_id) ?? 'a clause no longer in the agreement'}`
      : 'on the agreement';
    entries.push({
      key: `comment-${comment.id}`,
      kind: 'comment',
      at: comment.created_at,
      actor: comment.author || 'Someone',
      text: `${comment.parent_id ? 'replied' : 'commented'} ${where}`,
      detail: comment.body,
      version: comment.version,
    });
  }
  // Newest first; events written in one transaction share a timestamp, so keep the input order then.
  return entries
    .map((entry, index) => ({ entry, index }))
    .sort((a, b) => b.entry.at.localeCompare(a.entry.at) || a.index - b.index)
    .map(({ entry }) => entry);
}

/**
 * Whether the current version came from a proposal, so "what changed" has something to show.
 *
 * @param events - The agreement's events.
 * @param version - The agreement's current version.
 * @returns The `propose` event that wrote the version, or `null`.
 */
export function proposalOf(
  events: readonly AgreementEvent[],
  version: number,
): AgreementEvent | null {
  return events.find((event) => event.action === 'propose' && event.version === version) ?? null;
}

/**
 * A clause's one-line description on a diff row.
 *
 * @param term - The clause, or nothing.
 * @returns Its summary, or an em dash for a side with no clause.
 */
export function termLine(term: AgreementTerm | undefined): string {
  return term ? summarizeTerm(term) : '—';
}

// ----------------------------------------------------------------------------------- BFF checks

type Picked<T> = { ok: true; body: T } | { ok: false; error: string };

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * Read a JSON object body with only the allowed keys.
 *
 * @param body - The parsed body.
 * @param allowed - The keys it may have.
 * @param what - What the body is, for the refusal (`a comment`).
 * @returns The object, or why it is refused.
 */
function pickObject(
  body: unknown,
  allowed: readonly string[],
  what: string,
): Picked<Record<string, unknown>> {
  if (!body || typeof body !== 'object' || Array.isArray(body))
    return { ok: false, error: 'Send a JSON object.' };
  const doc = body as Record<string, unknown>;
  const extra = Object.keys(doc).find((key) => !allowed.includes(key));
  if (extra) return { ok: false, error: `${extra} is not a field of ${what}.` };
  return { ok: true, body: doc };
}

/**
 * Read an optional version number.
 *
 * @param value - The body's `version`.
 * @returns The number, `null` when absent, or `false` when it is not a positive whole number.
 */
function pickVersion(value: unknown): number | null | false {
  if (value === undefined || value === null) return null;
  return typeof value === 'number' && Number.isInteger(value) && value >= 1 ? value : false;
}

/**
 * Check a comment before it is sent to REST (`POST /api/agreements/{id}/comments`).
 *
 * @param body - `{ body, term_id?, parent_id? }`.
 * @returns The body for REST, or why it is refused.
 */
export function pickCommentBody(body: unknown): Picked<Record<string, unknown>> {
  const picked = pickObject(body, ['body', 'term_id', 'parent_id'], 'a comment');
  if (!picked.ok) return picked;
  const doc = picked.body;
  if (typeof doc.body !== 'string' || !doc.body.trim())
    return { ok: false, error: 'Write a comment first.' };
  if (doc.body.length > MAX_COMMENT_BODY)
    return {
      ok: false,
      error: `A comment holds at most ${MAX_COMMENT_BODY} characters.`,
    };
  const out: Record<string, unknown> = { body: doc.body.trim() };
  if (doc.parent_id !== undefined && doc.parent_id !== null) {
    if (typeof doc.parent_id !== 'string' || !UUID.test(doc.parent_id))
      return { ok: false, error: 'parent_id is not a comment id.' };
    out.parent_id = doc.parent_id;
  } else if (doc.term_id !== undefined && doc.term_id !== null) {
    if (typeof doc.term_id !== 'string' || !doc.term_id || doc.term_id.length > 100)
      return { ok: false, error: 'term_id is not a clause id.' };
    out.term_id = doc.term_id;
  }
  return { ok: true, body: out };
}

/**
 * Check a proposal before it is sent to REST (`POST /api/agreements/{id}/propose`). The Negotiate
 * tab proposes clause changes, so the body is the whole new list of terms.
 *
 * @param body - `{ terms, summary?, version? }`.
 * @returns `{ terms, summary? }` for REST and the version for `If-Match`, or why it is refused.
 */
export function pickProposeBody(
  body: unknown,
):
  | { ok: true; body: Record<string, unknown>; version: number | null }
  | { ok: false; error: string } {
  const picked = pickObject(body, ['terms', 'summary', 'version'], 'a proposal');
  if (!picked.ok) return picked;
  const doc = picked.body;
  if (!Array.isArray(doc.terms)) return { ok: false, error: 'terms must be a list.' };
  if (doc.terms.length > 200) return { ok: false, error: 'An agreement holds at most 200 terms.' };
  if (!doc.terms.every((term) => term && typeof term === 'object' && !Array.isArray(term)))
    return { ok: false, error: 'Each term must be an object.' };
  const out: Record<string, unknown> = { terms: doc.terms };
  if (doc.summary !== undefined && doc.summary !== null) {
    if (typeof doc.summary !== 'string' || doc.summary.length > MAX_SUMMARY)
      return {
        ok: false,
        error: `summary must be text of at most ${MAX_SUMMARY} characters.`,
      };
    if (doc.summary.trim()) out.summary = doc.summary.trim();
  }
  const version = pickVersion(doc.version);
  if (version === false) return { ok: false, error: 'version must be a positive whole number.' };
  return { ok: true, body: out, version };
}

/**
 * Check an approval before it is sent to REST (`POST /api/agreements/{id}/approve`).
 *
 * @param body - `{ party, version?, note? }`.
 * @returns The body for REST, or why it is refused.
 */
export function pickApproveBody(body: unknown): Picked<Record<string, unknown>> {
  const picked = pickObject(body, ['party', 'version', 'note'], 'an approval');
  if (!picked.ok) return picked;
  const doc = picked.body;
  if (typeof doc.party !== 'string' || !doc.party.trim() || doc.party.length > 200)
    return { ok: false, error: 'party must name a party of the agreement.' };
  const out: Record<string, unknown> = { party: doc.party.trim() };
  const version = pickVersion(doc.version);
  if (version === false) return { ok: false, error: 'version must be a positive whole number.' };
  if (version !== null) out.version = version;
  if (doc.note !== undefined && doc.note !== null) {
    if (typeof doc.note !== 'string' || doc.note.length > MAX_NOTE)
      return {
        ok: false,
        error: `note must be text of at most ${MAX_NOTE} characters.`,
      };
    if (doc.note.trim()) out.note = doc.note.trim();
  }
  return { ok: true, body: out };
}

/**
 * Check the optional body of a status move (`POST /api/agreements/{id}/submit|activate`).
 *
 * @param body - Nothing, or `{ reason? }`.
 * @returns The body for REST (`null` for none), or why it is refused.
 */
export function pickTransitionBody(body: unknown): Picked<Record<string, unknown> | null> {
  if (body === null || body === undefined) return { ok: true, body: null };
  const picked = pickObject(body, ['reason'], 'a status move');
  if (!picked.ok) return picked;
  const reason = picked.body.reason;
  if (reason === undefined || reason === null || reason === '') return { ok: true, body: null };
  if (typeof reason !== 'string' || reason.length > 1000)
    return {
      ok: false,
      error: 'reason must be text of at most 1000 characters.',
    };
  return { ok: true, body: reason.trim() ? { reason: reason.trim() } : null };
}

/**
 * Read the query of the comments list, keeping only what the Negotiate tab uses.
 *
 * @param search - The browser's query.
 * @returns The query for REST, or why it is refused.
 */
export function pickCommentsQuery(
  search: URLSearchParams,
): { ok: true; query: string } | { ok: false; error: string } {
  const allowed = ['cursor', 'limit', 'term_id'];
  const extra = [...search.keys()].find((key) => !allowed.includes(key));
  if (extra) return { ok: false, error: `${extra} is not a parameter of this list.` };
  const query = new URLSearchParams();
  const cursor = search.get('cursor');
  if (cursor !== null) {
    if (!cursor || cursor.length > 500) return { ok: false, error: 'cursor is empty or too long.' };
    query.set('cursor', cursor);
  }
  const limit = search.get('limit');
  if (limit !== null) {
    const value = Number(limit);
    if (!Number.isInteger(value) || value < 1 || value > 200)
      return { ok: false, error: 'limit is 1 to 200.' };
    query.set('limit', String(value));
  }
  const termId = search.get('term_id');
  if (termId !== null) {
    if (!termId || termId.length > 100) return { ok: false, error: 'term_id is not a clause id.' };
    query.set('term_id', termId);
  }
  return { ok: true, query: query.toString() };
}

/**
 * A timestamp as the Negotiate tab shows it: the same text for every reader (UTC), so two people
 * discussing "the 14:05 comment" mean the same one.
 *
 * @param iso - An ISO timestamp.
 * @returns E.g. `Dec 4, 2026, 2:05 PM UTC`; the input when it is not a date.
 */
export function formatWhen(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const text = new Intl.DateTimeFormat('en-US', {
    dateStyle: 'medium',
    timeStyle: 'short',
    timeZone: 'UTC',
  }).format(date);
  return `${text.replace(/ /g, ' ')} UTC`;
}
