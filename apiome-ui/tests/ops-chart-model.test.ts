/**
 * The operations chart kit's arithmetic (OPS-1.7, #8178).
 *
 * `opsChartModel.ts` is React-free, so the parts of a chart that can be wrong without looking
 * wrong — where a gap breaks the line, which reading the cursor lands on, how a stack adds up,
 * when a drag is a zoom, when a forecast crosses its line — are asserted directly here.
 */

import {
  bandPath,
  bucketPosition,
  countLevel,
  FORECAST_MIN_HISTORY_MS,
  crossingTime,
  forecast,
  forecastSpread,
  describeReadings,
  formatReading,
  formatTime,
  heatLevel,
  linePath,
  linearFit,
  linearScale,
  lowerBound,
  NO_READING,
  nearestIndex,
  niceCeil,
  OPS_FORMAT,
  runs,
  stackSeries,
  stackTotals,
  stepCursor,
  timeTicks,
  valueDomain,
  visibleRange,
  zoomBy,
  zoomFromDrag,
} from '../src/app/components/ui/opsCharts/opsChartModel';
import recorded from './fixtures/ops/disk-used-90-days.json';

const identity = (v: number) => v;

describe('finding readings in time', () => {
  const times = [0, 10, 20, 30, 40];

  it('lowerBound finds the first time at or after t', () => {
    expect(lowerBound(times, -5)).toBe(0);
    expect(lowerBound(times, 10)).toBe(1);
    expect(lowerBound(times, 11)).toBe(2);
    expect(lowerBound(times, 99)).toBe(5);
  });

  it('nearestIndex snaps to the closest reading, within the range', () => {
    expect(nearestIndex(times, 14)).toBe(1);
    expect(nearestIndex(times, 16)).toBe(2);
    expect(nearestIndex(times, 15)).toBe(1); // a tie goes to the earlier reading
    expect(nearestIndex(times, 99)).toBe(4);
    expect(nearestIndex(times, -99)).toBe(0);
    expect(nearestIndex(times, 35, 0, 2)).toBe(2);
    expect(nearestIndex([], 5)).toBe(-1);
  });

  it('visibleRange keeps one reading either side, so lines reach the plot edges', () => {
    expect(visibleRange(times, [12, 28])).toEqual([1, 3]);
    expect(visibleRange(times, [0, 40])).toEqual([0, 4]);
    expect(visibleRange(times, [100, 200])).toEqual([0, -1]);
    expect(visibleRange([], [0, 1])).toEqual([0, -1]);
  });

  it('visibleRange keeps the two readings around a span narrower than one step', () => {
    expect(visibleRange(times, [12, 18])).toEqual([1, 2]);
  });
});

