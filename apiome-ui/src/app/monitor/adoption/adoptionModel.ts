/**
 * The Adoption dashboard's arithmetic (OPS-1.25, #8200): React-free and DOM-free.
 *
 * The second dashboard of the monitor site: who uses Apiome, whether they come back, how deeply
 * they use it, and whether the system behind them is holding up. What it shows is worked out here
 * from what the monitor API answered, so that it can be unit-tested
 * (`tests/monitor-adoption-model.test.ts`):
 *
 * - **the dashboard**: its four sections and their panels, in the design's order, and what each is
 *   asked for with ({@link ADOPTION});
 * - **the seven key figures** ({@link adoptionFigures}): six of the hourly count and the time on
 *   target of the track record. The share still active after four weeks has no number while there
 *   are under four weeks of counts, and says so;
 * - **retention by week of first import** ({@link cohortRows}): each share with the number of
 *   workspaces behind it;
 * - **what active workspaces did** ({@link activeDid}): each share with its count.
 *
 * **Counts only**: nothing here holds the name of a workspace, a project or a person. A number that
 * covers too few workspaces to be shown says so in words and is never drawn as zero.
 *
 * The design is `docs/mockups/ops-dashboard/index.html`, the Adoption dashboard: same panels, order
 * and words.
 */

import { NO_READING } from '@/app/components/ui/opsCharts';
import {
  FREE_PLAN_PANEL,
  LOADING,
  NO_COUNT,
  NO_COUNT_YET,
  PRODUCT_PANELS,
  RECORD_DAYS_PANEL,
  RECORD_PANELS,
  TOO_FEW,
  TRACK_RECORD_PANEL,
  barCount,
  dashboard,
  numberCell,
  shareRoundedDown,
  wholeNumber,
  type AnswerRow,
  type CountBar,
  type Dashboard,
  type KeyFigure,
  type PanelAnswer,
  type PanelSpec,
  type SectionSpec,
} from '../operations/operationsModel';

// ---------------------------------------------------------------------------------------------
// The panels, in the design's order
// ---------------------------------------------------------------------------------------------

/** The six counted figures above the charts, and how many workspaces are left out. */
export const ADOPTION_FIGURES_PANEL = 'adoption_figures';
/** Still active, by weeks since a first import: the table. */
export const COHORTS_PANEL = 'retention_by_first_import';
/** What the workspaces active this week did in it. */
export const ACTIVE_DID_PANEL = 'active_workspaces_did';
/** Cost to run for each active workspace: on the page only where a hosting bill is set. */
export const COST_PANEL = 'cost_per_active_workspace';

/** A panel of Product use, as it is on Operations. */
function productPanel(id: string): PanelSpec {
  const spec = PRODUCT_PANELS.find((panel) => panel.id === id);
  if (!spec) throw new Error(`Product use has no panel ${id}`);
  return spec;
}

/** A chart of hourly counts, half the page wide. */
function countedChart(id: string, title: string, more: Partial<PanelSpec> = {}): PanelSpec {
  return {
    id,
    title,
    source: 'counts',
    draw: 'chart',
    span: 6,
    height: 190,
    room: 212,
    counted: true,
    empty: NO_COUNT_YET,
    ...more,
  };
}

/** Retention: who comes back. */
export const RETENTION_PANELS: readonly PanelSpec[] = [
  {
    id: COHORTS_PANEL,
    title: 'Still active, by weeks since a first import',
    source: 'counts',
    draw: 'cohorts',
    span: 8,
    room: 270,
    counted: true,
    // The last good count, whatever range is on screen.
    fixedRange: '30d',
    empty: NO_COUNT_YET,
  },
  countedChart('retention_after_first_import', 'Still active after a first import', {
    span: 4,
    height: 262,
    room: 284,
    min: 0,
    max: 100,
    tones: { '1': 'blue', '4': 'amber', '8': 'violet' },
  }),
  countedChart('workspaces_by_last_active', 'Workspaces, by when they were last active', {
    tones: { week: 'blue', four_weeks: 'emerald', longer: 'neutral' },
  }),
  countedChart('workspaces_gained_and_quiet', 'Workspaces gained and gone quiet, per week', {
    tones: { new: 'blue', came_back: 'emerald', went_quiet: 'orange' },
  }),
];

