/**
 * The operations chart kit's arithmetic (OPS-1.7, #8178) — React-free and DOM-free.
 *
 * Every chart in `ui/opsCharts` draws from these helpers, so the parts that can be wrong in a
 * way a reader cannot see — where a gap starts, which reading the cursor lands on, how a stack
 * adds up, when a forecast crosses its line — are unit-tested directly
 * (`tests/ops-chart-model.test.ts`) instead of through rendered SVG.
 *
 * Conventions:
 *
 * - **Time** is milliseconds since the epoch. A chart's readings share one ascending `times`
 *   array; each series is an array of values of the same length.
 * - **A gap is `null`** (and so is any non-finite number). A gap is drawn as a gap — the line
 *   breaks, the stack breaks — never as zero. "Nothing was read" and "zero was read" are
 *   different facts.
 * - **Ranges are inclusive index pairs** `[lo, hi]` into `times`; an empty range is `hi < lo`.
 */

/** A value that may be missing: `null` is a gap. */
export type Reading = number | null;

/** A time span, `[start, end]`, in epoch milliseconds. */
export type TimeSpan = readonly [number, number];

/** The units a chart's values can be in; each has a formatter in {@link OPS_FORMAT}. */
export type OpsUnit = 'n' | 'ms' | 's' | 'pct' | 'mbs' | 'gb' | 'mb' | 'x' | 'perSec' | 'usd';

/** Is this reading a real number (not a gap)? */
export function isReading(value: Reading | undefined): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

/**
 * The first index whose time is at or after `t` (classic lower bound).
 *
 * @param times Ascending times.
 * @param t The time to look for.
 * @returns An index in `[0, times.length]`.
 */
