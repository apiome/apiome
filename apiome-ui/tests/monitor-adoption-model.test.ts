/**
 * The Adoption dashboard's arithmetic (OPS-1.25, #8200): `src/app/monitor/adoption/adoptionModel.ts`,
 * and what `operationsModel.ts` gained for a second dashboard.
 *
 *   - the dashboard: four sections and their panels in the design's order, 30 days to open on, and
 *     what each panel is asked for with;
 *   - **a copied address opens the same range**, and the range a dashboard opens on is not in it;
 *   - the seven key figures; **with under four weeks of counts the 4-week figure has no number and
 *     says so**;
 *   - **every percentage has its count**, and a group that is too small says "Too few to say";
 *   - the cost panel is on the page only where a hosting bill is set.
 */
import { OPS_FORMAT } from '../src/app/components/ui/opsCharts';
import {
  ADOPTION,
  ADOPTION_FIGURES_PANEL,
  COHORT_WEEKS,
  COST_PANEL,
  NOT_YET,
  NO_NUMBER,
  activeDid,
  adoptionFigures,
  cohortRows,
} from '../src/app/monitor/adoption/adoptionModel';
import {
  NO_COUNT,
  OPERATIONS,
  TOO_FEW,
  chartSeries,
  kitUnit,
  onPage,
  panelQuery,
  panelsToAsk,
  parseView,
  viewSearch,
  type PanelAnswer,
  type PanelSpec,
} from '../src/app/monitor/operations/operationsModel';
import { ANSWERS_END } from './helpers/monitor-answers';
import { ACTIVE, HOSTING_BILL, adoptionAnswers, withoutHostingBill } from './helpers/adoption-answers';

const panel = (id: string): PanelSpec => ADOPTION.panels.find((each) => each.id === id)!;
const tile = (figures: ReturnType<typeof adoptionFigures>, id: string) => figures.find((each) => each.id === id)!;

describe('the dashboard', () => {
  it('has the design’s four sections and their panels, in order', () => {
    expect(ADOPTION.sections.map((section) => [section.id, section.title])).toEqual([
      ['retention', 'Retention'],
      ['depth', 'Depth of use'],
      ['growth', 'Growth'],
      ['system', 'The system behind it'],
    ]);
    expect(ADOPTION.sections.map((section) => section.panels.map((each) => each.title))).toEqual([
      [
        'Still active, by weeks since a first import',
        'Still active after a first import',
        'Workspaces, by when they were last active',
        'Workspaces gained and gone quiet, per week',
      ],
      [
        'Versions imported per week',
        'Versions per project',
        'What active workspaces did in a week',
        'Questions over MCP in a week, per workspace that asks',
      ],
      [
        'Projects in the library, by format',
        'Sign-ups per week',
        'Quality score across all projects',
        'From sign-up to first value, median',
        'From sign-up to first value, last 30 days',
        'Free workspaces, by projects used',
      ],
      ['On target, day by day', 'Deploys per week', 'Response time people feel', 'Cost to run, per active workspace a month'],
    ]);
    expect(new Set(ADOPTION.panels.map((each) => each.id)).size).toBe(ADOPTION.panels.length);
  });

  it('states what active means, beside the heading of Retention', () => {
    expect(ADOPTION.sections[0].about).toContain('Active means: did something on at least two different days that week');
  });

  it('has the track record’s figures over the system behind it', () => {
    expect(ADOPTION.sections[3].figures).toBe('track_record');
  });

  it('has its own address, and opens on 30 days where Operations opens on 6 hours', () => {
    expect([ADOPTION.path, ADOPTION.opensOn]).toEqual(['/monitor/adoption', '30d']);
    expect([OPERATIONS.path, OPERATIONS.opensOn]).toEqual(['/monitor', '6h']);
  });

  it('asks for the last count and the track record over a range of their own, and a chart over the view’s', () => {
    const view = { range: '7d' as const, zoom: null, compare: false };
    for (const name of [ADOPTION_FIGURES_PANEL, 'track_record', 'retention_by_first_import', 'active_workspaces_did']) {
      expect(panelQuery(view, name, ADOPTION)).toEqual({ time: { range: '30d' }, compare: false });
    }
    expect(panelQuery(view, 'workspaces_by_last_active', ADOPTION)).toEqual({ time: { range: '7d' }, compare: false });
    expect(panelQuery({ ...view, compare: true }, 'sign_ups_per_week', ADOPTION).compare).toBe(true);
    // The figures carry no period before on this dashboard.
    expect(ADOPTION.alwaysCompared.has(ADOPTION_FIGURES_PANEL)).toBe(false);
  });

  it('asks for the track record with the figures, and for the cost panel with its neighbour', () => {
    expect(panelsToAsk([ADOPTION_FIGURES_PANEL], ADOPTION)).toEqual(
      expect.arrayContaining([ADOPTION_FIGURES_PANEL, 'track_record', 'timeline', 'collectors', 'database']),
    );
    expect(panelsToAsk(['latency_percentiles'], ADOPTION)).toContain(COST_PANEL);
    expect(panelsToAsk(['sign_up_steps'], ADOPTION)).toContain('free_plan_use');
    // Operations' own figures are not this dashboard's.
    expect(panelsToAsk([ADOPTION_FIGURES_PANEL], ADOPTION)).not.toContain('alerts_firing');
  });

  it('counts the track record out when it asks whether the metrics database is down', () => {
    expect(ADOPTION.metricsPanels).toEqual(expect.arrayContaining([ADOPTION_FIGURES_PANEL, 'sign_ups_per_week', 'latency_percentiles']));
    expect(ADOPTION.metricsPanels).not.toContain('days_on_target');
    expect(ADOPTION.metricsPanels).not.toContain('deploys_per_week');
  });
});

