/**
 * Cost of watching (OPS-1.22, #8195): the arithmetic of the Operations page's last section.
 * React-free and DOM-free, so that it is unit-tested directly (`tests/monitor-cost-model.test.ts`).
 *
 * - **The table of sources** ({@link sourceRows}): how many panels draw from each source is counted
 *   from the page's own panels, on both dashboards ({@link panelsBySource}); how many numbers are
 *   kept of it, and how often it is read, is what the monitor API answers (`number_sources`), which
 *   counts them in the metrics database.
 * - **The figures** ({@link costFigures}): what the metrics database keeps and writes, and its own
 *   disk, processor and memory beside their budgets. The budgets are settings of the installation,
 *   answered with the readings.
 * - **The page timing itself** ({@link drawLog}, {@link pageFigure}): how many of its panels the
 *   page has drawn, and how long working those drawings out took.
 *
 * The design is `docs/mockups/ops-dashboard/index.html`, its last section. The design's figures are
 * samples; every number here is a reading.
 */

import { NO_READING, OPS_FORMAT, type OpsUnit } from '@/app/components/ui/opsCharts';
import {
  LOADING,
  SOURCES,
  kitUnit,
  numberCell,
  wholeNumber,
  type Dashboard,
  type KeyFigure,
  type PanelAnswer,
  type SourceId,
} from './operationsModel';

// ---------------------------------------------------------------------------------------------
// The table of sources
// ---------------------------------------------------------------------------------------------

/**
 * How many panels draw from each source, counted from the dashboards' own panels.
 *
 * @param dashboards The dashboards of the monitor site.
 * @returns The count by source. A panel that is on two dashboards counts on each.
 */
export function panelsBySource(dashboards: readonly Dashboard[]): Map<SourceId, number> {
  const counts = new Map<SourceId, number>();
  for (const each of dashboards) {
    for (const panel of each.panels) counts.set(panel.source, (counts.get(panel.source) ?? 0) + 1);
  }
  return counts;
}

/**
 * How many panels the dashboards have.
 *
 * @param dashboards The dashboards of the monitor site.
 * @returns The number of panels, counted as {@link panelsBySource} counts them.
 */
export function panelCount(dashboards: readonly Dashboard[]): number {
  return dashboards.reduce((sum, each) => sum + each.panels.length, 0);
}

/** One row of the table of sources. */
export interface SourceRow {
  id: SourceId;
  /** Its name, as in a panel's header. */
  name: string;
  /** What it is. */
  what: string;
  /** How many panels draw from it. */
  panels: number;
  /** How many numbers the metrics database keeps of it, in words when there is no count. */
  numbers: string;
  /** How often it is read. */
  every: string;
  /** What reading it adds to the machine. */
  adds: string;
}

/**
 * The table of sources: one row per source, in the design's order.
 *
 * @param dashboards The dashboards of the monitor site: their panels are counted.
 * @param answer The `number_sources` panel's answer, or `undefined` before it arrives.
 * @returns The rows. A source that collects nothing keeps `none`; a count the monitor API did not
 *   answer is {@link NO_READING}, never a zero.
 */
export function sourceRows(dashboards: readonly Dashboard[], answer: PanelAnswer | undefined): SourceRow[] {
  const panels = panelsBySource(dashboards);
  const counted = new Map((answer?.rows ?? []).map((row) => [row.id, row]));
  return SOURCES.map((source) => {
    const row = counted.get(source.id);
    const numbers = numberCell(row, 'numbers');
    const seconds = numberCell(row, 'every');
    return {
      id: source.id,
      name: source.name,
      what: source.what,
      panels: panels.get(source.id) ?? 0,
      numbers: source.id === 'history' ? 'none' : numbers === null ? NO_READING : wholeNumber(numbers),
      every: source.every ?? (seconds === null ? NO_READING : OPS_FORMAT.s(seconds)),
      adds: source.adds,
    };
  });
}

// ---------------------------------------------------------------------------------------------
// The figures
// ---------------------------------------------------------------------------------------------

/** The section's figures that the monitor API answers, in the design's order. */
export const COST_FIGURES: readonly { id: string; label: string }[] = [
  { id: 'numbers_kept', label: 'Numbers kept over time' },
  { id: 'readings_per_minute', label: 'Readings a minute' },
  { id: 'history_kept_days', label: 'History kept for' },
  { id: 'history_on_disk', label: 'History on disk' },
  { id: 'metrics_database_processor', label: 'Metrics database processor' },
  { id: 'metrics_database_memory', label: 'Metrics database memory' },
];

/** The figure of the page timing itself: the seventh tile. */
export const PAGE_FIGURE = { id: 'this_page', label: 'This page' } as const;

