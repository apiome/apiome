/**
 * Agreements and their SLA terms — CAG-1.2 (#6976), the SLA Definition Editor.
 *
 * An agreement (CAG-1.1, #6975) is an SLA agreement between organizations; its `terms` are the
 * clauses. This module is the editor's model, pure and shared by the screens, the BFF routes and
 * the tests:
 *
 * - the vocabulary — the five term types, the metrics each takes, the windows and the breach
 *   consequences — with the labels the screens show ({@link TERM_TYPES}, {@link WINDOWS},
 *   {@link BREACH_TYPES});
 * - {@link checkTerm}: the same consistency rules apiome-rest's `app.agreement_model` applies
 *   (an uptime target is a percentage above 0 and at most 100, a rate limit is a whole number…),
 *   so the dialog says what is wrong before anything is sent — REST still checks every write;
 * - {@link summarizeTerm}: the one-line human-readable summary of a clause ("99.9% uptime measured
 *   monthly; breach triggers 10% service credit"), and {@link termHeading} / {@link termFacts}
 *   for the clause cards and the legal-style preview;
 * - {@link moveTerm}: reordering (drag and drop, or the keyboard's move buttons);
 * - {@link pickTermsPatch}: the BFF's check of the editor's save body.
 */

/** The agreements area of the app. */
export const AGREEMENTS_ROUTE = '/ade/dashboard/agreements';

/** The lifecycle statuses (REST's `Status`). */
export const AGREEMENT_STATUSES = [
  'draft',
  'in_review',
  'active',
  'expired',
  'terminated',
  'violated',
  'partially_active',
] as const;

/** One lifecycle status. */
export type AgreementStatus = (typeof AGREEMENT_STATUSES)[number];

/**
 * The statuses of an agreement in effect (REST's `IN_EFFECT_STATUSES`): it can expire, be breached
 * and renew. `partially_active` (CAG-2.5, #6985) is in effect with a shared class suspended by a
 * consent revocation.
 */
export const IN_EFFECT_STATUSES: readonly AgreementStatus[] = ['active', 'violated', 'partially_active'];

/**
 * Whether an agreement is in effect.
 *
 * @param status - Its lifecycle status.
 * @returns `true` for `active`, `violated` and `partially_active`.
 */
export function isInEffect(status: AgreementStatus | string): boolean {
  return (IN_EFFECT_STATUSES as readonly string[]).includes(status);
}

/** How each status reads on screen. */
export const STATUS_LABELS: Readonly<Record<AgreementStatus, string>> = {
  draft: 'Draft',
  in_review: 'In review',
  active: 'Active',
  expired: 'Expired',
  terminated: 'Terminated',
  violated: 'Violated',
  partially_active: 'Partially active',
};

/** The five kinds of clause. */
export const TERM_TYPE_IDS = [
  'uptime',
  'latency',
  'error_rate',
  'rate_limit',
  'data_retention',
] as const;

/** One kind of clause. */
export type TermType = (typeof TERM_TYPE_IDS)[number];

/** The periods a term is measured over. */
export const WINDOW_IDS = ['rolling_24h', 'monthly', 'quarterly', 'yearly'] as const;

/** One measurement window. */
export type TermWindow = (typeof WINDOW_IDS)[number];

/** How each window reads: `label` in a field, `phrase` inside a sentence ("measured …"). */
export const WINDOWS: Readonly<Record<TermWindow, { label: string; phrase: string }>> = {
  rolling_24h: { label: 'Rolling 24h', phrase: 'over a rolling 24 hours' },
  monthly: { label: 'Monthly', phrase: 'monthly' },
  quarterly: { label: 'Quarterly', phrase: 'quarterly' },
  yearly: { label: 'Yearly', phrase: 'yearly' },
};

/** What happens when a term is breached. */
export const BREACH_TYPE_IDS = ['notification', 'credit', 'termination'] as const;

/** One kind of breach consequence. */
export type BreachType = (typeof BREACH_TYPE_IDS)[number];

/** How each consequence is offered in the dialog. */
export const BREACH_TYPES: Readonly<Record<BreachType, { label: string; hint: string }>> = {
  notification: { label: 'Notification only', hint: 'The parties are told; nothing else happens.' },
  credit: { label: 'Service credit', hint: 'The consumer gets a share of the period’s fees back.' },
  termination: { label: 'Termination right', hint: 'The consumer may end the agreement.' },
};