/** Depth of use: how much of Apiome a workspace uses. */
export const DEPTH_PANELS: readonly PanelSpec[] = [
  countedChart('versions_imported_per_week', 'Versions imported per week', { tones: { later: 'blue', first: 'emerald' } }),
  countedChart('versions_per_project', 'Versions per project', { tones: { median: 'blue', top_tenth: 'violet' } }),
  {
    id: ACTIVE_DID_PANEL,
    title: 'What active workspaces did in a week',
    source: 'counts',
    draw: 'did',
    span: 6,
    room: 210,
    counted: true,
    fixedRange: '30d',
    empty: NO_COUNT_YET,
  },
  countedChart('mcp_questions_per_workspace', 'Questions over MCP in a week, per workspace that asks', {
    tones: { median: 'blue', top_tenth: 'violet' },
  }),
];

/** Growth: the library, and the people coming into it. Three of these are Product use's own. */
export const GROWTH_PANELS: readonly PanelSpec[] = [
  productPanel('projects_by_format'),
  countedChart('sign_ups_per_week', 'Sign-ups per week'),
  { ...productPanel('quality_scores'), span: 6 },
  countedChart('time_to_first_value', 'From sign-up to first value, median', {
    height: undefined,
    room: 172,
    tones: { first_import: 'blue', first_score: 'amber' },
  }),
  productPanel('sign_up_steps'),
  productPanel(FREE_PLAN_PANEL),
];

/** A panel of the track record, as it is on Operations. */
function recordPanel(id: string): PanelSpec {
  const spec = RECORD_PANELS.find((panel) => panel.id === id);
  if (!spec) throw new Error(`The track record has no panel ${id}`);
  return spec;
}

/** The system behind it: is it holding up, and what does it cost to run. */
export const SYSTEM_PANELS: readonly PanelSpec[] = [
  recordPanel(RECORD_DAYS_PANEL),
  recordPanel('deploys_per_week'),
  {
    id: 'latency_percentiles',
    title: 'Response time people feel',
    source: 'services',
    draw: 'chart',
    span: 6,
    room: 172,
    only: [
      ['p50', 'Half of requests under'],
      ['p95', '95 in 100 under'],
    ],
    tones: { p50: 'blue', p95: 'emerald' },
    // Its neighbour is on the page only once its answer says that a hosting bill is set, so it is
    // asked for from here.
    needs: [COST_PANEL],
  },
  {
    id: COST_PANEL,
    title: 'Cost to run, per active workspace a month',
    source: 'history',
    draw: 'chart',
    span: 6,
    room: 172,
    min: 0,
    counted: true,
    onlyWith: 'series',
    empty: NO_COUNT_YET,
  },
];

/** The dashboard's sections, in the design's order. */
export const ADOPTION_SECTIONS: readonly SectionSpec[] = [
  {
    id: 'retention',
    title: 'Retention',
    about:
      'who comes back. Active means: did something on at least two different days that week, in the app, over MCP or with an API key',
    panels: RETENTION_PANELS,
  },
  { id: 'depth', title: 'Depth of use', about: 'how much of Apiome a workspace uses', panels: DEPTH_PANELS },
  { id: 'growth', title: 'Growth', about: 'the library, and the people coming into it', panels: GROWTH_PANELS },
  {
    id: 'system',
    title: 'The system behind it',
    about: 'is it holding up, and what does it cost to run',
    figures: TRACK_RECORD_PANEL,
    panels: SYSTEM_PANELS,
  },
];

/** The Adoption dashboard: it opens on 30 days, for its numbers move by the week. */
export const ADOPTION: Dashboard = dashboard(
  {
    id: 'adoption',
    path: '/monitor/adoption',
    name: 'Adoption',
    opensOn: '30d',
    figures: ADOPTION_FIGURES_PANEL,
    sections: ADOPTION_SECTIONS,
  },
  {
    // The last good count and the 90 days' record: the same in every view.
    fixed: { [ADOPTION_FIGURES_PANEL]: '30d', [TRACK_RECORD_PANEL]: '30d' },
    // The seventh figure is the track record's.
    needs: { [ADOPTION_FIGURES_PANEL]: [TRACK_RECORD_PANEL], [TRACK_RECORD_PANEL]: [RECORD_DAYS_PANEL] },
  },
);

