/**
 * Data usage monitoring of an agreement — CAG-2.4 (#6984): the shapes REST answers, the words the
 * **Usage** tab shows, the chart's geometry and the BFF's query and body pickers.
 *
 * A gateway or the provider's service reports each access to the agreement's shared data (a
 * **read**, a **write** or an **export** of a shared class, by an accessing party). Per class,
 * access type and UTC day the use is **green** below 80 % of the class's daily limit, **yellow** from
 * 80 % and **red** from 100 %; an access type the class does not permit has a limit of 0, so any use
 * of it is red. Pure functions only — no React, no fetch.
 */

/** The kinds of access the log counts. */
export type AccessType = 'read' | 'write' | 'export';

/** The access types in the order the tab shows them. */
export const ACCESS_TYPE_IDS: readonly AccessType[] = ['read', 'write', 'export'];

/** How each access type reads: the noun for a chart and the label of a filter. */
export const ACCESS_TYPES: Record<AccessType, { label: string; plural: string }> = {
  read: { label: 'Read', plural: 'Reads' },
  write: { label: 'Write', plural: 'Writes' },
  export: { label: 'Export', plural: 'Exports' },
};

/** A compliance level. */
export type UsageLevel = 'green' | 'yellow' | 'red';

/** How each level reads, and the badge variant that carries its colour. */
export const USAGE_LEVELS: Record<
  UsageLevel,
  { label: string; hint: string; badge: 'ok' | 'warn' | 'danger' }
> = {
  green: {
    label: 'Within limits',
    hint: 'Every day stayed below 80% of its limits.',
    badge: 'ok',
  },
  yellow: {
    label: 'Approaching limits',
    hint: 'A day reached 80% of a limit.',
    badge: 'warn',
  },
  red: {
    label: 'Limit exceeded',
    hint: 'A day reached a limit, or used an access the data sharing does not permit.',
    badge: 'danger',
  },
};

/** A number per access type. */
export type PerType<T> = Record<AccessType, T>;

/** One day's use of a class. */
export interface UsageDay {
  day: string;
  read: number;
  write: number;
  export: number;
}

/** One shared class's use against its limits. */
export interface UsageClass {
  class_schema_id: string;
  project_slug: string;
  version_label: string;
  class_name: string;
  access_level: 'read' | 'write' | 'aggregate_only';
  permitted_types: AccessType[];
  usage_limits: {
    reads_per_day: number | null;
    writes_per_day: number | null;
    exports_per_day: number | null;
  };
  /** The effective daily limit per type: `0` = not permitted, `null` = no limit. */
  limits: PerType<number | null>;
  series: UsageDay[];
  totals: PerType<number>;
  peaks: PerType<number>;
  levels: PerType<UsageLevel>;
  status: UsageLevel;
}

/** `GET …/usage`. */
export interface UsageSummary {
  agreement_id: string;
  agreement_status: string;
  accepts_usage: boolean;
  from: string;
  to: string;
  as_of: string;
  status: UsageLevel;
  thresholds: { warning_percent: number; exceeded_percent: number };
  totals: PerType<number>;
  classes: UsageClass[];
  parties: string[];
}

/** One day, class and access type at yellow or red. */
export interface UsageDeviation {
  day: string;
  class_schema_id: string;
  class_name: string;
  access_type: AccessType;
  used: number;
  limit: number | null;
  percent: number | null;
  permitted: boolean;
  level: UsageLevel;
}

/** `GET …/usage/compliance`. */
export interface UsageCompliance {
  agreement_id: string;
  agreement_status: string;
  from: string;
  to: string;
  as_of: string;
  status: UsageLevel;
  today_status: UsageLevel;
  thresholds: { warning_percent: number; exceeded_percent: number };
  counts: { yellow: number; red: number };
  open_usage_breaches: number;
  deviations: UsageDeviation[];
  truncated: boolean;
}

/** One entry of the access log. */
export interface UsageEvent {
  id: string;
  class_schema_id: string;
  class_name: string;
  access_type: AccessType;
  party: string;
  quantity: number;
  detail?: string | null;
  external_id?: string | null;
  occurred_at: string;
  reported_by?: string | null;
  reported_at: string;
}

/** `GET …/usage/settings`. */
export interface UsageSettings {
  agreement_id: string;
  archive_days: number;
  is_default: boolean;
  ended_on?: string | null;
  retained_until?: string | null;
  updated_by?: string | null;
  updated_at?: string | null;
}

/** The ranges the tab offers, in days. */
export const RANGE_DAYS = [7, 30, 90] as const;
export type RangeDays = (typeof RANGE_DAYS)[number];

/** The longest archive period, in days (REST's `MAX_ARCHIVE_DAYS`). */
export const MAX_ARCHIVE_DAYS = 3650;
/** The archive period when none is set. */
export const DEFAULT_ARCHIVE_DAYS = 365;

const DAY = /^\d{4}-\d{2}-\d{2}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

// ----------------------------------------------------------------------------------- words

/**
 * A count with thousands separators (`4,120`).
 *
 * @param value - The count.
 * @returns The text.
 */