/** A breach consequence as REST stores it. */
export type BreachConsequence =
  { type: 'notification' } | { type: 'credit'; credit_percent: number } | { type: 'termination' };

/** One SLA clause as REST stores it (`Term`). */
export interface AgreementTerm {
  type: TermType;
  metric: string;
  target: number;
  window: TermWindow;
  breach_consequence: BreachConsequence;
  id?: string;
  title?: string;
  description?: string;
  exclusions?: string;
  scope?: string;
  /** `data_retention` only. */
  delete_on_termination?: boolean;
}

/** One party of an agreement. */
export interface AgreementParty {
  name: string;
  role: 'provider' | 'consumer' | 'observer';
  organization?: string | null;
}

/** An agreement as REST answers it (`AgreementOut`). */
export interface Agreement {
  id: string;
  title: string;
  description?: string | null;
  status: AgreementStatus;
  parties: AgreementParty[];
  terms: AgreementTerm[];
  effective_start?: string | null;
  effective_end?: string | null;
  renewal_date?: string | null;
  /** The legal text in words, paragraphs separated by a blank line (CAG-1.3, #6977). */
  legal_text?: string | null;
  version: number;
  updated_at?: string;
  /** How many reported breaches of its clauses are open (CAG-1.6, #6980). */
  open_breaches?: number;
  /** The share of its clauses without an open breach, 0–100; `null` when it is not in effect or has no clause. */
  compliance_score?: number | null;
  /** For an agreement in effect: violated, ending within 90 days (`warning`) or compliant. */
  health?: 'compliant' | 'warning' | 'violated' | null;
}

/** One metric a term type takes. */
export interface MetricOption {
  id: string;
  label: string;
}

/** What a term type is and how its target is entered and read. */
export interface TermTypeSpec {
  /** The type's name in the type picker and as the default clause heading. */
  label: string;
  /** The metrics it takes; the first is the default. */
  metrics: readonly MetricOption[];
  /** The target field's label in the dialog. */
  targetLabel: string;
  /** The target's unit, shown beside the field. */
  unit: string;
  /** Whether the target is a whole number. */
  integer: boolean;
  /** The smallest target and whether it is allowed itself. */
  min: { value: number; inclusive: boolean };
  /** The largest target, if any, and whether it is allowed itself. */
  max?: { value: number; inclusive: boolean };
  /** A typical target, the dialog's starting value. */
  example: number;
}

/** The five term types (REST's discriminated union, same rules). */
export const TERM_TYPES: Readonly<Record<TermType, TermTypeSpec>> = {
  uptime: {
    label: 'Uptime',
    metrics: [{ id: 'uptime_percent', label: 'Uptime %' }],
    targetLabel: 'Target uptime',
    unit: '%',
    integer: false,
    min: { value: 0, inclusive: false },
    max: { value: 100, inclusive: true },
    example: 99.9,
  },
  latency: {
    label: 'Response latency',
    metrics: [
      { id: 'p50', label: 'p50 latency' },
      { id: 'p90', label: 'p90 latency' },
      { id: 'p95', label: 'p95 latency' },
      { id: 'p99', label: 'p99 latency' },
    ],
    targetLabel: 'Ceiling',
    unit: 'ms',
    integer: true,
    min: { value: 0, inclusive: false },
    example: 200,
  },
  error_rate: {
    label: 'Error rate',
    metrics: [
      { id: 'server_error_percent', label: 'Server errors (5xx) %' },
      { id: 'error_percent', label: 'All errors (4xx and 5xx) %' },
    ],
    targetLabel: 'Most requests that may fail',
    unit: '%',
    integer: false,
    min: { value: 0, inclusive: true },
    max: { value: 100, inclusive: false },
    example: 0.1,
  },
  rate_limit: {
    label: 'Rate limit',
    metrics: [
      { id: 'requests_per_second', label: 'Requests per second' },
      { id: 'requests_per_minute', label: 'Requests per minute' },
      { id: 'requests_per_hour', label: 'Requests per hour' },
      { id: 'requests_per_day', label: 'Requests per day' },
    ],
    targetLabel: 'Requests allowed',
    unit: 'requests',
    integer: true,
    min: { value: 0, inclusive: false },
    example: 1000,
  },
  data_retention: {
    label: 'Data retention',
    metrics: [{ id: 'retention_days', label: 'Retention (days)' }],
    targetLabel: 'Kept at most',
    unit: 'days',
    integer: true,
    min: { value: 0, inclusive: true },
    example: 30,
  },
};