/**
 * A reading beside its budget, in words.
 *
 * @param value The reading.
 * @param budget The budget, or `null` when none is set.
 * @param unit The unit of both.
 * @returns `"budget 2.0 GB"`, `"over its budget of 256 MB"` or `"no budget set"`.
 */
export function againstBudget(value: number | null, budget: number | null, unit: OpsUnit): string {
  if (budget === null) return 'no budget set';
  const text = OPS_FORMAT[unit](budget);
  return value !== null && value > budget ? `over its budget of ${text}` : `budget ${text}`;
}

/**
 * The six figures the monitor API answers.
 *
 * @param answer The `watching_cost` panel's answer, or `undefined` before it arrives.
 * @param panels How many panels the two dashboards have ({@link panelCount}).
 * @returns One tile per figure, always six. A figure without a reading says so and is never a zero.
 */
export function costFigures(answer: PanelAnswer | undefined, panels: number): KeyFigure[] {
  const rows = new Map((answer?.rows ?? []).map((row) => [row.id, row]));
  return COST_FIGURES.map(({ id, label }) => {
    if (!answer) return { id, label, value: LOADING, note: '' };
    if (answer.status === 'unavailable') return { id, label, value: 'Unavailable', note: '' };
    const row = rows.get(id);
    const value = numberCell(row, 'value');
    const words = (text: (reading: number) => string) => (value === null ? NO_READING : text(value));
    switch (id) {
      case 'numbers_kept':
        return { id, label, value: words(wholeNumber), note: `for ${wholeNumber(panels)} panels on both dashboards` };
      case 'readings_per_minute':
        return { id, label, value: words(wholeNumber), note: 'written by the metrics database' };
      case 'history_kept_days':
        return {
          id,
          label,
          value: words((days) => `${wholeNumber(days)} ${Math.round(days) === 1 ? 'day' : 'days'}`),
          note: 'a setting; comparing 30 days with the 30 before needs 60',
        };
      default: {
        const unit = kitUnit(row?.unit);
        const budget = againstBudget(value, numberCell(row, 'budget'), unit);
        return {
          id,
          label,
          value: words(OPS_FORMAT[unit]),
          note: id === 'metrics_database_processor' ? `of one core; ${budget}` : budget,
        };
      }
    }
  });
}

// ---------------------------------------------------------------------------------------------
// The page timing itself
// ---------------------------------------------------------------------------------------------

/** What the page has drawn so far. */
export interface DrawTotals {
  /** How many of its panels it has drawn. */
  panels: number;
  /** How long working out the drawing each of them shows now took, in milliseconds, added up. */
  ms: number;
}

/** The page's record of its own drawing. */
export interface DrawLog {
  /** A panel was drawn: how long its drawing took. A panel drawn again replaces its time. */
  record(id: string, ms: number): void;
  /** Calls `listener` after every change; returns the function that stops. */
  subscribe(listener: () => void): () => void;
  /** The totals; the same object until something changes. */
  totals(): DrawTotals;
}

/**
 * A record of what the page drew.
 *
 * @returns An empty record.
 */
export function drawLog(): DrawLog {
  const times = new Map<string, number>();
  const listeners = new Set<() => void>();
  let totals: DrawTotals = { panels: 0, ms: 0 };
  return {
    record(id, ms) {
      if (!Number.isFinite(ms) || ms < 0) return;
      times.set(id, ms);
      let sum = 0;
      times.forEach((each) => {
        sum += each;
      });
      totals = { panels: times.size, ms: sum };
      listeners.forEach((listener) => listener());
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    totals: () => totals,
  };
}

/**
 * The tile of the page timing itself.
 *
 * @param drawn What the page has drawn ({@link DrawLog.totals}).
 * @param onPage How many panels the page has.
 * @returns `"9 of 63 panels"`, and under it how long that took and whether the rest wait off screen.
 */
export function pageFigure(drawn: DrawTotals, onPage: number): KeyFigure {
  const value = `${wholeNumber(drawn.panels)} of ${wholeNumber(onPage)} panels`;
  if (drawn.panels === 0) return { ...PAGE_FIGURE, value, note: 'none drawn yet' };
  // Too short for the browser's clock to tell is not no time at all.
  const took = drawn.ms < 0.05 ? 'under 0.1' : drawn.ms < 10 ? drawn.ms.toFixed(1) : wholeNumber(drawn.ms);
  const rest = drawn.panels < onPage ? '; the rest wait off screen' : ', as each came into view';
  return { ...PAGE_FIGURE, value, note: `drawn in ${took} ms${rest}` };
}