export function formatCount(value: number): string {
  return value.toLocaleString('en-US');
}

/**
 * A limit in words: `4,000 a day`, `Not permitted` (0) or `No limit` (null).
 *
 * @param limit - The effective limit.
 * @returns The text.
 */
export function limitText(limit: number | null): string {
  if (limit === null) return 'No limit';
  if (limit === 0) return 'Not permitted';
  return `${formatCount(limit)} a day`;
}

/**
 * A day (`2026-12-04`) as the tab shows it (`Dec 4`), in UTC.
 *
 * @param day - The ISO day.
 * @returns The short day, or the text as given when it is not a day.
 */
export function shortDay(day: string): string {
  if (!DAY.test(day)) return day;
  const date = new Date(`${day}T00:00:00Z`);
  return date.toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' });
}

/**
 * A time as its UTC day and minute (`2026-12-04 14:05 UTC`), stable in any time zone.
 *
 * @param iso - The ISO time.
 * @returns The text.
 */
export function formatUsageTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return `${date.toISOString().slice(0, 16).replace('T', ' ')} UTC`;
}

/**
 * One deviation in words (`Reads of Customer: 4,120 of 4,000 (103%)`).
 *
 * @param deviation - The deviation.
 * @returns The sentence.
 */
export function deviationText(deviation: UsageDeviation): string {
  const kind = ACCESS_TYPES[deviation.access_type].plural;
  if (!deviation.permitted || deviation.limit === 0) {
    return `${kind} of ${deviation.class_name}: ${formatCount(deviation.used)}, not permitted`;
  }
  return `${kind} of ${deviation.class_name}: ${formatCount(deviation.used)} of ${formatCount(
    deviation.limit ?? 0,
  )} (${deviation.percent ?? 0}%)`;
}

/**
 * The access types worth a chart for one class: those it permits, and any it does not but was used.
 *
 * @param cls - The class.
 * @returns The types, in {@link ACCESS_TYPE_IDS} order.
 */
export function chartTypes(cls: UsageClass): AccessType[] {
  return ACCESS_TYPE_IDS.filter(
    (kind) => cls.permitted_types.includes(kind) || cls.totals[kind] > 0,
  );
}

/**
 * The first day of a range ending `to`, `days` long.
 *
 * @param to - The last day (ISO).
 * @param days - The range's length.
 * @returns The first day (ISO).
 */
export function rangeStart(to: string, days: number): string {
  const end = new Date(`${to}T00:00:00Z`);
  end.setUTCDate(end.getUTCDate() - (days - 1));
  return end.toISOString().slice(0, 10);
}

// ----------------------------------------------------------------------------------- chart

/** One bar of a usage chart. */
export interface UsageBar {
  day: string;
  value: number;
  level: UsageLevel;
  x: number;
  y: number;
  width: number;
  height: number;
}

/** A usage chart's geometry, in viewBox units. */
export interface UsageChart {
  width: number;
  height: number;
  /** The plot's top (the scale's maximum) and bottom (zero), in viewBox units. */
  top: number;
  bottom: number;
  /** The scale's maximum value. */
  max: number;
  bars: UsageBar[];
  /** Where the daily limit line runs; `null` without a positive limit. */
  limitY: number | null;
  /** Where the 80 % warning line runs; `null` without a positive limit. */
  warningY: number | null;
  /** The labels of the y axis: the scale's maximum, half of it and zero. */
  ticks: Array<{ value: number; y: number }>;
}

/**
 * The level one day's use reaches (REST's `usage_level`).
 *
 * @param used - The day's use.
 * @param limit - The effective limit: `null` none, `0` not permitted.
 * @param warningPercent - Yellow from this share of the limit (80).
 * @returns `green`, `yellow` or `red`.
 */
export function dayLevel(used: number, limit: number | null, warningPercent = 80): UsageLevel {
  if (limit === null || used <= 0) return 'green';
  if (limit <= 0 || used >= limit) return 'red';
  if (used * 100 >= warningPercent * limit) return 'yellow';
  return 'green';
}

/**
 * A round scale maximum at or above a value (1, 2, 2.5, 5 × a power of ten).
 *
 * @param value - The largest value to show.
 * @returns The scale's maximum (at least 1).
 */
export function niceMax(value: number): number {
  if (!(value > 0)) return 1;
  const power = 10 ** Math.floor(Math.log10(value));
  for (const step of [1, 2, 2.5, 5, 10]) {
    if (step * power >= value) return step * power;
  }
  return 10 * power;
}

/**
 * The geometry of one access type's daily bars against its limit. The plot fills the viewBox; the
 * axis labels are drawn outside the SVG (at the top, middle and bottom of the plot), so a chart
 * stretched to its container keeps its text undistorted.
 *
 * @param series - Every day of the range.
 * @param kind - The access type charted.
 * @param limit - Its effective limit.
 * @param size - The viewBox (default 600 × 160).
 * @returns The bars, the limit and warning lines, and the ticks (the scale's maximum, half and zero).
 */