describe('the value axis', () => {
  it('niceCeil rounds up to 1, 2, 2.5, 3, 4, 5 or 10 of a power of ten', () => {
    expect(niceCeil(0.7)).toBe(1);
    expect(niceCeil(1.5)).toBe(2);
    expect(niceCeil(2.2)).toBe(2.5);
    expect(niceCeil(37)).toBe(40);
    expect(niceCeil(450)).toBe(500);
    expect(niceCeil(0)).toBe(1);
    expect(niceCeil(Number.NaN)).toBe(1);
  });

  it('valueDomain takes the largest value of lines, and the largest total of a stack', () => {
    const a = [1, 2, 3];
    const b = [4, 1, 1];
    // Lines: the top is 4, a step of 1.02 rounds up to 2.
    expect(valueDomain({ series: [a, b], range: [0, 2] })).toEqual([0, 8]);
    // Stacked: the top is 5 (index 0), a step of 1.275 rounds up to 2.
    expect(valueDomain({ series: [a, b], range: [0, 2], stacked: true })).toEqual([0, 8]);
    // Only the range counts.
    expect(valueDomain({ series: [[1, 100]], range: [0, 0] })[1]).toBeCloseTo(1.2, 9);
  });

  it('valueDomain makes every step a nice number', () => {
    const [, top] = valueDomain({ series: [[0, 37]], range: [0, 1] });
    expect(top / 4).toBe(niceCeil((37 / 4) * 1.02));
    const [, stackTop] = valueDomain({ series: [[10, 20], [30, 5]], range: [0, 1], stacked: true });
    expect(stackTop / 4).toBe(niceCeil((40 / 4) * 1.02));
  });

  it('valueDomain skips gaps', () => {
    expect(valueDomain({ series: [[null, 3, Number.NaN]], range: [0, 2] })).toEqual([0, 4]);
  });

  it('valueDomain makes room for a limit within reach, and ignores one far above', () => {
    const near = valueDomain({ series: [[0, 0.5]], range: [0, 1], limit: 1 });
    expect(near[1]).toBeGreaterThanOrEqual(1);
    const far = valueDomain({ series: [[0, 10]], range: [0, 1], limit: 1000 });
    expect(far[1]).toBeLessThan(1000);
  });

  it('valueDomain honours a pinned min and max', () => {
    expect(valueDomain({ series: [[95]], range: [0, 0], min: 90, max: 100 })).toEqual([90, 100]);
    expect(valueDomain({ series: [[95]], range: [0, 0], min: 90, max: 80 })).toEqual([90, 91]);
  });

  it('linearScale maps one interval on another', () => {
    const y = linearScale(0, 100, 130, 10);
    expect(y(0)).toBe(130);
    expect(y(100)).toBe(10);
    expect(y(50)).toBe(70);
    expect(linearScale(5, 5, 1, 2)(9)).toBe(1);
  });
});

describe('a gap is drawn as a gap', () => {
  const times = [0, 1, 2, 3, 4, 5];

  it('linePath starts a new subpath after every gap', () => {
    const d = linePath(times, [1, 2, null, 4, 5, 6], [0, 5], identity, identity);
    expect(d).toBe('M0.0 1.0L1.0 2.0M3.0 4.0L4.0 5.0L5.0 6.0');
    expect(d.match(/M/g)).toHaveLength(2);
  });

  it('linePath draws a lone reading as a dot, not nothing', () => {
    expect(linePath(times, [null, 2, null, null, null, null], [0, 5], identity, identity)).toBe('M1.0 2.0h0');
  });

  it('linePath treats non-finite numbers as gaps, and draws nothing for no readings', () => {
    expect(linePath(times, [Number.NaN, Infinity, null, null, null, null], [0, 5], identity, identity)).toBe('');
  });

  it('linePath draws only the range asked for', () => {
    expect(linePath(times, [1, 2, 3, 4, 5, 6], [2, 3], identity, identity)).toBe('M2.0 3.0L3.0 4.0');
  });

  it('runs lists the stretches with readings in every series', () => {
    expect(runs([[1, 1, null, 1, 1, 1], [1, 1, 1, 1, null, 1]], [0, 5])).toEqual([
      [0, 1],
      [3, 3],
      [5, 5],
    ]);
  });

  it('bandPath closes one area per run, and skips a run of one reading', () => {
    const d = bandPath(times, [2, 2, null, 2, 2, 2], [0, 0, 0, 0, 0, 0], [0, 5], identity, identity);
    expect(d.match(/Z/g)).toHaveLength(2);
    expect(bandPath(times, [null, 2, null, null, null, null], [0, 0, 0, 0, 0, 0], [0, 5], identity, identity)).toBe('');
  });

  it('a stack is a gap wherever any of its series is', () => {
    const layers = stackSeries([[1, 1, 1], [2, null, 2]], 3);
    expect(layers[0].low).toEqual([0, null, 0]);
    expect(layers[0].high).toEqual([1, null, 1]);
    expect(layers[1].low).toEqual([1, null, 1]);
    expect(layers[1].high).toEqual([3, null, 3]);
    expect(stackTotals([[1, 1, 1], [2, null, 2]], 3)).toEqual([3, null, 3]);
    expect(stackTotals([], 2)).toEqual([null, null]);
  });
});

