/**
 * Consent tracking for an agreement's data sharing — CAG-2.2 (#6982): the shapes REST answers, the
 * words the Consent tab shows, the checks of the **Record consent** form and the BFF's body pickers.
 *
 * Consent is recorded **per shared class** (a class the agreement's Data sharing tab names) in an
 * append-only log: a grant is never edited; revoking it, or the lifecycle engine finding it expired,
 * adds an entry that ends it. Pure functions only — no React, no fetch.
 */

/** A grant's status. An active grant past its expiry already reads `expired`. */
export type ConsentStatus = 'active' | 'revoked' | 'expired';

/** Who granted consent. */
export type GrantingPartyKind = 'organization' | 'data_subject';

/** How consent was collected. */
export type CollectionMethod = 'explicit_opt_in' | 'implied' | 'contractual_obligation';

/** The agreement-wide consent status. */
export type AggregateConsent = 'all_consented' | 'partial' | 'missing' | 'no_data_sharing';

/** One consent grant as REST answers it. */
export interface ConsentGrant {
  id: string;
  class_schema_id: string;
  project_slug: string;
  version_label: string;
  class_name: string;
  granting_party: string;
  granting_party_kind: GrantingPartyKind;
  granting_party_reference?: string | null;
  collection_method: CollectionMethod;
  granted_at: string;
  expires_at?: string | null;
  evidence_urls: string[];
  note?: string | null;
  recorded_by?: string | null;
  recorded_at: string;
  status: ConsentStatus;
  expiring_soon: boolean;
  ended_at?: string | null;
  ended_by?: string | null;
  ended_reason?: string | null;
}

/** One entry of a grant's log: the grant, or the revocation or expiry that ended it. */
export interface ConsentEntry {
  entry_id: string;
  grant_id: string;
  status: ConsentStatus;
  recorded_at: string;
  recorded_by?: string | null;
  note?: string | null;
}

/** A grant with its log. */
export interface ConsentGrantDetail extends ConsentGrant {
  entries: ConsentEntry[];
}

/** How consent stands for one shared class. */
export interface ConsentClass {
  class_schema_id: string | null;
  project_slug: string;
  version_label: string;
  class_name: string;
  consented: boolean;
  active_grants: number;
  expiring_soon: number;
  next_expiry?: string | null;
}

/** `GET …/consent/status`. */
export interface ConsentSummary {
  agreement_id: string;
  agreement_status: string;
  accepts_consent: boolean;
  status: AggregateConsent;
  classes_total: number;
  classes_consented: number;
  active_grants: number;
  expiring_soon: number;
  classes: ConsentClass[];
}

/** The body of `POST …/consent`. */
export interface ConsentGrantBody {
  class_schema_id: string;
  granting_party: string;
  granting_party_kind: GrantingPartyKind;
  granting_party_reference?: string;
  collection_method: CollectionMethod;
  granted_at?: string;
  expires_at?: string;
  evidence_urls: string[];
  note?: string;
}

/** The grant statuses, in the order the filter lists them. */
export const CONSENT_STATUS_IDS: readonly ConsentStatus[] = ['active', 'expired', 'revoked'];

/** A grant status as the tab shows it, and the badge word that colours it. */
export const CONSENT_STATUSES: Readonly<Record<ConsentStatus, { label: string; badge: string }>> = {
  active: { label: 'Active', badge: 'active' },
  expired: { label: 'Expired', badge: 'expired' },
  revoked: { label: 'Revoked', badge: 'revoked' },
};

/** The granting party kinds, as the form offers them. */
export const PARTY_KIND_IDS: readonly GrantingPartyKind[] = ['organization', 'data_subject'];
export const PARTY_KINDS: Readonly<Record<GrantingPartyKind, string>> = {
  organization: 'Organization',
  data_subject: 'Data subject',
};

/** The collection methods, as the form offers them. */
export const COLLECTION_METHOD_IDS: readonly CollectionMethod[] = [
  'explicit_opt_in',
  'implied',
  'contractual_obligation',
];
export const COLLECTION_METHODS: Readonly<Record<CollectionMethod, string>> = {
  explicit_opt_in: 'Explicit opt-in',
  implied: 'Implied',
  contractual_obligation: 'Contractual obligation',
};

/** The aggregate status as the tab shows it, and the badge word that colours it. */
export const AGGREGATE_CONSENT: Readonly<
  Record<AggregateConsent, { label: string; badge: string; hint: string }>
> = {
  all_consented: {
    label: 'All consented',
    badge: 'active',
    hint: 'Every shared class has active consent.',
  },
  partial: {
    label: 'Partial',
    badge: 'partial',
    hint: 'Some shared classes have no active consent.',
  },
  missing: { label: 'Missing', badge: 'failed', hint: 'No shared class has active consent yet.' },
  no_data_sharing: {
    label: 'No data shared',
    badge: 'draft',
    hint: 'The agreement shares no schema class, so it needs no consent.',
  },
};