export function usageChart(
  series: readonly UsageDay[],
  kind: AccessType,
  limit: number | null,
  size: { width: number; height: number } = { width: 600, height: 160 },
): UsageChart {
  const top = 0;
  const bottom = size.height;
  const plot = bottom - top;
  const peak = Math.max(0, ...series.map((day) => day[kind]));
  const max = niceMax(Math.max(peak, limit && limit > 0 ? limit : 0));
  const y = (value: number) => bottom - (plot * value) / max;
  const slot = series.length ? size.width / series.length : 0;
  const width = Math.max(1, slot * 0.7);
  const bars = series.map((day, index) => {
    const value = day[kind];
    const barTop = y(value);
    return {
      day: day.day,
      value,
      level: dayLevel(value, limit),
      x: index * slot + (slot - width) / 2,
      y: barTop,
      width,
      height: bottom - barTop,
    };
  });
  const positive = limit !== null && limit > 0;
  return {
    width: size.width,
    height: size.height,
    top,
    bottom,
    max,
    bars,
    limitY: positive ? y(limit) : null,
    warningY: positive ? y((limit * 80) / 100) : null,
    ticks: [max, max / 2, 0].map((value) => ({ value, y: y(value) })),
  };
}

// ----------------------------------------------------------------------------- BFF pickers

/**
 * Read the day range the browser sent for `…/usage` and `…/usage/compliance` (`from`, `to`).
 *
 * @param params - The browser's query.
 * @returns The query for REST, or why it is refused.
 */
export function pickUsageRangeQuery(
  params: URLSearchParams,
): { ok: true; query: string } | { ok: false; error: string } {
  const out = new URLSearchParams();
  const extra = [...params.keys()].find((key) => !['from', 'to', 'class_schema_id'].includes(key));
  if (extra) return { ok: false, error: `${extra} is not a parameter of the usage.` };
  for (const key of ['from', 'to'] as const) {
    const value = params.get(key);
    if (value === null) continue;
    if (!DAY.test(value)) return { ok: false, error: `${key} is a day (YYYY-MM-DD).` };
    out.set(key, value);
  }
  const cls = params.get('class_schema_id');
  if (cls !== null) {
    if (!UUID.test(cls)) return { ok: false, error: 'class_schema_id must be a class schema id.' };
    out.set('class_schema_id', cls);
  }
  return { ok: true, query: out.toString() };
}

/**
 * Read the access log's filters (`from`, `to`, `access_type`, `party`, `class_schema_id`, `limit`,
 * `cursor`).
 *
 * @param params - The browser's query.
 * @returns The query for REST, or why it is refused.
 */
export function pickUsageLogQuery(
  params: URLSearchParams,
): { ok: true; query: string } | { ok: false; error: string } {
  const allowed = ['from', 'to', 'access_type', 'party', 'class_schema_id', 'limit', 'cursor'];
  const extra = [...params.keys()].find((key) => !allowed.includes(key));
  if (extra) return { ok: false, error: `${extra} is not a filter of the access log.` };
  const out = new URLSearchParams();
  for (const key of ['from', 'to'] as const) {
    const value = params.get(key);
    if (value === null || value === '') continue;
    if (!DAY.test(value)) return { ok: false, error: `${key} is a day (YYYY-MM-DD).` };
    out.set(key, value);
  }
  const type = params.get('access_type');
  if (type) {
    if (!(ACCESS_TYPE_IDS as readonly string[]).includes(type))
      return { ok: false, error: 'access_type is read, write or export.' };
    out.set('access_type', type);
  }
  const party = params.get('party');
  if (party) {
    if (party.length > 200) return { ok: false, error: 'party is at most 200 characters.' };
    out.set('party', party);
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
  if (cursor) {
    if (cursor.length > 500) return { ok: false, error: 'cursor is too long.' };
    out.set('cursor', cursor);
  }
  return { ok: true, query: out.toString() };
}

/**
 * Check the archive period the **Retention** form holds.
 *
 * @param value - The days, as typed.
 * @returns The problem, or `null` when it can be saved.
 */
export function archiveDaysProblem(value: number): string | null {
  if (!Number.isInteger(value) || value < 0 || value > MAX_ARCHIVE_DAYS)
    return `Keep the log 0 to ${formatCount(MAX_ARCHIVE_DAYS)} days after the agreement ends.`;
  return null;
}

/**
 * Read a save of the retention settings: `{ archive_days }`.
 *
 * @param body - The parsed request body.
 * @returns The body for REST, or why it is refused.
 */
export function pickUsageSettings(
  body: unknown,
): { ok: true; body: { archive_days: number } } | { ok: false; error: string } {
  if (!body || typeof body !== 'object' || Array.isArray(body))
    return { ok: false, error: 'Send a JSON object.' };
  const doc = body as Record<string, unknown>;
  const extra = Object.keys(doc).find((key) => key !== 'archive_days');
  if (extra) return { ok: false, error: `${extra} is not a usage setting.` };
  const days = doc.archive_days;
  if (typeof days !== 'number' || archiveDaysProblem(days) !== null)
    return { ok: false, error: `archive_days is a whole number from 0 to ${MAX_ARCHIVE_DAYS}.` };
  return { ok: true, body: { archive_days: days } };
}
