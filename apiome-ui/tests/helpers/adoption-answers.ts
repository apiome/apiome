/**
 * Answers of the monitor API for the Adoption dashboard's tests (OPS-1.25, #8200): 30 days on one
 * grid, in the numbers of the design (`docs/mockups/ops-dashboard/index.html`) and of the Product
 * use answers beside them: 258 workspaces, of which 151 were active this week. Counted at 11:37.
 *
 * Every share has its counts: the share is the count divided by its group, never a number of its
 * own.
 */
import type { PanelAnswer } from '../../src/app/monitor/operations/operationsModel';
import { ANSWERS_END, COUNTED_AT, monitorAnswers, type AnswerShape } from './monitor-answers';

const HOUR = 3_600_000;
const DAY = 24 * HOUR;
/** 121 times six hours apart: the 30 days that end at {@link ANSWERS_END}. */
export const ADOPTION_TIMES = Array.from({ length: 121 }, (_, i) => ANSWERS_END - (120 - i) * 6 * HOUR);

/** The panels of the Adoption dashboard that are counted once an hour. */
export const ADOPTION_COUNTED_PANELS = [
  'adoption_figures',
  'retention_by_first_import',
  'retention_after_first_import',
  'workspaces_by_last_active',
  'workspaces_gained_and_quiet',
  'versions_imported_per_week',
  'versions_per_project',
  'active_workspaces_did',
  'mcp_questions_per_workspace',
  'sign_ups_per_week',
  'time_to_first_value',
  'cost_per_active_workspace',
];

const count = { counted_at: COUNTED_AT, old: false };
const head = (panel: string, kind: string, unit = 'n') => ({
  panel,
  kind,
  status: 'ok' as const,
  unit,
  start: ADOPTION_TIMES[0],
  end: ANSWERS_END,
  step: 6 * HOUR,
});

/** How far back a time is, 1 at the start of the 30 days and 0 at their end. */
const back = (i: number) => (120 - i) / 120;
/** A slow wave, the same on every run. */
const slow = (i: number, seed: number) => Math.sin(i * 0.21 + seed) + 0.5 * Math.sin(i * 0.083 + seed * 2);

/** A line that was `drift` lower (or higher) 30 days ago and ends at `now`. */
function line(now: number, drift: number, wobble: number, seed: number, digits = 1): number[] {
  const scale = 10 ** digits;
  return ADOPTION_TIMES.map((_, i) =>
    i === 120 ? now : Math.round((now - back(i) * drift + wobble * slow(i, seed)) * scale) / scale,
  );
}

type Line = [id: string, name: string, values: (number | null)[], more?: Record<string, unknown>];

/** A `series` panel of hourly counts: each series with its last count, or `too_few`. */
function counted(panel: string, lines: Line[], more: Partial<PanelAnswer> = {}): PanelAnswer {
  return {
    ...head(panel, 'series', more.unit ?? 'n'),
    ...count,
    chart: 'line',
    times: ADOPTION_TIMES,
    series: lines.map(([id, name, values, extra]) => ({
      id,
      name,
      values,
      previous: values.map((value) => (value === null ? null : Math.round(value * 94) / 100)),
      ...(extra ?? { latest: values[values.length - 1] }),
    })),
    ...more,
  } as PanelAnswer;
}

/** Workspaces that first imported in each of the last nine weeks, by how many weeks ago. */
const FIRST_IMPORTED: Readonly<Record<number, number>> = { 8: 32, 7: 22, 6: 31, 5: 27, 4: 39, 3: 33, 2: 41, 1: 34, 0: 38 };
/** The share still active in each week after, as the design has it; week 0 is the week of the import. */
const STAYED = [92, 62, 51, 45, 41, 38, 36, 34, 34];

/** How many of a week's workspaces were active `after` weeks later. */
function stayed(cohort: number, after: number): number {
  // Each week's own a little off the design's share, but for its newest week: the figures are those.
  const nudge = after === 0 || after === cohort ? 0 : ((cohort * 7 + after * 3) % 5) - 2;
  return Math.round((FIRST_IMPORTED[cohort] * (STAYED[after] + nudge)) / 100);
}