/** The most evidence links one grant carries (REST checks the same number). */
export const MAX_EVIDENCE_URLS = 10;

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const DAY = /^\d{4}-\d{2}-\d{2}$/;

/**
 * Whether a string is an `http` or `https` URL with a host.
 *
 * @param value - The text.
 * @returns `true` for a link REST accepts as evidence.
 */
export function isEvidenceUrl(value: string): boolean {
  if (value.length > 2048) return false;
  try {
    const url = new URL(value);
    return (url.protocol === 'http:' || url.protocol === 'https:') && Boolean(url.host);
  } catch {
    return false;
  }
}

/**
 * The evidence links typed into the form: one per line, trimmed, blanks dropped, each once.
 *
 * @param text - The textarea's value.
 * @returns The links in order.
 */
export function evidenceLines(text: string): string[] {
  const out: string[] = [];
  for (const line of text.split('\n')) {
    const value = line.trim();
    if (value && !out.includes(value)) out.push(value);
  }
  return out;
}

/** What the **Record consent** form holds. Days are `YYYY-MM-DD` (an `<input type="date">`). */
export interface ConsentForm {
  classSchemaId: string;
  party: string;
  kind: GrantingPartyKind;
  reference: string;
  method: CollectionMethod;
  grantedOn: string;
  expiresOn: string;
  evidence: string;
  note: string;
}

/** The problems a form can have, by field. */
export type ConsentFormProblems = Partial<
  Record<'classSchemaId' | 'party' | 'grantedOn' | 'expiresOn' | 'evidence', string>
>;

/**
 * Check the form before it is sent.
 *
 * @param form - The form.
 * @param today - Today as `YYYY-MM-DD` (UTC).
 * @returns The problems by field; empty when the form can be sent.
 */
export function checkConsentForm(form: ConsentForm, today: string): ConsentFormProblems {
  const problems: ConsentFormProblems = {};
  if (!form.classSchemaId) problems.classSchemaId = 'Choose the shared class the consent covers.';
  if (!form.party.trim()) problems.party = 'Name who granted consent.';
  if (form.grantedOn && !DAY.test(form.grantedOn)) problems.grantedOn = 'Enter a date.';
  else if (form.grantedOn > today) problems.grantedOn = 'Consent cannot be granted in the future.';
  const granted = form.grantedOn || today;
  if (form.expiresOn && !DAY.test(form.expiresOn)) problems.expiresOn = 'Enter a date.';
  else if (form.expiresOn && form.expiresOn <= granted)
    problems.expiresOn = 'The expiry must be after the day consent was granted.';
  const links = evidenceLines(form.evidence);
  if (links.length > MAX_EVIDENCE_URLS)
    problems.evidence = `Attach at most ${MAX_EVIDENCE_URLS} links.`;
  else {
    const bad = links.find((link) => !isEvidenceUrl(link));
    if (bad) problems.evidence = `“${bad}” is not an http or https link.`;
  }
  return problems;
}

/**
 * The request body for a checked form. A grant day is the start of that day (UTC) — or now when it
 * is today or left out, so a grant recorded today is not dated before it was given; an expiry is
 * the end of its day (UTC), so consent lasts through the day chosen.
 *
 * @param form - A form `checkConsentForm` passed.
 * @param today - Today as `YYYY-MM-DD` (UTC).
 * @returns The body.
 */
export function toConsentBody(form: ConsentForm, today: string): ConsentGrantBody {
  const body: ConsentGrantBody = {
    class_schema_id: form.classSchemaId,
    granting_party: form.party.trim(),
    granting_party_kind: form.kind,
    collection_method: form.method,
    evidence_urls: evidenceLines(form.evidence),
  };
  if (form.reference.trim()) body.granting_party_reference = form.reference.trim();
  if (form.grantedOn && form.grantedOn < today) body.granted_at = `${form.grantedOn}T00:00:00Z`;
  if (form.expiresOn) body.expires_at = `${form.expiresOn}T23:59:59Z`;
  if (form.note.trim()) body.note = form.note.trim();
  return body;
}

/**
 * A time as the tab shows it — its UTC day, the same for every reader.
 *
 * @param value - An ISO time, or nothing.
 * @returns E.g. `Dec 31, 2027`; an em dash when there is none.
 */
export function formatConsentDay(value: string | null | undefined): string {
  const ms = value ? Date.parse(value) : NaN;
  if (Number.isNaN(ms)) return '—';
  return new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeZone: 'UTC' }).format(ms);
}

/**
 * Where a grant's class lives, as one line.
 *
 * @param row - The grant or class.
 * @returns E.g. `crm · 2.1.0 · Customer`.
 */
export function consentClassLine(row: {
  project_slug: string;
  version_label: string;
  class_name: string;
}): string {
  return `${row.project_slug} · ${row.version_label} · ${row.class_name}`;
}