describe('zoom', () => {
  it('a drag over 3% of the span zooms to it, earliest first', () => {
    expect(zoomFromDrag(800, 200, [0, 1000])).toEqual([200, 800]);
  });

  it('a short drag is a click, not a zoom', () => {
    expect(zoomFromDrag(500, 520, [0, 1000])).toBeNull();
  });

  it('a drag past the edge is cut at the edge', () => {
    expect(zoomFromDrag(-100, 300, [0, 1000])).toEqual([0, 300]);
  });

  it('zoomBy halves the span about the cursor and stays inside the range', () => {
    expect(zoomBy([0, 1000], [0, 1000], 0.5, 500)).toEqual([250, 750]);
    expect(zoomBy([0, 1000], [0, 1000], 0.5, 1000)).toEqual([500, 1000]);
    expect(zoomBy([0, 1000], [0, 1000], 0.5)).toEqual([250, 750]);
  });

  it('zoomBy out to the whole range is no zoom', () => {
    expect(zoomBy([250, 750], [0, 1000], 2)).toBeNull();
    expect(zoomBy([400, 500], [0, 1000], 2, 450)).toEqual([350, 550]);
  });
});

describe('the keyboard cursor', () => {
  const times = Array.from({ length: 30 }, (_, i) => i * 10);

  it('starts at an end, then steps one reading, or ten with Shift', () => {
    expect(stepCursor(times, [0, 29], null, 'ArrowRight')).toBe(0);
    expect(stepCursor(times, [0, 29], null, 'ArrowLeft')).toBe(290);
    expect(stepCursor(times, [0, 29], 50, 'ArrowRight')).toBe(60);
    expect(stepCursor(times, [0, 29], 50, 'ArrowLeft')).toBe(40);
    expect(stepCursor(times, [0, 29], 50, 'ArrowRight', true)).toBe(150);
    expect(stepCursor(times, [0, 29], 150, 'PageUp')).toBe(50);
    expect(stepCursor(times, [0, 29], 150, 'PageDown')).toBe(250);
  });

  it('stops at the ends of the visible range', () => {
    expect(stepCursor(times, [5, 10], 100, 'ArrowRight')).toBe(100);
    expect(stepCursor(times, [5, 10], 50, 'ArrowLeft', true)).toBe(50);
    expect(stepCursor(times, [5, 10], 70, 'Home')).toBe(50);
    expect(stepCursor(times, [5, 10], 70, 'End')).toBe(100);
    expect(stepCursor(times, [5, 4], 70, 'End')).toBeNull();
  });
});

describe('forecast', () => {
  const DAY = 86_400_000;
  const times = Array.from({ length: 31 }, (_, i) => 1_800_000_000_000 + i * DAY);

  it('fits a straight line through the readings, skipping gaps', () => {
    const values = times.map((_, i) => (i === 5 ? null : 50 + i));
    const fit = linearFit(times, values)!;
    expect(fit.slope * DAY).toBeCloseTo(1, 6);
    expect(fit.intercept + fit.slope * times[10]).toBeCloseTo(60, 6);
    expect(fit.spread).toBeCloseTo(0, 6);
  });

  it('says when the line crosses a threshold, or that it never does', () => {
    const fit = linearFit(times, times.map((_, i) => 50 + i))!;
    const at = crossingTime(fit, 90, times[30])!;
    expect(Math.round((at - times[30]) / DAY)).toBe(10);
    expect(crossingTime({ slope: 0, intercept: 50, spread: 0 }, 90, 0)).toBeNull();
    expect(crossingTime(linearFit(times, times.map((_, i) => 80 - i))!, 90, times[30])).toBeNull();
  });

  it('cannot fit fewer than two readings', () => {
    expect(linearFit([1], [1])).toBeNull();
    expect(linearFit([1, 2], [1, null])).toBeNull();
  });
});

