/**
 * Cost of watching (OPS-1.22, #8195): `src/app/monitor/operations/costModel.ts`, and the sources the
 * panels of both dashboards name.
 *
 *   - **every panel names a source**, and every source is one of the table's;
 *   - **the table's counts are worked out from the page's own panels**: add a panel and its source's
 *     count goes up, with nothing typed in;
 *   - the numbers kept and how often a source is read are the monitor API's, and a count it did not
 *     answer is never a zero;
 *   - the figures beside their budgets, and a budget that is off;
 *   - **the page says how many panels it drew** and how long that took.
 */
import { NO_READING } from '../src/app/components/ui/opsCharts';
import { ADOPTION } from '../src/app/monitor/adoption/adoptionModel';
import {
  COST_FIGURES,
  againstBudget,
  costFigures,
  drawLog,
  pageFigure,
  panelCount,
  panelsBySource,
  sourceRows,
} from '../src/app/monitor/operations/costModel';
import {
  COST_PANELS,
  LOADING,
  NUMBER_SOURCES_PANEL,
  OPERATIONS,
  OPERATIONS_SECTIONS,
  SOURCES,
  WATCHING_COST_PANEL,
  dashboard,
  panelQuery,
  sourceOf,
  type PanelAnswer,
  type PanelSpec,
} from '../src/app/monitor/operations/operationsModel';
import { monitorAnswers } from './helpers/monitor-answers';

const BOTH = [OPERATIONS, ADOPTION];
const answers = monitorAnswers();

describe('the sources the panels name', () => {
  it('every panel of both dashboards names one of the sources', () => {
    const known = new Set(SOURCES.map((source) => source.id));
    for (const panel of [...OPERATIONS.panels, ...ADOPTION.panels]) {
      expect([panel.id, known.has(panel.source)]).toEqual([panel.id, true]);
    }
    expect(known.size).toBe(SOURCES.length);
  });

  it('a source has a name for the header and a sentence on what it is', () => {
    expect(sourceOf('postgres')).toMatchObject({ name: 'PostgreSQL views' });
    for (const source of SOURCES) {
      expect(source.name.length).toBeGreaterThan(0);
      expect(source.what.length).toBeGreaterThan(0);
      expect(source.adds.length).toBeGreaterThan(0);
    }
  });

  it('a panel names where its numbers really come from', () => {
    const of = (id: string) => [...OPERATIONS.panels, ...ADOPTION.panels].find((panel) => panel.id === id)?.source;
    expect(of('latency_percentiles')).toBe('services');
    expect(of('top_statements')).toBe('statements');
    expect(of('cache_hit_ratio')).toBe('postgres');
    expect(of('container_memory')).toBe('containers');
    expect(of('disk_used')).toBe('machine');
    expect(of('certificates')).toBe('proxy');
    expect(of('outside_reachable')).toBe('probe');
    expect(of('browser_page_load')).toBe('browser');
    expect(of('retention_after_first_import')).toBe('counts');
    expect(of('error_budget')).toBe('history');
    expect(of('history_on_disk')).toBe('self');
  });
});

describe('the Cost of watching section', () => {
  it('is the last section of Operations, with the design’s words', () => {
    const last = OPERATIONS_SECTIONS[OPERATIONS_SECTIONS.length - 1];
    expect([last.id, last.title, last.about, last.figures]).toEqual([
      'cost',
      'Cost of watching',
      'budgets for the metrics database, and this page timing itself',
      WATCHING_COST_PANEL,
    ]);
    expect(last.panels.map((panel) => [panel.title, panel.span])).toEqual([
      ['Where every number comes from', 12],
      ['Metrics database processor, % of one core', 4],
      ['Metrics database memory', 4],
      ['History on disk', 4],
    ]);
    expect(ADOPTION.sections.some((section) => section.id === 'cost')).toBe(false);
  });

  it('asks for what is kept now in every view, and for the charts over the view', () => {
    const zoomed = { range: '30d', zoom: [1, 2], compare: true } as const;
    expect(panelQuery(zoomed, WATCHING_COST_PANEL)).toEqual({ time: { range: '30d' }, compare: false });
    expect(panelQuery(zoomed, NUMBER_SOURCES_PANEL)).toEqual({ time: { range: '30d' }, compare: false });
    expect(panelQuery({ range: '7d', zoom: null, compare: false }, 'history_on_disk').time).toEqual({ range: '7d' });
  });

  it('holds no budget of its own: the line is the answer’s', () => {
    for (const panel of COST_PANELS) expect(panel).not.toHaveProperty('limit');
  });
});