/**
 * The status line of a grant: when it expires, or how it ended.
 *
 * @param grant - The grant.
 * @returns E.g. `Expires Dec 31, 2027`, `Never expires`, `Revoked Dec 4, 2026`.
 */
export function grantTimeline(grant: ConsentGrant): string {
  if (grant.status === 'revoked') return `Revoked ${formatConsentDay(grant.ended_at)}`;
  if (grant.status === 'expired')
    return `Expired ${formatConsentDay(grant.ended_at ?? grant.expires_at)}`;
  return grant.expires_at ? `Expires ${formatConsentDay(grant.expires_at)}` : 'Never expires';
}

// ------------------------------------------------------------------------------- BFF pickers

const GRANT_FIELDS = new Set([
  'class_schema_id',
  'granting_party',
  'granting_party_kind',
  'granting_party_reference',
  'collection_method',
  'granted_at',
  'expires_at',
  'evidence_urls',
  'note',
]);

/**
 * Check a `POST /api/agreements/[id]/consent` body before it goes to REST: only the known fields,
 * of the right kinds. REST checks the rest (the class is shared, the times, the URLs).
 *
 * @param body - The parsed request body.
 * @returns The body to send, or why it is refused.
 */
export function pickConsentGrant(
  body: unknown,
): { ok: true; body: Record<string, unknown> } | { ok: false; error: string } {
  if (!body || typeof body !== 'object' || Array.isArray(body))
    return { ok: false, error: 'Send a JSON object.' };
  const doc = body as Record<string, unknown>;
  const extra = Object.keys(doc).find((key) => !GRANT_FIELDS.has(key));
  if (extra) return { ok: false, error: `${extra} is not a field of a consent grant.` };
  if (typeof doc.class_schema_id !== 'string' || !UUID.test(doc.class_schema_id))
    return { ok: false, error: 'class_schema_id must be a class schema id.' };
  if (typeof doc.granting_party !== 'string' || !doc.granting_party.trim())
    return { ok: false, error: 'granting_party is required.' };
  if (!(PARTY_KIND_IDS as readonly unknown[]).includes(doc.granting_party_kind))
    return { ok: false, error: 'granting_party_kind is organization or data_subject.' };
  if (!(COLLECTION_METHOD_IDS as readonly unknown[]).includes(doc.collection_method))
    return {
      ok: false,
      error: 'collection_method is explicit_opt_in, implied or contractual_obligation.',
    };
  for (const key of ['granting_party_reference', 'granted_at', 'expires_at', 'note']) {
    if (doc[key] !== undefined && doc[key] !== null && typeof doc[key] !== 'string')
      return { ok: false, error: `${key} must be text.` };
  }
  if (
    doc.evidence_urls !== undefined &&
    (!Array.isArray(doc.evidence_urls) ||
      !doc.evidence_urls.every((url) => typeof url === 'string'))
  )
    return { ok: false, error: 'evidence_urls must be a list of links.' };
  return { ok: true, body: doc };
}

/**
 * Check a `POST /api/agreements/[id]/consent/[grantId]/revoke` body: a non-blank `reason`.
 *
 * @param body - The parsed request body.
 * @returns The reason, or why the body is refused.
 */
export function pickRevokeBody(
  body: unknown,
): { ok: true; reason: string } | { ok: false; error: string } {
  if (!body || typeof body !== 'object' || Array.isArray(body))
    return { ok: false, error: 'Send a JSON object.' };
  const doc = body as Record<string, unknown>;
  const extra = Object.keys(doc).find((key) => key !== 'reason');
  if (extra) return { ok: false, error: `${extra} is not a field of a revocation.` };
  if (typeof doc.reason !== 'string' || !doc.reason.trim())
    return { ok: false, error: 'Say why consent is revoked.' };
  if (doc.reason.length > 1000)
    return { ok: false, error: 'The reason is at most 1000 characters.' };
  return { ok: true, reason: doc.reason.trim() };
}

/**
 * The query a `GET /api/agreements/[id]/consent` passes to REST: `status`, `class_schema_id`,
 * `limit` and `cursor`, each checked; anything else is dropped.
 *
 * @param params - The request's search params.
 * @returns The query string (without `?`), or why it is refused.
 */
export function pickConsentListQuery(
  params: URLSearchParams,
): { ok: true; query: string } | { ok: false; error: string } {
  const out = new URLSearchParams();
  const status = params.get('status');
  if (status) {
    if (!(CONSENT_STATUS_IDS as readonly string[]).includes(status))
      return { ok: false, error: 'status is active, expired or revoked.' };
    out.set('status', status);
  }
  const cls = params.get('class_schema_id');
  if (cls) {
    if (!UUID.test(cls)) return { ok: false, error: 'class_schema_id must be a class schema id.' };
    out.set('class_schema_id', cls);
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

/**
 * Whether a string is a consent grant id.
 *
 * @param value - The path segment.
 * @returns `true` for a UUID.
 */
export function isConsentGrantId(value: string): boolean {
  return UUID.test(value);
}