/** The first midnight of the week `cohort` weeks before the one that ended at the last midnight. */
function weekOf(cohort: number): number {
  const midnight = COUNTED_AT - (COUNTED_AT % DAY);
  return midnight - 7 * DAY * (cohort + 1);
}

/** What the design's active workspaces did, in percent of the 151. */
const DID: [id: string, name: string, share: number][] = [
  ['import', 'Imported a version', 84],
  ['quality_score', 'Looked at a quality score', 71],
  ['library', 'Browsed the library', 63],
  ['mcp_question', 'Asked a question over MCP', 38],
  ['export', 'Exported', 29],
  ['mock', 'Ran a mock', 17],
  ['contract_test', 'Ran a contract test', 9],
];

/** Workspaces active this week, and in the three weeks before it but not this one. */
export const ACTIVE = { week: 151, fourWeeks: 63, longer: 44 };
/** The hosting bill the cost panel divides, in US dollars a month. */
export const HOSTING_BILL = 199;

/** The share of `of` that `part` is, in percent. */
const share = (part: number, of: number) => (part / of) * 100;

/**
 * Every panel the Adoption dashboard asks for, answered.
 *
 * @param drawn How the Operations answers it shares are drawn (default `square`).
 * @returns The answers by panel name: those of Operations, and over them the dashboard's own.
 */