describe('the address', () => {
  it('opens each dashboard on its own range, and leaves that range out', () => {
    expect(parseView(new URLSearchParams(''), ANSWERS_END, ADOPTION.opensOn).range).toBe('30d');
    expect(parseView(new URLSearchParams(''), ANSWERS_END).range).toBe('6h');
    expect(viewSearch({ range: '30d', zoom: null, compare: false }, ADOPTION.opensOn)).toBe('');
    expect(viewSearch({ range: '6h', zoom: null, compare: false }, ADOPTION.opensOn)).toBe('?range=6h');
    expect(viewSearch({ range: '30d', zoom: null, compare: false })).toBe('?range=30d');
  });

  it('opens the same range, zoom and comparison a copied address held', () => {
    const view = { range: '7d' as const, zoom: [ANSWERS_END - 3 * 86_400_000, ANSWERS_END - 86_400_000] as const, compare: true };
    const search = viewSearch(view, ADOPTION.opensOn);
    expect(parseView(new URLSearchParams(search), ANSWERS_END, ADOPTION.opensOn)).toEqual(view);
  });
});

describe('the key figures', () => {
  const answers = adoptionAnswers();

  it('are the design’s seven, each with what it is of', () => {
    const figures = adoptionFigures(answers.adoption_figures, answers.track_record);
    expect(figures.map((each) => [each.label, each.value, each.note])).toEqual([
      ['Workspaces', '258', '31 more than 30 days ago'],
      ['Active this week', '151', '59% of all workspaces'],
      ['Still active after 4 weeks', '41%', '16 of the 39 workspaces that first imported 4 weeks ago'],
      ['Versions per project', '6.8', 'half have 4 or more'],
      ['Questions over MCP', '23 a week', 'in each of the 57 workspaces that ask'],
      ['On a paid plan', '35', '14% of workspaces'],
      ['Time on target, 90 days', '99.89%', '3 incidents'],
    ]);
  });

  it('with under four weeks of counts the 4-week figure says so and shows no number', () => {
    const figures: PanelAnswer = JSON.parse(JSON.stringify(answers.adoption_figures));
    const row = figures.rows!.find((each) => each.id === 'retained_4_weeks')!;
    row.cells = { ...row.cells, value: null, note: 'under four weeks of counts so far', without: 'history' };
    const shown = tile(adoptionFigures(figures, answers.track_record), 'retained_4_weeks');
    expect(shown).toMatchObject({ value: NOT_YET, note: 'under four weeks of counts so far' });
    expect(`${shown.value} ${shown.note}`).not.toMatch(/\d+\s*%/);
  });

  it('says so when no workspace first imported four weeks ago', () => {
    const figures: PanelAnswer = JSON.parse(JSON.stringify(answers.adoption_figures));
    const row = figures.rows!.find((each) => each.id === 'retained_4_weeks')!;
    row.cells = { ...row.cells, value: null, note: 'no workspace first imported 4 weeks ago', without: 'group' };
    expect(tile(adoptionFigures(figures, answers.track_record), 'retained_4_weeks')).toMatchObject({
      value: NO_NUMBER,
      note: 'no workspace first imported 4 weeks ago',
    });
  });

  it('says too few to say, and never a zero, for a number the count held back or does not hold', () => {
    const figures: PanelAnswer = JSON.parse(JSON.stringify(answers.adoption_figures));
    const rows = figures.rows!;
    Object.assign(rows.find((each) => each.id === 'active')!, { too_few: true, cells: { value: null, note: null } });
    Object.assign(rows.find((each) => each.id === 'retained_4_weeks')!, { too_few: true, cells: { value: null, note: null } });
    figures.rows = rows.filter((each) => each.id !== 'paid');
    const shown = adoptionFigures(figures, answers.track_record);
    expect(tile(shown, 'active')).toMatchObject({ value: TOO_FEW, note: '' });
    expect(tile(shown, 'retained_4_weeks')).toMatchObject({ value: TOO_FEW, note: '' });
    expect(tile(shown, 'paid')).toMatchObject({ value: NO_COUNT, note: '' });
  });

  it('are always seven: loading, unavailable, and without a count', () => {
    expect(adoptionFigures(undefined, undefined).map((each) => each.value)).toEqual(Array(7).fill('Loading…'));
    const down: PanelAnswer = { panel: 'x', kind: 'table', status: 'unavailable' };
    expect(adoptionFigures(down, down).map((each) => each.value)).toEqual(Array(7).fill('Unavailable'));
    const none: PanelAnswer = { panel: ADOPTION_FIGURES_PANEL, kind: 'table', status: 'no_data', rows: [] };
    const record: PanelAnswer = { panel: 'track_record', kind: 'table', status: 'no_data', rows: [] };
    expect(adoptionFigures(none, record).map((each) => each.value)).toEqual([...Array(6).fill(NO_COUNT), 'No reading']);
  });
});