describe('the table of sources', () => {
  it('counts the panels of each source from the dashboards’ own panels', () => {
    const counts = panelsBySource(BOTH);
    const all = [...OPERATIONS.panels, ...ADOPTION.panels];
    for (const source of SOURCES) {
      expect([source.id, counts.get(source.id) ?? 0]).toEqual([
        source.id,
        all.filter((panel) => panel.source === source.id).length,
      ]);
    }
    expect([...counts.values()].reduce((sum, count) => sum + count, 0)).toBe(all.length);
    expect(panelCount(BOTH)).toBe(all.length);
  });

  it('a panel added to a dashboard is counted, with nothing typed in', () => {
    const added: PanelSpec = { id: 'another', title: 'Another', source: 'probe', draw: 'chart', span: 4, room: 150 };
    const more = dashboard({
      id: 'more',
      path: '/monitor/more',
      name: 'More',
      opensOn: '6h',
      figures: 'key_figures',
      sections: [{ id: 'one', title: 'One', about: '', panels: [added] }],
    });
    const before = panelsBySource(BOTH).get('probe') ?? 0;
    expect(panelsBySource([...BOTH, more]).get('probe')).toBe(before + 1);
    const row = (dashboards: typeof BOTH) => sourceRows(dashboards, undefined).find((each) => each.id === 'probe');
    expect(row([...BOTH, more])?.panels).toBe((row(BOTH)?.panels ?? 0) + 1);
    expect(panelCount([...BOTH, more])).toBe(panelCount(BOTH) + 1);
  });

  it('has one row per source in the design’s order, with what the monitor API counted', () => {
    const rows = sourceRows(BOTH, answers[NUMBER_SOURCES_PANEL]);
    expect(rows.map((row) => row.id)).toEqual(SOURCES.map((source) => source.id));
    const by = new Map(rows.map((row) => [row.id, row]));
    expect(by.get('services')).toMatchObject({ name: 'App counters', numbers: '412', every: '15 s' });
    expect(by.get('postgres')).toMatchObject({ numbers: '96', every: '30 s' });
    expect(by.get('counts')).toMatchObject({ numbers: '58', every: '60 min' });
    expect(by.get('self')).toMatchObject({ name: 'Metrics database', numbers: '952', every: '15 s' });
    // Not read on a clock, and nothing collected at all.
    expect(by.get('browser')).toMatchObject({ numbers: '5', every: 'each page view' });
    expect(by.get('history')).toMatchObject({ numbers: 'none', every: 'never' });
  });

  it('a count the monitor API did not answer is no reading, never a zero', () => {
    for (const answer of [undefined, { panel: NUMBER_SOURCES_PANEL, kind: 'table', status: 'unavailable' } as PanelAnswer]) {
      const rows = sourceRows(BOTH, answer);
      expect(rows.find((row) => row.id === 'containers')).toMatchObject({ numbers: NO_READING, every: NO_READING });
      expect(rows.find((row) => row.id === 'history')?.numbers).toBe('none');
      expect(rows.find((row) => row.id === 'containers')?.panels).toBeGreaterThan(0);
    }
  });
});

describe('the figures', () => {
  it('are six, each reading beside its budget', () => {
    const figures = costFigures(answers[WATCHING_COST_PANEL], 91);
    expect(figures.map((figure) => figure.label)).toEqual(COST_FIGURES.map((figure) => figure.label));
    expect(figures.map((figure) => [figure.value, figure.note])).toEqual([
      ['1,840', 'for 91 panels on both dashboards'],
      ['7,205', 'written by the metrics database'],
      ['60 days', 'a setting; comparing 30 days with the 30 before needs 60'],
      ['410 MB', 'budget 2.0 GB'],
      ['0.62%', 'of one core; budget 2%'],
      ['141 MB', 'budget 256 MB'],
    ]);
  });

  it('say when a reading is over its budget, and when no budget is set', () => {
    expect(againstBudget(300, 256, 'mb')).toBe('over its budget of 256 MB');
    expect(againstBudget(256, 256, 'mb')).toBe('budget 256 MB');
    expect(againstBudget(null, 2, 'pct')).toBe('budget 2%');
    expect(againstBudget(1, null, 'pct')).toBe('no budget set');
  });

  it('are words, never zeros, before the answer and without a reading', () => {
    expect(costFigures(undefined, 91).every((figure) => figure.value === LOADING)).toBe(true);
    const unavailable = { panel: WATCHING_COST_PANEL, kind: 'table', status: 'unavailable' } as PanelAnswer;
    expect(costFigures(unavailable, 91).every((figure) => figure.value === 'Unavailable')).toBe(true);
    const empty: PanelAnswer = {
      panel: WATCHING_COST_PANEL,
      kind: 'table',
      status: 'no_data',
      rows: [{ id: 'metrics_database_memory', unit: 'mb', cells: { value: null, budget: 256 } }],
    };
    const memory = costFigures(empty, 91).find((figure) => figure.id === 'metrics_database_memory');
    expect(memory).toMatchObject({ value: NO_READING, note: 'budget 256 MB' });
  });
});

describe('the page timing itself', () => {
  it('adds up what each panel’s drawing took, and replaces the time of one drawn again', () => {
    const log = drawLog();
    expect(log.totals()).toEqual({ panels: 0, ms: 0 });
    log.record('error_rate', 4);
    log.record('service_health', 6.5);
    expect(log.totals()).toEqual({ panels: 2, ms: 10.5 });
    log.record('error_rate', 1);
    expect(log.totals()).toEqual({ panels: 2, ms: 7.5 });
    log.record('broken', Number.NaN);
    expect(log.totals().panels).toBe(2);
  });

  it('tells whoever listens, and keeps the same totals until something changes', () => {
    const log = drawLog();
    const heard = jest.fn();
    const stop = log.subscribe(heard);
    const before = log.totals();
    expect(log.totals()).toBe(before);
    log.record('error_rate', 2);
    expect(heard).toHaveBeenCalledTimes(1);
    expect(log.totals()).not.toBe(before);
    stop();
    log.record('error_rate', 3);
    expect(heard).toHaveBeenCalledTimes(1);
  });

  it('says how many of the page’s panels were drawn, and whether the rest wait', () => {
    expect(pageFigure({ panels: 0, ms: 0 }, 67)).toMatchObject({ value: '0 of 67 panels', note: 'none drawn yet' });
    expect(pageFigure({ panels: 9, ms: 7.46 }, 67)).toMatchObject({
      label: 'This page',
      value: '9 of 67 panels',
      note: 'drawn in 7.5 ms; the rest wait off screen',
    });
    expect(pageFigure({ panels: 67, ms: 212.4 }, 67).note).toBe('drawn in 212 ms, as each came into view');
    expect(pageFigure({ panels: 3, ms: 0 }, 67).note).toBe('drawn in under 0.1 ms; the rest wait off screen');
  });
});