/** The most terms one agreement holds (REST's `MAX_TERMS`). */
export const MAX_TERMS = 200;

/** The longest wording fields, as REST checks them. */
const MAX_TITLE = 200;
const MAX_TEXT = 1000;
const MAX_DESCRIPTION = 2000;

/**
 * Whether a value is one of a list.
 *
 * @param list - The allowed values.
 * @param value - The value.
 * @returns True when `value` is in `list`.
 */
function oneOf<T extends string>(list: readonly T[], value: unknown): value is T {
  return typeof value === 'string' && (list as readonly string[]).includes(value);
}

/**
 * Whether a string is an agreement id (a UUID), safe to put in a REST path.
 *
 * @param value - The id from the URL.
 * @returns True for a UUID.
 */
export function isAgreementId(value: string): boolean {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
}

/**
 * The address of an agreement's tab.
 *
 * @param id - The agreement's id.
 * @param tab - `terms`, `data-sharing` (CAG-2.1), `consent` (CAG-2.2), `preview`, `negotiate` (CAG-1.4),
 *   `sign` (CAG-1.5) or `renewal` (CAG-2.3).
 * @returns The app path.
 */
export function agreementTabHref(
  id: string,
  tab: 'terms' | 'data-sharing' | 'consent' | 'usage' | 'preview' | 'negotiate' | 'sign' | 'renewal',
): string {
  return `${AGREEMENTS_ROUTE}/${encodeURIComponent(id)}/${tab}`;
}

/**
 * A new clause of a type, with the type's first metric, its example target, a monthly window
 * and a notification on breach.
 *
 * @param type - The clause's type.
 * @returns The clause.
 */
export function newTerm(type: TermType): AgreementTerm {
  const spec = TERM_TYPES[type];
  return {
    type,
    metric: spec.metrics[0].id,
    target: spec.example,
    window: 'monthly',
    breach_consequence: { type: 'notification' },
    ...(type === 'data_retention' ? { delete_on_termination: true } : {}),
  };
}

/** The problems found in a clause, by field: `metric`, `target`, `window`, `breach`, `title`… */
export type TermProblems = Partial<
  Record<
    | 'type'
    | 'metric'
    | 'target'
    | 'window'
    | 'breach'
    | 'title'
    | 'description'
    | 'exclusions'
    | 'scope',
    string
  >
>;

/**
 * Check a clause for logical consistency — the rules REST's `app.agreement_model` applies.
 *
 * @param term - The clause (possibly half-filled from the dialog: `target` may be `NaN`).
 * @returns The problems by field; empty when the clause is valid.
 */
export function checkTerm(term: AgreementTerm): TermProblems {
  const problems: TermProblems = {};
  if (!oneOf(TERM_TYPE_IDS, term.type)) {
    problems.type = 'Choose what the clause measures.';
    return problems;
  }
  const spec = TERM_TYPES[term.type];
  if (!spec.metrics.some((metric) => metric.id === term.metric)) {
    problems.metric = `Choose one of: ${spec.metrics.map((metric) => metric.label).join(', ')}.`;
  }
  const target = term.target;
  if (typeof target !== 'number' || !Number.isFinite(target)) {
    problems.target = 'Enter a number.';
  } else if (spec.integer && !Number.isInteger(target)) {
    problems.target = `Enter a whole number of ${spec.unit}.`;
  } else if (target < spec.min.value || (!spec.min.inclusive && target === spec.min.value)) {
    problems.target = spec.min.inclusive
      ? `Enter ${spec.min.value} or more.`
      : `Enter a number above ${spec.min.value}.`;
  } else if (
    spec.max &&
    (target > spec.max.value || (!spec.max.inclusive && target === spec.max.value))
  ) {
    problems.target =
      spec.unit === '%'
        ? `A percentage ${spec.max.inclusive ? 'at most' : 'below'} ${spec.max.value}.`
        : `Enter ${spec.max.inclusive ? 'at most' : 'less than'} ${spec.max.value}.`;
  }
  if (!oneOf(WINDOW_IDS, term.window)) problems.window = 'Choose a measurement window.';
  const breach = term.breach_consequence;
  if (!breach || !oneOf(BREACH_TYPE_IDS, breach.type)) {
    problems.breach = 'Choose what happens on a breach.';
  } else if (breach.type === 'credit') {
    const credit = breach.credit_percent;
    if (typeof credit !== 'number' || !Number.isFinite(credit) || credit <= 0 || credit > 100) {
      problems.breach = 'A service credit is a percentage above 0 and at most 100.';
    }
  }
  if ((term.title ?? '').length > MAX_TITLE) problems.title = `At most ${MAX_TITLE} characters.`;
  if ((term.description ?? '').length > MAX_DESCRIPTION)
    problems.description = `At most ${MAX_DESCRIPTION} characters.`;
  if ((term.exclusions ?? '').length > MAX_TEXT)
    problems.exclusions = `At most ${MAX_TEXT} characters.`;
  if ((term.scope ?? '').length > MAX_TEXT) problems.scope = `At most ${MAX_TEXT} characters.`;
  return problems;
}