describe('retention by the week of a first import', () => {
  const answers = adoptionAnswers();

  it('has a row a week, oldest first, and every share with the number of workspaces it is', () => {
    const rows = cohortRows(answers.retention_by_first_import);
    expect(rows.map((row) => row.weekOf)).toEqual(['29 Oct', '5 Nov', '12 Nov', '19 Nov', '26 Nov', '3 Dec', '10 Dec', '17 Dec']);
    expect(rows.map((row) => row.workspaces)).toEqual([22, 31, 27, 39, 33, 41, 34, 38]);
    const fourWeeksAgo = rows[3];
    expect(fourWeeksAgo.cells[4]).toMatchObject({ text: '41%', count: 16 });
    for (const row of rows) {
      expect(row.cells).toHaveLength(COHORT_WEEKS);
      for (const cell of row.cells) {
        if (cell) expect(cell.count).not.toBeNull();
      }
    }
  });

  it('has no cell for a week that has not come', () => {
    const rows = cohortRows(answers.retention_by_first_import);
    expect(rows[7].cells.map((cell) => cell !== null)).toEqual([true, false, false, false, false, false, false, false]);
    expect(rows[0].cells.every((cell) => cell !== null)).toBe(true);
  });

  it('tints a cell by how many stayed, and week 0 is the share active in the week of the import', () => {
    const [first, second] = cohortRows(answers.retention_by_first_import)[0].cells;
    expect(first!.share).toBeLessThan(100);
    expect(first!.level).toBeGreaterThan(second!.level);
    expect(second!.level).toBeGreaterThanOrEqual(1);
  });

  it('has no number at all for a week whose workspaces are too few', () => {
    const held: PanelAnswer = JSON.parse(JSON.stringify(answers.retention_by_first_import));
    held.rows![2] = { id: '5', too_few: true, cells: { week_of: held.rows![2].cells.week_of, workspaces: null } };
    const row = cohortRows(held)[2];
    expect(row).toMatchObject({ tooFew: true, workspaces: null });
    expect(row.cells.every((cell) => cell === null)).toBe(true);
  });

  it('has a zero and no share for a week nobody first imported in', () => {
    const empty: PanelAnswer = JSON.parse(JSON.stringify(answers.retention_by_first_import));
    empty.rows![7] = { id: '0', cells: { week_of: empty.rows![7].cells.week_of, workspaces: 0, week_0: null }, counts: { week_0: null } };
    expect(cohortRows(empty)[7]).toMatchObject({ workspaces: 0, tooFew: false, cells: Array(COHORT_WEEKS).fill(null) });
  });
});