// ---------------------------------------------------------------------------------------------
// Key figures
// ---------------------------------------------------------------------------------------------

/** The seven key figures, in the design's order. The last is the track record's. */
export const ADOPTION_FIGURES: readonly { id: string; label: string }[] = [
  { id: 'workspaces', label: 'Workspaces' },
  { id: 'active', label: 'Active this week' },
  { id: 'retained_4_weeks', label: 'Still active after 4 weeks' },
  { id: 'versions_per_project', label: 'Versions per project' },
  { id: 'mcp_questions', label: 'Questions over MCP' },
  { id: 'paid', label: 'On a paid plan' },
  { id: 'time_on_target', label: 'Time on target, 90 days' },
];

/** What the 4-week figure says while there are under four weeks of counts. */
export const NOT_YET = 'Not yet';

/** What the 4-week figure says when no workspace first imported four weeks ago. */
export const NO_NUMBER = 'No number';

/** A row's note, as the monitor API wrote it. */
function noteOf(row: AnswerRow | undefined): string {
  return typeof row?.cells.note === 'string' ? row.cells.note : '';
}

/** The time on target of the last 90 days, with the number of incidents under it. */
function onTarget(record: PanelAnswer | undefined): Pick<KeyFigure, 'value' | 'note'> {
  if (!record) return { value: LOADING, note: '' };
  if (record.status === 'unavailable') return { value: 'Unavailable', note: '' };
  const rows = new Map((record.rows ?? []).map((row) => [row.id, row]));
  const share = numberCell(rows.get('time_on_target'), 'value');
  if (share === null) return { value: NO_READING, note: '' };
  const incidents = numberCell(rows.get('incidents'), 'value');
  const note = incidents === null ? '' : `${wholeNumber(incidents)} ${Math.round(incidents) === 1 ? 'incident' : 'incidents'}`;
  return { value: shareRoundedDown(share), note };
}

/**
 * The seven tiles above the charts.
 *
 * @param answer The `adoption_figures` panel's answer, or `undefined` before it arrives.
 * @param record The `track_record` panel's answer, or `undefined` before it arrives.
 * @returns One tile per figure, always seven. A number the count held back says {@link TOO_FEW} and
 *   one it does not hold {@link NO_COUNT}: neither is ever a zero. **The share still active after
 *   four weeks** has no number while there are under four weeks of counts ({@link NOT_YET}) or no
 *   workspace first imported four weeks ago ({@link NO_NUMBER}); the line under it says which.
 *   With a number, that line has the two counts behind the percentage.
 */
export function adoptionFigures(answer: PanelAnswer | undefined, record: PanelAnswer | undefined): KeyFigure[] {
  const rows = new Map((answer?.rows ?? []).map((row) => [row.id, row]));
  return ADOPTION_FIGURES.map(({ id, label }) => {
    if (id === 'time_on_target') return { id, label, ...onTarget(record) };
    if (!answer) return { id, label, value: LOADING, note: '' };
    if (answer.status === 'unavailable') return { id, label, value: 'Unavailable', note: '' };
    const row = rows.get(id);
    if (row?.too_few) return { id, label, value: TOO_FEW, note: '' };
    const value = numberCell(row, 'value');
    const note = noteOf(row);
    if (value === null) {
      if (id !== 'retained_4_weeks' || !row) return { id, label, value: NO_COUNT, note: '' };
      return { id, label, value: row.cells.without === 'history' ? NOT_YET : NO_NUMBER, note };
    }
    switch (id) {
      case 'retained_4_weeks':
        return { id, label, value: `${Math.round(value)}%`, note };
      case 'versions_per_project':
        return { id, label, value: value.toFixed(1), note };
      case 'mcp_questions':
        return { id, label, value: `${wholeNumber(value)} a week`, note: note.replace(/^a week, /, '') };
      default:
        return { id, label, value: wholeNumber(value), note };
    }
  });
}