export function lowerBound(times: readonly number[], t: number): number {
  let lo = 0;
  let hi = times.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (times[mid] < t) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

/**
 * The indices of the readings inside a span, plus one reading either side when there is one,
 * so a line runs to the edge of the plot rather than stopping short of it.
 *
 * @param times Ascending times.
 * @param span The visible span.
 * @returns `[lo, hi]`, inclusive. `hi < lo` when nothing falls inside.
 */
export function visibleRange(times: readonly number[], span: TimeSpan): [number, number] {
  if (times.length === 0) return [0, -1];
  const first = lowerBound(times, span[0]);
  const last = lowerBound(times, span[1] + 1e-9) - 1;
  if (last < first) {
    // Nothing strictly inside: keep the two readings that bracket the span, if any.
    const lo = Math.max(0, first - 1);
    const hi = Math.min(times.length - 1, first);
    return times[lo] <= span[1] && times[hi] >= span[0] ? [lo, hi] : [0, -1];
  }
  return [Math.max(0, first - 1), Math.min(times.length - 1, last + 1)];
}

/**
 * The reading closest in time to `t`, limited to `[lo, hi]`.
 *
 * Binary search, so moving the cursor costs `O(log n)` per chart, which is what keeps 30 panels
 * of 300 points inside one frame.
 *
 * @param times Ascending times.
 * @param t The cursor's time.
 * @param lo First index allowed (default 0).
 * @param hi Last index allowed (default the last).
 * @returns The index, or `-1` when the range is empty.
 */
export function nearestIndex(
  times: readonly number[],
  t: number,
  lo = 0,
  hi = times.length - 1,
): number {
  if (hi < lo || times.length === 0) return -1;
  const i = Math.min(hi, Math.max(lo, lowerBound(times, t)));
  if (i > lo && Math.abs(times[i - 1] - t) <= Math.abs(times[i] - t)) return i - 1;
  return i;
}

/**
 * The next "nice" number at or above `m`: 1, 2, 2.5, 3, 4, 5 or 10 times a power of ten.
 *
 * @param m A positive number (zero or less gives 1).
 * @returns The nice ceiling.
 */
export function niceCeil(m: number): number {
  if (!(m > 0) || !Number.isFinite(m)) return 1;
  const e = 10 ** Math.floor(Math.log10(m));
  const f = m / e;
  const step = f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 3 ? 3 : f <= 4 ? 4 : f <= 5 ? 5 : 10;
  return step * e;
}

/** What {@link valueDomain} needs to know about a chart. */
export interface DomainInput {
  /** Each visible series' values. */
  series: readonly (readonly Reading[])[];
  /** Range of indices to consider. */
  range: readonly [number, number];
  /** Add the series up (a stack) rather than take the largest. */
  stacked?: boolean;
  /** A limit line the top should make room for when the data comes near it. */
  limit?: number;
  /** Pin the bottom (default 0). */
  min?: number;
  /** Pin the top. */
  max?: number;
  /** How many gridlines the top is divided into (default 4). */
  ticks?: number;
}

/**
 * The y-axis of a chart: `[bottom, top]`, with the top rounded so each of its `ticks` steps is
 * a nice number.
 *
 * A limit line within reach of the data (the data reaches 35 % of it) raises the top to show
 * the line; a limit far above the data is left off rather than flattening every series.
 *
 * @param input See {@link DomainInput}.
 * @returns `[y0, y1]` with `y1 > y0`.
 */
export function valueDomain(input: DomainInput): [number, number] {
  const { series, range, stacked = false, limit, min = 0, max, ticks = 4 } = input;
  let top = 0;
  for (let i = range[0]; i <= range[1]; i++) {
    let sum = 0;
    for (const values of series) {
      const v = values[i];
      if (!isReading(v)) continue;
      if (stacked) sum += v;
      else top = Math.max(top, v);
    }
    if (stacked) top = Math.max(top, sum);
  }
  if (limit !== undefined && top > limit * 0.35) top = Math.max(top, limit * 1.08);
  if (max !== undefined) return [min, max > min ? max : min + 1];
  const step = niceCeil(((top - min) / ticks) * 1.02);
  return [min, min + step * ticks];
}

/**
 * Stack series on top of each other.
 *
 * At an index where **any** series is a gap, the whole stack is a gap there: a missing band
 * would otherwise drop every band above it, and the drop would read as a fall in traffic.
 *
 * @param series Each series' values, bottom band first.
 * @param length How many readings there are.
 * @returns One `{ low, high }` pair of arrays per series; `null` marks a gap.
 */
export function stackSeries(
  series: readonly (readonly Reading[])[],
  length: number,
): { low: Reading[]; high: Reading[] }[] {
  const layers = series.map(() => ({ low: new Array<Reading>(length), high: new Array<Reading>(length) }));
  for (let i = 0; i < length; i++) {
    const gap = series.some((values) => !isReading(values[i]));
    let base = 0;
    series.forEach((values, s) => {
      if (gap) {
        layers[s].low[i] = null;
        layers[s].high[i] = null;
        return;
      }
      const v = values[i] as number;
      layers[s].low[i] = base;
      base += v;
      layers[s].high[i] = base;
    });
  }
  return layers;
}

/**
 * The totals of a stack at each index — `null` where the stack has a gap.
 *
 * @param series Each series' values.
 * @param length How many readings there are.
 * @returns The sums.
 */
export function stackTotals(series: readonly (readonly Reading[])[], length: number): Reading[] {
  const totals: Reading[] = new Array(length);
  for (let i = 0; i < length; i++) {
    let sum = 0;
    let gap = series.length === 0;
    for (const values of series) {
      const v = values[i];
      if (!isReading(v)) {
        gap = true;
        break;
      }
      sum += v;
    }
    totals[i] = gap ? null : sum;
  }
  return totals;
}

/** Maps a number from one interval onto another. */
export type Scale = (value: number) => number;

/**
 * A linear scale from `[d0, d1]` onto `[r0, r1]`.
 *
 * @returns The scale; a zero-width domain maps everything to `r0`.
 */
export function linearScale(d0: number, d1: number, r0: number, r1: number): Scale {
  const k = d1 === d0 ? 0 : (r1 - r0) / (d1 - d0);
  return (value) => r0 + (value - d0) * k;
}

/** Two decimals, which is finer than a pixel and keeps the path short. */
function fixed(n: number): string {
  return n.toFixed(1);
}

/**
 * An SVG path through the readings, broken at every gap.
 *
 * One `<path>` with a `M` per run, rather than one element per run, so a gappy series costs the
 * browser one element. A lone reading between two gaps is drawn as a zero-length stroke, which a
 * round line cap turns into a dot: one measurement is still visible.
 *
 * @param times Ascending times.
 * @param values Values (gaps are `null`).
 * @param range Inclusive index range to draw.
 * @param x Time → x.
 * @param y Value → y.
 * @returns The `d` attribute, or `''` when there is nothing to draw.
 */
export function linePath(
  times: readonly number[],
  values: readonly Reading[],
  range: readonly [number, number],
  x: Scale,
  y: Scale,
): string {
  let d = '';
  let open = false;
  for (let i = range[0]; i <= range[1]; i++) {
    const v = values[i];
    if (!isReading(v)) {
      open = false;
      continue;
    }
    const px = fixed(x(times[i]));
    const py = fixed(y(v));
    const nextIsGap = i === range[1] || !isReading(values[i + 1]);
    if (!open) {
      d += `M${px} ${py}`;
      if (nextIsGap) d += 'h0';
      open = true;
    } else {
      d += `L${px} ${py}`;
    }
  }
  return d;
}

/**
 * The runs of consecutive readings in a range — what an area is filled over.
 *
 * @param values Values (gaps are `null`), or several, which must all be readings.
 * @param range Inclusive index range.
 * @returns Inclusive `[start, end]` index pairs.
 */
export function runs(
  values: readonly (readonly Reading[])[],
  range: readonly [number, number],
): [number, number][] {
  const out: [number, number][] = [];
  let start = -1;
  for (let i = range[0]; i <= range[1]; i++) {
    const ok = values.every((v) => isReading(v[i]));
    if (ok && start < 0) start = i;
    if (!ok && start >= 0) {
      out.push([start, i - 1]);
      start = -1;
    }
  }
  if (start >= 0) out.push([start, range[1]]);
  return out;
}

/**
 * A filled band between a high edge and a low edge, broken at every gap.
 *
 * @param times Ascending times.
 * @param high Top edge.
 * @param low Bottom edge.
 * @param range Inclusive index range.
 * @param x Time → x.
 * @param y Value → y.
 * @returns The `d` attribute (closed subpaths), or `''`.
 */
export function bandPath(
  times: readonly number[],
  high: readonly Reading[],
  low: readonly Reading[],
  range: readonly [number, number],
  x: Scale,
  y: Scale,
): string {
  let d = '';
  for (const [a, b] of runs([high, low], range)) {
    if (b === a) continue; // a single reading has no width to fill
    let top = '';
    let bottom = '';
    for (let i = a; i <= b; i++) top += `${i === a ? 'M' : 'L'}${fixed(x(times[i]))} ${fixed(y(high[i] as number))}`;
    for (let i = b; i >= a; i--) bottom += `L${fixed(x(times[i]))} ${fixed(y(low[i] as number))}`;
    d += `${top}${bottom}Z`;
  }
  return d;
}

/**
 * The span a drag selected, or `null` when the drag was too short to mean "zoom".
 *
 * A drag shorter than 3 % of the visible span is a click that wobbled, not a selection.
 *
 * @param from Time where the drag started.
 * @param to Time where it ended.
 * @param visible The span on screen.
 * @param minFraction Smallest drag that counts, as a share of the visible span.
 * @returns The new span, earliest first.
 */
export function zoomFromDrag(
  from: number,
  to: number,
  visible: TimeSpan,
  minFraction = 0.03,
): [number, number] | null {
  const width = visible[1] - visible[0];
  const a = Math.max(visible[0], Math.min(from, to));
  const b = Math.min(visible[1], Math.max(from, to));
  if (!(width > 0) || b - a < width * minFraction) return null;
  return [a, b];
}

/**
 * Zoom by a factor about a centre, kept inside the full range.
 *
 * @param visible The span on screen.
 * @param full The whole range there is data for.
 * @param factor Below 1 zooms in, above 1 zooms out.
 * @param centre The time to keep still (default the middle of `visible`).
 * @returns The new span, or `null` when it would cover the whole range (no zoom).
 */
export function zoomBy(
  visible: TimeSpan,
  full: TimeSpan,
  factor: number,
  centre = (visible[0] + visible[1]) / 2,
): [number, number] | null {
  const fullWidth = full[1] - full[0];
  const width = Math.min(fullWidth, (visible[1] - visible[0]) * factor);
  if (width >= fullWidth) return null;
  const share = (centre - visible[0]) / (visible[1] - visible[0] || 1);
  let a = centre - width * share;
  a = Math.max(full[0], Math.min(full[1] - width, a));
  return [a, a + width];
}

/** Keys that move the cursor, and how far. */
export type CursorKey = 'ArrowLeft' | 'ArrowRight' | 'Home' | 'End' | 'PageUp' | 'PageDown';

/**
 * Where the cursor goes on a key press: one reading (ten with Shift or Page keys), or to an end.
 *
 * @param times Ascending times.
 * @param range The visible index range.
 * @param current The cursor's time, or `null` when none is set yet.
 * @param key The key.
 * @param big Shift was held.
 * @returns The new time, or `null` when the range is empty.
 */
export function stepCursor(
  times: readonly number[],
  range: readonly [number, number],
  current: number | null,
  key: CursorKey,
  big = false,
): number | null {
  if (range[1] < range[0]) return null;
  if (key === 'Home') return times[range[0]];
  if (key === 'End') return times[range[1]];
  const step = big || key === 'PageUp' || key === 'PageDown' ? 10 : 1;
  const direction = key === 'ArrowLeft' || key === 'PageUp' ? -1 : 1;
  if (current === null) return times[direction < 0 ? range[1] : range[0]];
  const here = nearestIndex(times, current, range[0], range[1]);
  const next = Math.min(range[1], Math.max(range[0], here + direction * step));
  return times[next];
}

/** A least-squares straight line, `value = intercept + slope × time`. */
export interface LinearFit {
  /** Change per millisecond. */
  slope: number;
  /** Value at time 0. */
  intercept: number;
  /** Standard deviation of the readings around the line. */
  spread: number;
}

/**
 * Fit a straight line through the readings (gaps skipped).
 *
 * @param times Times.
 * @param values Values.
 * @returns The fit, or `null` with fewer than two readings.
 */
export function linearFit(times: readonly number[], values: readonly Reading[]): LinearFit | null {
  let n = 0;
  let sx = 0;
  let sy = 0;
  let sxx = 0;
  let sxy = 0;
  // Centre the times so the squares do not lose precision at epoch-millisecond magnitudes.
  const t0 = times[0] ?? 0;
  for (let i = 0; i < times.length; i++) {
    const v = values[i];
    if (!isReading(v)) continue;
    const t = times[i] - t0;
    n++;
    sx += t;
    sy += v;
    sxx += t * t;
    sxy += t * v;
  }
  if (n < 2) return null;
  const denominator = n * sxx - sx * sx;
  const slope = denominator === 0 ? 0 : (n * sxy - sx * sy) / denominator;
  const interceptAtT0 = (sy - slope * sx) / n;
  let squares = 0;
  for (let i = 0; i < times.length; i++) {
    const v = values[i];
    if (!isReading(v)) continue;
    const e = v - (interceptAtT0 + slope * (times[i] - t0));
    squares += e * e;
  }
  return { slope, intercept: interceptAtT0 - slope * t0, spread: Math.sqrt(squares / n) };
}

/**
 * When a rising (or falling) line reaches a threshold.
 *
 * @param fit The line.
 * @param threshold The value.
 * @param from Only times after this count.
 * @returns The time it is reached, or `null` when it never is (flat, or moving away).
 */
export function crossingTime(fit: LinearFit, threshold: number, from: number): number | null {
  if (fit.slope === 0) return null;
  const t = (threshold - fit.intercept) / fit.slope;
  return t >= from ? t : null;
}

/** The shortest history a forecast is made from: a week. Under it, a trend is a guess. */
export const FORECAST_MIN_HISTORY_MS = 7 * 86_400_000;

/**
 * How far either side of the trend a forecast may be, `ahead` milliseconds after the last reading.
 *
 * Twice the scatter of the readings around their line, plus four tenths of the trend's own change:
 * it widens with distance, as the design's band does.
 *
 * @param fit The line through the history.
 * @param ahead Milliseconds after the last reading.
 * @returns The half-width of the band, in the readings' unit.
 */
export function forecastSpread(fit: LinearFit, ahead: number): number {
  return 2 * fit.spread + Math.abs(fit.slope) * Math.max(0, ahead) * 0.4;
}

/** Where a trend is heading, and how sure that is. */
export interface Forecast {
  /**
   * - `none`: no reading at all;
   * - `short`: under a week of readings, so nothing is forecast;
   * - `over`: the latest reading is already at the threshold;
   * - `flat`: the trend is level or falling, and never reaches it;
   * - `heading`: it reaches it at `crossing`, and no sooner than `earliest` or later than `latest`.
   */
  state: 'none' | 'short' | 'over' | 'flat' | 'heading';
  /** The latest reading. */
  now: number | null;
  /** When it was read. */
  last: number;
  /** From the first reading to the last, in milliseconds. */
  history: number;
  /** The line through the history; `null` when there is none, or the history is too short. */
  fit: LinearFit | null;
  /** `heading`: when the trend, carried on from the latest reading, reaches the threshold. */
  crossing: number | null;
  /** `heading`: when the top of the band reaches it, which is the soonest it may be. */
  earliest: number | null;
  /** `heading`: when the bottom of the band reaches it, which is the latest. */
  latest: number | null;
}

/**
 * Carry a history's trend forward to a threshold.
 *
 * The trend starts from the latest reading (what is on the disk now), with the slope of the line
 * through the whole history. The range is where the band of {@link forecastSpread} meets the
 * threshold, so the dates said in words are the ones the drawing shows.
 *
 * @param times Times, ascending.
 * @param values Values; `null` is a gap.
 * @param threshold The value to act by.
 * @param minHistory The shortest history to forecast from (default a week).
 * @returns The forecast. See {@link Forecast}.
 */
export function forecast(
  times: readonly number[],
  values: readonly Reading[],
  threshold: number,
  minHistory = FORECAST_MIN_HISTORY_MS,
): Forecast {
  let first = -1;
  let end = -1;
  for (let i = 0; i < times.length; i++) {
    if (!isReading(values[i])) continue;
    if (first < 0) first = i;
    end = i;
  }
  const nothing = { fit: null, crossing: null, earliest: null, latest: null };
  if (end < 0) return { state: 'none', now: null, last: times[times.length - 1] ?? 0, history: 0, ...nothing };
  const now = values[end] as number;
  const last = times[end];
  const history = last - times[first];
  const fit = history >= minHistory ? linearFit(times, values) : null;
  if (!fit) return { state: 'short', now, last, history, ...nothing };
  if (now >= threshold) return { state: 'over', now, last, history, ...nothing, fit };
  if (!(fit.slope > 0)) return { state: 'flat', now, last, history, ...nothing, fit };
  const room = threshold - now;
  const scatter = 2 * fit.spread;
  return {
    state: 'heading',
    now,
    last,
    history,
    fit,
    crossing: last + room / fit.slope,
    earliest: last + Math.max(0, room - scatter) / (1.4 * fit.slope),
    latest: last + (room + scatter) / (0.6 * fit.slope),
  };
}

/**
 * The shade (0–6) of one heatmap cell, from its share of its column — the mockup's formula.
 *
 * A square root, so a bucket holding a few percent of requests is still visible beside one
 * holding most of them — the tail is what a latency heatmap is read for. A share under about
 * half a percent is left empty (0), as in the mockup, so the shape of the distribution is not
 * buried under a haze of single requests; the Data table still has every count.
 *
 * @param share The cell's share of its column, 0–1.
 * @returns A level, 0–6.
 */
export function heatLevel(share: number): number {
  if (!(share > 0)) return 0;
  return Math.max(0, Math.min(6, Math.ceil(Math.sqrt(share / 0.34) * 6 - 0.55)));
}

/**
 * The shade (0–6) of a count in a matrix, on a doubling scale so a 1 and a 30 differ.
 *
 * @param count The count.
 * @returns A level, 0–6; 0 only for zero.
 */
export function countLevel(count: number): number {
  if (!(count > 0)) return 0;
  return Math.min(6, 1 + Math.floor(Math.log2(count + 1)));
}

/**
 * Where a value sits on a heatmap's bucket axis, in rows (0 = bottom edge).
 *
 * The buckets are a log scale, so within a bucket the position is interpolated in log space.
 *
 * @param value The value (e.g. a p99 in ms).
 * @param uppers Each bucket's upper bound, ascending.
 * @returns A fractional row, clamped to `[0, uppers.length]`.
 */
export function bucketPosition(value: number, uppers: readonly number[]): number {
  if (uppers.length === 0 || !(value > 0)) return 0;
  const i = lowerBound(uppers, value);
  if (i >= uppers.length) return uppers.length;
  const upper = uppers[i];
  const lower = i === 0 ? upper / 2 : uppers[i - 1];
  const fraction = (Math.log(value) - Math.log(lower)) / (Math.log(upper) - Math.log(lower));
  return Math.max(0, i + Math.min(1, Math.max(0, fraction)));
}

/** Formatters by unit, in the mockup's words (`docs/mockups/ops-dashboard/index.html`). */
export const OPS_FORMAT: Readonly<Record<OpsUnit, (value: number) => string>> = {
  n: (v) =>
    Math.abs(v) >= 1e4
      ? `${(v / 1e3).toFixed(0)}K`
      : Math.abs(v) >= 100
        ? Math.round(v).toLocaleString('en-US')
        : String(+v.toFixed(1)),
  perSec: (v) => `${OPS_FORMAT.n(v)}/s`,
  ms: (v) =>
    v >= 1000 ? `${(v / 1000).toFixed(v < 1e4 ? 1 : 0)} s` : `${+v.toFixed(v < 10 ? 1 : 0)} ms`,
  s: (v) =>
    v >= 5400
      ? `${(v / 3600).toFixed(1)} h`
      : v >= 90
        ? `${+(v / 60).toFixed(v < 600 ? 1 : 0)} min`
        : `${Math.round(v)} s`,
  pct: (v) => `${+v.toFixed(v < 10 ? 2 : 0)}%`,
  mbs: (v) => `${+v.toFixed(1)} MB/s`,
  gb: (v) => `${+v.toFixed(v < 10 ? 1 : 0)} GB`,
  mb: (v) => (v >= 1024 ? `${(v / 1024).toFixed(1)} GB` : `${Math.round(v)} MB`),
  x: (v) => `${+v.toFixed(1)}×`,
  // US dollars: cents under a hundred, whole dollars from there.
  usd: (v) => (Math.abs(v) >= 100 ? `$${Math.round(v).toLocaleString('en-US')}` : `$${v.toFixed(2)}`),
};

/** The words for a missing reading, wherever a number would be. */
export const NO_READING = 'No reading';

/**
 * Format a reading, or say there is none.
 *
 * @param unit The unit.
 * @param value The reading.
 * @returns The text.
 */
export function formatReading(unit: OpsUnit, value: Reading | undefined): string {
  return isReading(value) ? OPS_FORMAT[unit](value) : NO_READING;
}

const HOUR = 3_600_000;

/**
 * A time as a reader wants it at this zoom: `14:05` within a day, `Dec 24, 14:05` across days.
 *
 * @param t Epoch milliseconds.
 * @param spanMs The width of the visible span; above 30 hours the date is added.
 * @param timeZone IANA zone (default the reader's own).
 * @returns The label.
 */
export function formatTime(t: number, spanMs: number, timeZone?: string): string {
  const withDate = spanMs > 30 * HOUR;
  return new Intl.DateTimeFormat('en-GB', {
    ...(withDate ? { month: 'short', day: 'numeric' } : {}),
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
    timeZone,
  }).format(t);
}

/**
 * Evenly spaced tick times across a span, in the middle of each slot like the mockup's.
 *
 * @param span The visible span.
 * @param width The plot's width in pixels.
 * @returns The tick times.
 */
export function timeTicks(span: TimeSpan, width: number): number[] {
  const wide = span[1] - span[0] > 30 * HOUR;
  const count = Math.max(2, Math.floor(width / (wide ? 125 : 85)));
  return Array.from({ length: count }, (_, i) => span[0] + ((span[1] - span[0]) * (i + 0.5)) / count);
}

/**
 * A series in words — what an `aria-label` or a summary row says the shape shows.
 *
 * @param unit The unit.
 * @param values The values in view.
 * @returns E.g. `"latest 34 ms, high 410 ms, low 21 ms, 2 gaps"`, or `"no readings"`.
 */
export function describeReadings(unit: OpsUnit, values: readonly Reading[]): string {
  let latest: number | null = null;
  let high = -Infinity;
  let low = Infinity;
  let gaps = 0;
  let wasGap = false;
  for (const v of values) {
    if (!isReading(v)) {
      if (!wasGap) gaps++;
      wasGap = true;
      continue;
    }
    wasGap = false;
    latest = v;
    high = Math.max(high, v);
    low = Math.min(low, v);
  }
  if (latest === null) return 'no readings';
  const f = OPS_FORMAT[unit];
  const gapText = gaps ? `, ${gaps} gap${gaps === 1 ? '' : 's'}` : '';
  return `latest ${f(latest)}, high ${f(high)}, low ${f(low)}${gapText}`;
}