describe('a forecast with its range (OPS-1.10, #8181)', () => {
  const DAY = 86_400_000;
  const times = Array.from({ length: 31 }, (_, i) => 1_800_000_000_000 + i * DAY);
  const days = (t: number | null, from: number) => Math.round(((t as number) - from) / DAY);

  it('carries the trend on from the latest reading, and says the soonest and the latest it may be', () => {
    const result = forecast(times, times.map((_, i) => 50 + i), 90);
    expect(result.state).toBe('heading');
    expect([result.now, result.last, result.history]).toEqual([80, times[30], 30 * DAY]);
    // A point a day, ten to go. With no scatter the band is the trend, four tenths faster or slower.
    expect(days(result.crossing, times[30])).toBe(10);
    expect(days(result.earliest, times[30])).toBe(7);
    expect(days(result.latest, times[30])).toBe(17);
    expect(result.earliest!).toBeLessThan(result.crossing!);
    expect(result.crossing!).toBeLessThan(result.latest!);
  });

  it('is less sure of readings that scatter: the range is wider, and is where the band meets the line', () => {
    const steady = forecast(times, times.map((_, i) => 50 + i), 90);
    const noisy = forecast(times, times.map((_, i) => 50 + i + (i % 2 ? 2 : -2) + (i === 30 ? 2 : 0)), 90);
    expect(noisy.now).toBe(80);
    expect(noisy.latest! - noisy.earliest!).toBeGreaterThan(steady.latest! - steady.earliest!);
    const { fit, now, last } = noisy;
    const edge = (t: number, sign: 1 | -1) => now! + fit!.slope * (t - last) + sign * forecastSpread(fit!, t - last);
    expect(edge(noisy.earliest!, 1)).toBeCloseTo(90, 6);
    expect(edge(noisy.latest!, -1)).toBeCloseTo(90, 6);
  });

  it('says nothing with under a week of readings, however many there are', () => {
    expect(FORECAST_MIN_HISTORY_MS).toBe(7 * DAY);
    const hourly = Array.from({ length: 6 * 24 }, (_, i) => times[0] + i * 3_600_000);
    const short = forecast(hourly, hourly.map((_, i) => 50 + i / 10), 90);
    expect(short).toMatchObject({ state: 'short', fit: null, crossing: null, earliest: null, latest: null });
    expect(Math.floor(short.history / DAY)).toBe(5);
    // The week is counted from the first reading, not from the first time asked for.
    const late = times.map((_, i) => (i < 25 ? null : 50 + i));
    expect(forecast(times, late, 90).state).toBe('short');
    expect(forecast(times.slice(0, 8), times.slice(0, 8).map((_, i) => 50 + i), 90).state).toBe('heading');
  });

  it('knows a disk already over the line, one that is not filling, and one never read', () => {
    expect(forecast(times, times.map((_, i) => 65 + i), 90)).toMatchObject({ state: 'over', now: 95, crossing: null });
    expect(forecast(times, times.map(() => 50), 90).state).toBe('flat');
    expect(forecast(times, times.map((_, i) => 80 - i), 90).state).toBe('flat');
    expect(forecast(times, times.map(() => null), 90)).toMatchObject({ state: 'none', now: null, last: times[30] });
    expect(forecast([], [], 90)).toMatchObject({ state: 'none', last: 0 });
  });

  describe('on a recorded data set', () => {
    // 90 days of a disk, every three hours: tests/fixtures/ops/disk-used-90-days.json.
    const all = recorded.values.map((value, i) => ({ t: recorded.start + i * recorded.step_ms, value }));
    const reached = all.find((reading) => reading.value >= 90)!.t;

    it.each([30, 37, 45, 55])('after %i days, the day the disk reached 90%% is inside the range said', (after) => {
      const known = all.filter((reading) => reading.t < recorded.start + after * DAY);
      const result = forecast(known.map((reading) => reading.t), known.map((reading) => reading.value), 90);
      expect(result.state).toBe('heading');
      expect(result.earliest!).toBeLessThanOrEqual(reached);
      expect(result.latest!).toBeGreaterThanOrEqual(reached);
      // A range that said nothing would pass too: it is narrower than the history it came from.
      expect(result.latest! - result.earliest!).toBeLessThan(after * DAY * 2.5);
    });

    it('says nothing of its first six days', () => {
      const known = all.filter((reading) => reading.t < recorded.start + 6 * DAY);
      expect(forecast(known.map((reading) => reading.t), known.map((reading) => reading.value), 90).state).toBe('short');
    });
  });
});