// ---------------------------------------------------------------------------------------------
// Retention, by the week of a first import
// ---------------------------------------------------------------------------------------------

/** The weeks after a first import the table has a column for: week 0 to week 7. */
export const COHORT_WEEKS = 8;

/** The most a cell is tinted: the matrix chart's levels. */
const COHORT_LEVELS = 6;

/** One share of the table. */
export interface CohortCell {
  /** The share still active, in percent. */
  share: number;
  /** How many workspaces that is, or `null` when the answer does not say. */
  count: number | null;
  /** How strongly the cell is tinted, 0 to 6. */
  level: number;
  /** The share as it is printed: `62%`. */
  text: string;
}

/** One week's workspaces that first imported. */
export interface CohortRow {
  id: string;
  /** The first day of the week, in UTC: `14 Dec`. */
  weekOf: string;
  /** How many workspaces first imported in it, or `null` when that is held back or missing. */
  workspaces: number | null;
  /** They are too few to be shown: the row has no number at all. */
  tooFew: boolean;
  /** Week 0 to week 7 after the import; `null` for a week that has not come, or without a share. */
  cells: (CohortCell | null)[];
}

const WEEK_OF_FORMAT = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' });

/**
 * The retention table's rows, oldest week first.
 *
 * @param answer The `retention_by_first_import` panel's answer.
 * @returns One row a week. A week nobody first imported in has a zero and no share.
 */
export function cohortRows(answer: PanelAnswer): CohortRow[] {
  return (answer.rows ?? []).map((row) => {
    const at = numberCell(row, 'week_of');
    const tooFew = row.too_few === true;
    const cells = Array.from({ length: COHORT_WEEKS }, (_, week): CohortCell | null => {
      const share = tooFew ? null : numberCell(row, `week_${week}`);
      if (share === null) return null;
      const count = row.counts?.[`week_${week}`];
      return {
        share,
        count: typeof count === 'number' && Number.isFinite(count) ? count : null,
        level: Math.max(0, Math.min(COHORT_LEVELS, Math.round((share / 100) * COHORT_LEVELS))),
        text: `${Math.round(share)}%`,
      };
    });
    return {
      id: row.id,
      weekOf: at === null ? row.id : WEEK_OF_FORMAT.format(at),
      workspaces: tooFew ? null : numberCell(row, 'workspaces'),
      tooFew,
      cells,
    };
  });
}

// ---------------------------------------------------------------------------------------------
// What active workspaces did
// ---------------------------------------------------------------------------------------------

/** What active workspaces did, as the panel draws it. */
export interface ActiveDid {
  /** One row for each thing, in the design's order: its share of the active, and how many it is. */
  rows: CountBar[];
  /** The line under the bars: what the shares are of. */
  note: string;
}

/**
 * What the workspaces active this week did in it.
 *
 * @param answer The `active_workspaces_did` panel's answer.
 * @returns The rows, each `84% · 127`: a share is never shown without its count.
 */
export function activeDid(answer: PanelAnswer): ActiveDid {
  const active = typeof answer.of === 'number' && Number.isFinite(answer.of) ? answer.of : null;
  const rows = (answer.rows ?? []).map((row) => {
    const { count, tooFew } = barCount(row, 'workspaces');
    const share = tooFew ? null : numberCell(row, 'share');
    const name = String(row.cells.action ?? row.id);
    if (count === null) return { id: row.id, name, count, tooFew, share: 0, text: tooFew ? TOO_FEW : NO_COUNT };
    const text = share === null ? wholeNumber(count) : `${Math.round(share)}% · ${wholeNumber(count)}`;
    return { id: row.id, name, count, tooFew, share: Math.max(0, Math.min(100, share ?? 0)), text };
  });
  const counts = 'A workspace counts once for each thing it did.';
  const note =
    active === null
      ? `Too few workspaces were active this week to say what share did each. ${counts}`
      : active === 0
        ? 'No workspace was active this week.'
        : `Share of the ${wholeNumber(active)} ${active === 1 ? 'workspace' : 'workspaces'} active this week, and how many that is. ${counts}`;
  return { rows, note };
}