export function adoptionAnswers(drawn: AnswerShape = 'square'): Record<string, PanelAnswer> {
  const base = monitorAnswers(drawn);
  const retained = (after: number): Line => {
    const [group, still] = [FIRST_IMPORTED[after], stayed(after, after)];
    const now = share(still, group);
    const values = ADOPTION_TIMES.map((_, i) => (i === 120 ? now : Math.round((now - back(i) * 3 + 1.2 * slow(i, after)) * 10) / 10));
    return [String(after), `${after} week${after > 1 ? 's' : ''} later`, values, { latest: now, count: still, of: group }];
  };
  const inFourWeeks = ACTIVE.week + ACTIVE.fourWeeks;
  const answers: PanelAnswer[] = [
    {
      ...head('adoption_figures', 'table'),
      ...count,
      columns: [],
      rows: [
        { id: 'workspaces', unit: 'n', cells: { figure: 'Workspaces', value: 258, note: '31 more than 30 days ago' } },
        { id: 'active', unit: 'n', cells: { figure: 'Active this week', value: ACTIVE.week, note: '59% of all workspaces' } },
        {
          id: 'retained_4_weeks',
          unit: 'pct',
          cells: {
            figure: 'Still active after 4 weeks',
            value: share(stayed(4, 4), FIRST_IMPORTED[4]),
            note: `${stayed(4, 4)} of the ${FIRST_IMPORTED[4]} workspaces that first imported 4 weeks ago`,
          },
        },
        { id: 'versions_per_project', unit: 'n', cells: { figure: 'Versions per project', value: 6.8, note: 'half have 4 or more' } },
        {
          id: 'mcp_questions',
          unit: 'n',
          cells: { figure: 'Questions over MCP', value: 23, note: 'a week, in each of the 57 workspaces that ask' },
        },
        { id: 'paid', unit: 'n', cells: { figure: 'On a paid plan', value: 35, note: '14% of workspaces' } },
        { id: 'left_out', unit: 'n', cells: { figure: 'Workspaces left out', value: 2, note: 'the owner’s own, in no count' } },
      ],
    },
    {
      ...head('retention_by_first_import', 'table'),
      ...count,
      columns: [],
      rows: [7, 6, 5, 4, 3, 2, 1, 0].map((cohort) => {
        const cells: Record<string, number> = { week_of: weekOf(cohort), workspaces: FIRST_IMPORTED[cohort] };
        const counts: Record<string, number> = {};
        for (let after = 0; after <= cohort; after++) {
          counts[`week_${after}`] = stayed(cohort, after);
          cells[`week_${after}`] = share(stayed(cohort, after), FIRST_IMPORTED[cohort]);
        }
        return { id: String(cohort), cells, counts };
      }),
    },
    counted('retention_after_first_import', [retained(1), retained(4), retained(8)], { unit: 'pct' }),
    counted(
      'workspaces_by_last_active',
      [
        ['week', 'This week', line(ACTIVE.week, 18, 3, 1, 0)],
        ['four_weeks', 'In the last 4 weeks', line(ACTIVE.fourWeeks, 2, 1, 2, 0)],
        ['longer', 'Quiet for longer', line(ACTIVE.longer, 11, 0, 3, 0)],
      ],
      { chart: 'stack' },
    ),
    counted('workspaces_gained_and_quiet', [
      ['new', 'New', line(14, 2, 2, 4, 0)],
      // Too few came back to say how many: a gap, and the legend says why.
      ['came_back', 'Came back', ADOPTION_TIMES.map(() => null), { too_few: true }],
      ['went_quiet', 'Went quiet', line(11, -1, 1.5, 5, 0)],
    ]),
    counted(
      'versions_imported_per_week',
      [
        ['later', 'A later version of a project', line(420, 63, 24, 6, 0)],
        ['first', 'The first version of a project', line(96, 10, 8, 7, 0)],
      ],
      { chart: 'stack' },
    ),
    counted('versions_per_project', [
      ['median', 'Median', line(4, 0, 0, 8, 0)],
      ['top_tenth', 'Top tenth', line(19, 2, 0.3, 9)],
    ]),
    {
      ...head('active_workspaces_did', 'table'),
      ...count,
      columns: [],
      of: ACTIVE.week,
      rows: DID.map(([id, action, percent]) => {
        const workspaces = Math.round((ACTIVE.week * percent) / 100);
        return { id, cells: { action, workspaces, share: share(workspaces, ACTIVE.week) } };
      }),
    },
    counted('mcp_questions_per_workspace', [
      ['median', 'Median', line(23, 4, 1, 10, 0)],
      ['top_tenth', 'Top tenth', line(140, 20, 6, 11, 0)],
    ]),
    counted('sign_ups_per_week', [['signed_up', 'Signed up', line(74, 9, 6, 12, 0)]]),
    counted(
      'time_to_first_value',
      [
        ['first_import', 'To a first import', line(540, -180, 30, 13, 0)],
        ['first_score', 'To a first quality score', line(690, -210, 30, 14, 0)],
      ],
      { unit: 's' },
    ),
    counted(
      'projects_by_format',
      (base.projects_by_format.series ?? []).map((each, i): Line => [
        each.id,
        each.name,
        line(each.latest ?? 0, (each.latest ?? 0) * 0.08, (each.latest ?? 0) * 0.004, 15 + i, 0),
      ]),
      { chart: 'stack' },
    ),
    counted('quality_scores', [
      ['median', 'Median', line(81.3, 1.4, 0.3, 24)],
      ['lowest_tenth', 'Lowest tenth', line(58, 3, 0.6, 25, 0)],
    ]),
    {
      ...head('latency_percentiles', 'series', 'ms'),
      chart: 'line',
      times: ADOPTION_TIMES,
      series: (
        [
          ['p50', 'p50', line(42, 3, 2, 26, 0)],
          ['p95', 'p95', line(184, 22, 12, 27, 0)],
          ['p99', 'p99', line(420, 60, 40, 28, 0)],
        ] as Line[]
      ).map(([id, name, values]) => ({ id, name, values: values as number[], previous: values.map((v) => (v ?? 0) * 0.95) })),
    },
    counted(
      'cost_per_active_workspace',
      [
        [
          'per_workspace',
          'Hosting bill ÷ workspaces active in the last 4 weeks',
          line(HOSTING_BILL / inFourWeeks, -0.12, 0.01, 29, 2),
          { latest: HOSTING_BILL / inFourWeeks, of: inFourWeeks },
        ],
      ],
      { unit: 'usd' },
    ),
  ];
  return { ...base, ...Object.fromEntries(answers.map((answer) => [answer.panel, answer])) };
}

/**
 * No hosting bill is set: the cost panel's answer has no series, and is not to be drawn.
 *
 * @param answers The answers to change (as {@link adoptionAnswers} made them).
 */
export function withoutHostingBill(answers: Record<string, PanelAnswer>): void {
  answers.cost_per_active_workspace = { ...answers.cost_per_active_workspace, series: [] };
}
