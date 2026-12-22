/**
 * Fixed-locale, UTC formatting for every date and number Browse prints (RCB-14, #7593).
 *
 * Client components render twice: once on the server (Node's locale and timezone) and once in the
 * visitor's browser while hydrating (the visitor's locale and timezone). `toLocaleString()` with no
 * locale gives `1,234` on one and `1.234` on the other, and a date near midnight UTC falls on two
 * different days. React then throws the server HTML away and re-renders the page. These helpers pin
 * the locale to `en-US` and the timezone to UTC, so both renders print the same text.
 *
 * Use them for anything rendered on the server; never call `toLocaleString()` /
 * `toLocaleDateString()` directly in `src/` (a test enforces it).
 */

/** The one locale Browse formats in, on the server and in the browser alike. */
export const DISPLAY_LOCALE = 'en-US';

const DATE_FORMAT = new Intl.DateTimeFormat(DISPLAY_LOCALE, {
  year: 'numeric',
  month: 'short',
  day: 'numeric',
  timeZone: 'UTC',
});

const COUNT_FORMAT = new Intl.NumberFormat(DISPLAY_LOCALE);

/**
 * Turn a date-like value into a valid `Date`.
 *
 * @param value - An ISO string, a `Date`, epoch milliseconds, or nothing.
 * @returns The date, or `undefined` when the value is missing or not a valid date.
 */
function toDate(value: string | number | Date | null | undefined): Date | undefined {
  if (value === null || value === undefined || value === '') return undefined;
  const date = value instanceof Date ? value : new Date(value);
  return Number.isNaN(date.getTime()) ? undefined : date;
}

/**
 * Format a calendar date, the same on the server and in every browser: `Dec 5, 2026`.
 *
 * The day is the UTC day, so a timestamp near midnight reads the same in every timezone.
 *
 * @param value - An ISO string, a `Date`, epoch milliseconds, or nothing.
 * @returns The date text, or `undefined` when the value is missing or not a valid date.
 */
export function formatDate(value: string | number | Date | null | undefined): string | undefined {
  const date = toDate(value);
  return date ? DATE_FORMAT.format(date) : undefined;
}

/**
 * Format a count with `en-US` grouping, the same on the server and in every browser: `1,234`.
 *
 * @param value - The number to format.
 * @returns The grouped number text.
 */
export function formatCount(value: number): string {
  return COUNT_FORMAT.format(value);
}