describe('shading', () => {
  it('heatLevel is 0 for nothing or a sliver, and rises with the share, up to 6', () => {
    expect(heatLevel(0)).toBe(0);
    expect(heatLevel(0.001)).toBe(0);
    expect(heatLevel(0.01)).toBe(1);
    expect(heatLevel(0.1)).toBeGreaterThan(heatLevel(0.01));
    expect(heatLevel(1)).toBe(6);
  });

  it('countLevel doubles, so 1 differs from nothing and 30 from 3', () => {
    expect(countLevel(0)).toBe(0);
    expect(countLevel(1)).toBe(2);
    expect(countLevel(3)).toBe(3);
    expect(countLevel(30)).toBe(5);
    expect(countLevel(10_000)).toBe(6);
  });

  it('bucketPosition interpolates in log space within a bucket', () => {
    const uppers = [5, 10, 20, 40];
    expect(bucketPosition(10, uppers)).toBeCloseTo(2, 6);
    expect(bucketPosition(Math.sqrt(200), uppers)).toBeCloseTo(2.5, 6);
    expect(bucketPosition(1000, uppers)).toBe(4);
    expect(bucketPosition(0, uppers)).toBe(0);
    expect(bucketPosition(5, [])).toBe(0);
  });
});

describe('words', () => {
  it('formats each unit as the mockup does', () => {
    expect(OPS_FORMAT.ms(34)).toBe('34 ms');
    expect(OPS_FORMAT.ms(1250)).toBe('1.3 s');
    expect(OPS_FORMAT.pct(0.06)).toBe('0.06%');
    expect(OPS_FORMAT.pct(41)).toBe('41%');
    expect(OPS_FORMAT.s(300)).toBe('5 min');
    expect(OPS_FORMAT.s(7200)).toBe('2.0 h');
    expect(OPS_FORMAT.n(12_500)).toBe('13K');
    expect(OPS_FORMAT.n(1234)).toBe('1,234');
    expect(OPS_FORMAT.perSec(4.25)).toBe('4.3/s');
    expect(OPS_FORMAT.mb(2048)).toBe('2.0 GB');
    expect(OPS_FORMAT.x(14.4)).toBe('14.4×');
  });

  it('says "No reading" for a gap, never 0', () => {
    expect(formatReading('ms', null)).toBe(NO_READING);
    expect(formatReading('ms', Number.NaN)).toBe(NO_READING);
    expect(formatReading('ms', 0)).toBe('0 ms');
  });

  it('formats a time in the zone asked for, adding the date across days', () => {
    const t = Date.UTC(2026, 11, 24, 15, 5);
    expect(formatTime(t, 6 * 3_600_000, 'UTC')).toBe('15:05');
    expect(formatTime(t, 48 * 3_600_000, 'UTC')).toBe('24 Dec, 15:05');
  });

  it('timeTicks spreads labels across the width', () => {
    const ticks = timeTicks([0, 1000], 425);
    expect(ticks).toHaveLength(5);
    expect(ticks[0]).toBe(100);
  });

  it('describeReadings states latest, high, low and gaps', () => {
    expect(describeReadings('ms', [10, null, null, 30, 20])).toBe('latest 20 ms, high 30 ms, low 10 ms, 1 gap');
    expect(describeReadings('ms', [null])).toBe('no readings');
  });
});