/**
 * A number as the summaries write it: no trailing zeros, thousands grouped (`99.95`, `1,000`).
 *
 * @param value - The number.
 * @returns The text.
 */
export function formatNumber(value: number): string {
  return new Intl.NumberFormat('en-US', { maximumFractionDigits: 4 }).format(value);
}

/**
 * The metric's label for a clause.
 *
 * @param term - The clause.
 * @returns The label (`p95 latency`), or the raw metric when it is not one the type takes.
 */
export function metricLabel(term: AgreementTerm): string {
  return (
    TERM_TYPES[term.type]?.metrics.find((metric) => metric.id === term.metric)?.label ?? term.metric
  );
}

/**
 * The target as the cards show it (`99.95%`, `< 200 ms`, `1,000 requests per minute`, `30 days`).
 *
 * @param term - The clause.
 * @returns The text.
 */
export function targetText(term: AgreementTerm): string {
  const value = formatNumber(term.target);
  switch (term.type) {
    case 'uptime':
      return `${value}%`;
    case 'latency':
      return `< ${value} ms`;
    case 'error_rate':
      return `≤ ${value}%`;
    case 'rate_limit':
      return `${value} ${term.metric.replace('requests_per_', 'requests per ')}`;
    case 'data_retention':
      return `${value} ${term.target === 1 ? 'day' : 'days'}`;
    default:
      return value;
  }
}

/**
 * What a breach triggers, as the cards show it (`15% service credit`, `Notification only`).
 *
 * @param breach - The consequence.
 * @returns The text.
 */
export function breachText(breach: BreachConsequence): string {
  if (breach.type === 'credit') return `${formatNumber(breach.credit_percent)}% service credit`;
  if (breach.type === 'termination') return 'Termination right';
  return 'Notification only';
}

/**
 * The clause's heading: its own title, or its type's name.
 *
 * @param term - The clause.
 * @returns The heading.
 */
export function termHeading(term: AgreementTerm): string {
  return term.title?.trim() || TERM_TYPES[term.type]?.label || term.type;
}

/**
 * The human-readable one-line summary of a clause, built from its structured data.
 *
 * Examples: "99.9% uptime measured monthly; breach triggers 10% service credit", "p95 latency
 * under 200 ms measured over a rolling 24 hours; breach triggers a notification".
 *
 * @param term - The clause.
 * @returns The sentence, without a final full stop.
 */
export function summarizeTerm(term: AgreementTerm): string {
  const value = formatNumber(term.target);
  const window = WINDOWS[term.window]?.phrase ?? term.window;
  let what: string;
  let after = '';
  switch (term.type) {
    case 'uptime':
      what = `${value}% uptime`;
      break;
    case 'latency':
      what = `${term.metric} latency under ${value} ms`;
      break;
    case 'error_rate':
      what = `${term.metric === 'error_percent' ? 'error rate (4xx and 5xx)' : 'server error rate (5xx)'} at most ${value}%`;
      break;
    case 'rate_limit':
      what = `up to ${value} ${term.metric.replace('requests_per_', 'requests per ')}`;
      break;
    case 'data_retention':
      what =
        term.target === 0
          ? 'data not stored'
          : `data kept at most ${value} ${term.target === 1 ? 'day' : 'days'}`;
      if (term.target > 0 && term.delete_on_termination !== false)
        after = ', deleted when the agreement ends';
      break;
    default:
      what = `${term.metric} ${value}`;
  }
  const breach = term.breach_consequence;
  const consequence =
    breach?.type === 'credit'
      ? `${formatNumber(breach.credit_percent)}% service credit`
      : breach?.type === 'termination'
        ? 'a right to terminate'
        : 'a notification';
  return `${what} measured ${window}${after}; breach triggers ${consequence}`;
}

/** One labelled fact of a clause card or the preview. */
export interface TermFact {
  label: string;
  value: string;
}