describe('what active workspaces did', () => {
  const answers = adoptionAnswers();

  it('has each share with its count, and says what the shares are of', () => {
    const did = activeDid(answers.active_workspaces_did);
    expect(did.rows.map((row) => [row.name, row.text])).toEqual([
      ['Imported a version', '84% · 127'],
      ['Looked at a quality score', '71% · 107'],
      ['Browsed the library', '63% · 95'],
      ['Asked a question over MCP', '38% · 57'],
      ['Exported', '29% · 44'],
      ['Ran a mock', '17% · 26'],
      ['Ran a contract test', '9% · 14'],
    ]);
    expect(did.rows[0].share).toBeCloseTo(84.1, 1);
    expect(did.note).toBe(
      `Share of the ${ACTIVE.week} workspaces active this week, and how many that is. A workspace counts once for each thing it did.`,
    );
  });

  it('says too few to say, without a bar, where a group is too small', () => {
    const held: PanelAnswer = JSON.parse(JSON.stringify(answers.active_workspaces_did));
    held.of = null;
    held.rows = held.rows!.map((row) => ({ ...row, too_few: true, cells: { ...row.cells, workspaces: null, share: null } }));
    const did = activeDid(held);
    expect(did.rows.every((row) => row.text === TOO_FEW && row.share === 0 && row.count === null)).toBe(true);
    expect(did.note).toContain('Too few workspaces were active this week');
  });
});

describe('the charts', () => {
  const answers = adoptionAnswers();

  it('name the counts behind the last share in the legend', () => {
    const series = chartSeries(panel('retention_after_first_import'), answers.retention_after_first_import);
    expect(series.map((each) => each.name)).toEqual(['1 week later: 21 of 34', '4 weeks later: 16 of 39', '8 weeks later: 11 of 32']);
  });

  it('say so in the legend when a line is too few to say', () => {
    const series = chartSeries(panel('workspaces_gained_and_quiet'), answers.workspaces_gained_and_quiet);
    expect(series.map((each) => each.name)).toEqual(['New', 'Came back (too few to say)', 'Went quiet']);
  });

  it('draw the response time people feel as two lines, in the design’s words', () => {
    const series = chartSeries(panel('latency_percentiles'), answers.latency_percentiles);
    expect(series.map((each) => [each.id, each.name])).toEqual([
      ['p50', 'Half of requests under'],
      ['p95', '95 in 100 under'],
    ]);
  });

  it('write the cost to run in dollars', () => {
    expect(kitUnit(answers[COST_PANEL].unit)).toBe('usd');
    expect(OPS_FORMAT.usd(HOSTING_BILL / (ACTIVE.week + ACTIVE.fourWeeks))).toBe('$0.93');
    expect(OPS_FORMAT.usd(1234.5)).toBe('$1,235');
  });
});

describe('the cost panel', () => {
  it('is on the page only where a hosting bill is set', () => {
    const answers = adoptionAnswers();
    expect(onPage(panel(COST_PANEL), answers[COST_PANEL])).toBe(true);
    // Not before its answer says so.
    expect(onPage(panel(COST_PANEL), undefined)).toBe(false);
    withoutHostingBill(answers);
    expect(onPage(panel(COST_PANEL), answers[COST_PANEL])).toBe(false);
    expect(onPage(panel('sign_ups_per_week'), undefined)).toBe(true);
  });
});