/**
 * The facts a clause card shows: metric, target, window, breach, then exclusions and scope when set.
 *
 * @param term - The clause.
 * @returns The facts in order.
 */
export function termFacts(term: AgreementTerm): TermFact[] {
  const facts: TermFact[] = [
    { label: 'Metric', value: metricLabel(term) },
    { label: 'Target', value: targetText(term) },
    { label: 'Window', value: WINDOWS[term.window]?.label ?? term.window },
    { label: 'Breach', value: breachText(term.breach_consequence) },
  ];
  if (term.type === 'data_retention') {
    facts.push({
      label: 'On termination',
      value: term.delete_on_termination === false ? 'Data kept' : 'Data deleted',
    });
  }
  if (term.exclusions?.trim()) facts.push({ label: 'Exclusions', value: term.exclusions.trim() });
  if (term.scope?.trim()) facts.push({ label: 'Measurement', value: term.scope.trim() });
  return facts;
}

/**
 * Move one clause to another place, the others keeping their order.
 *
 * @param terms - The clauses.
 * @param from - The index of the clause to move.
 * @param to - The index it ends at.
 * @returns A new list; the same list when either index is out of range or they are equal.
 */
export function moveTerm<T>(terms: readonly T[], from: number, to: number): T[] {
  if (from === to || from < 0 || to < 0 || from >= terms.length || to >= terms.length)
    return [...terms];
  const next = [...terms];
  const [moved] = next.splice(from, 1);
  next.splice(to, 0, moved);
  return next;
}

/**
 * A clause as it is sent: optional wording trimmed, and left out when empty.
 *
 * @param term - The clause from the dialog.
 * @returns The clause REST is sent.
 */
export function cleanTerm(term: AgreementTerm): AgreementTerm {
  const clean: AgreementTerm = {
    type: term.type,
    metric: term.metric,
    target: term.target,
    window: term.window,
    breach_consequence:
      term.breach_consequence.type === 'credit'
        ? { type: 'credit', credit_percent: term.breach_consequence.credit_percent }
        : { type: term.breach_consequence.type },
  };
  if (term.id) clean.id = term.id;
  for (const key of ['title', 'description', 'exclusions', 'scope'] as const) {
    const text = term[key]?.trim();
    if (text) clean[key] = text;
  }
  if (term.type === 'data_retention')
    clean.delete_on_termination = term.delete_on_termination !== false;
  return clean;
}

/**
 * Read the body of a terms save (`PATCH /api/agreements/{id}`): the whole list and the version it
 * was read at. Only the shape is checked here; REST checks every clause.
 *
 * @param body - The parsed request body.
 * @returns The terms and the version for `If-Match`, or why the body is refused.
 */
export function pickTermsPatch(
  body: unknown,
):
  | { ok: true; terms: Record<string, unknown>[]; version: number | null }
  | { ok: false; error: string } {
  if (!body || typeof body !== 'object' || Array.isArray(body))
    return { ok: false, error: 'Send a JSON object.' };
  const doc = body as Record<string, unknown>;
  const extra = Object.keys(doc).find((key) => key !== 'terms' && key !== 'version');
  if (extra) return { ok: false, error: `${extra} is not a field of a terms save.` };
  if (!Array.isArray(doc.terms)) return { ok: false, error: 'terms must be a list.' };
  if (doc.terms.length > MAX_TERMS)
    return { ok: false, error: `An agreement holds at most ${MAX_TERMS} terms.` };
  if (!doc.terms.every((term) => term && typeof term === 'object' && !Array.isArray(term))) {
    return { ok: false, error: 'Each term must be an object.' };
  }
  let version: number | null = null;
  if (doc.version !== undefined && doc.version !== null) {
    if (typeof doc.version !== 'number' || !Number.isInteger(doc.version) || doc.version < 1) {
      return { ok: false, error: 'version must be a positive whole number.' };
    }
    version = doc.version;
  }
  return { ok: true, terms: doc.terms as Record<string, unknown>[], version };
}

/**
 * The parties line of an agreement's header: providers ↔ consumers (`Acme ↔ Globex`).
 *
 * @param parties - The parties.
 * @returns The line; observers are left out.
 */
export function partiesLine(parties: readonly AgreementParty[]): string {
  const names = (role: AgreementParty['role']) =>
    parties
      .filter((party) => party.role === role)
      .map((party) => party.name)
      .join(', ');
  return `${names('provider')} ↔ ${names('consumer')}`;
}
