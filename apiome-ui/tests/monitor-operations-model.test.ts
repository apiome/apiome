/**
 * The Operations page's arithmetic (OPS-1.8, #8179): `src/app/monitor/operations/operationsModel.ts`.
 *
 * What a reader cannot check by eye: which view an address opens, what is asked for and how often,
 * the key figures against the period before, and when the page says that the metrics database is
 * down or that a service is not being collected.
 */
import {
  DATABASE_CHECK_MS,
  OPERATIONS_RANGES,
  ALWAYS_COMPARED,
  DEFAULT_RANGE,
  KEY_FIGURES,
  OPERATIONS_SECTIONS,
  SECTION_PANELS,
  TRAFFIC_PANELS,
  againstPrevious,
  alignedSeries,
  answerableZoom,
  axisStart,
  chartSeries,
  databaseState,
  eventMarks,
  healthRows,
  isPanelAnswer,
  keyFigures,
  kitUnit,
  listInWords,
  matrixCounts,
  metricsDatabaseDown,
  noWorkerSince,
  panelsToAsk,
  parseView,
  rangeMs,
  refreshEvery,
  routeRows,
  servicesNotCollected,
  sparkPath,
  viewQuery,
  viewSearch,
  type PanelAnswer,
} from '../src/app/monitor/operations/operationsModel';
import { ANSWERS_END, ANSWER_TIMES, databaseRow, monitorAnswers } from './helpers/monitor-answers';

const NOW = ANSWERS_END;
const HOUR = 3_600_000;

describe('the address', () => {
  it('opens six hours, no zoom and no comparison when it names nothing', () => {
    expect(parseView(new URLSearchParams(''), NOW)).toEqual({ range: '6h', zoom: null, compare: false });
    expect(DEFAULT_RANGE).toBe('6h');
    expect(viewSearch({ range: '6h', zoom: null, compare: false })).toBe('');
  });

  it('opens the same range, zoom and comparison it was copied with', () => {
    const view = { range: '24h', zoom: [NOW - 3 * HOUR, NOW - 2 * HOUR], compare: true } as const;
    const search = viewSearch(view);
    expect(search).toBe(`?range=24h&from=${NOW - 3 * HOUR}&to=${NOW - 2 * HOUR}&compare=1`);
    expect(parseView(new URLSearchParams(search), NOW)).toEqual(view);
    // Next hands a page its query as an object; that opens the same view.
    expect(parseView({ range: '24h', from: String(NOW - 3 * HOUR), to: [String(NOW - 2 * HOUR)], compare: '1' }, NOW)).toEqual(view);
  });

  it('leaves out a part that makes no sense rather than refusing the address', () => {
    expect(parseView(new URLSearchParams('range=90d&from=abc&to=5&compare=yes'), NOW)).toEqual({
      range: '6h',
      zoom: null,
      compare: false,
    });
    expect(parseView(new URLSearchParams(`from=${NOW}&to=${NOW - HOUR}`), NOW).zoom).toBeNull();
    expect(parseView(new URLSearchParams(`from=${NOW - HOUR}`), NOW).zoom).toBeNull();
  });

  it('never asks for a zoom shorter than a minute or after now', () => {
    expect(answerableZoom([NOW - HOUR, NOW - HOUR + 10_000], NOW)).toEqual([NOW - HOUR - 25_000, NOW - HOUR + 35_000]);
    expect(answerableZoom([NOW - 30_000, NOW + 30 * 60_000], NOW)).toEqual([NOW - 30 * 60_000 - 30_000, NOW]);
    expect(answerableZoom(null, NOW)).toBeNull();
    expect(answerableZoom([NaN, NOW], NOW)).toBeNull();
  });
});

describe('what is asked for', () => {
  it('names a range, or a start and an end for a zoom', () => {
    expect(viewQuery({ range: '7d', zoom: null, compare: false })).toEqual({ range: '7d' });
    expect(viewQuery({ range: '7d', zoom: [NOW - HOUR, NOW], compare: false })).toEqual({
      start: '2026-12-24T11:00:00.000Z',
      end: '2026-12-24T12:00:00.000Z',
    });
    expect(rangeMs('30d')).toBe(30 * 24 * HOUR);
  });

  it('asks again sooner for a short range, and never for a zoom', () => {
    const every = (range: '1h' | '6h' | '24h' | '7d' | '30d') => refreshEvery({ range, zoom: null, compare: false });
    expect([every('1h'), every('6h'), every('24h'), every('7d'), every('30d')]).toEqual([
      15_000, 30_000, 60_000, 300_000, 300_000,
    ]);
    // The default view is asked for twice a minute: a slow route shows within a minute.
    expect(every('6h')).toBeLessThanOrEqual(30_000);
    expect(refreshEvery({ range: '1h', zoom: [NOW - HOUR, NOW], compare: false })).toBeNull();
  });

  it('asks for the panels in view, what they draw from, and the page-wide two', () => {
    expect(panelsToAsk([])).toEqual(['timeline', 'collectors', 'database']);
    expect(panelsToAsk(['response_time_heatmap'])).toEqual([
      'timeline',
      'collectors',
      'database',
      'response_time_heatmap',
      'latency_percentiles',
    ]);
    expect(panelsToAsk(['service_health', 'error_rate'])).toEqual([
      'timeline',
      'collectors',
      'database',
      'service_health',
      'error_rate',
      'latency_percentiles',
    ]);
  });

  it('has the design’s panels in the design’s order', () => {
    expect(TRAFFIC_PANELS.map((panel) => [panel.id, panel.span])).toEqual([
      ['service_health', 12],
      ['response_time_heatmap', 8],
      ['latency_percentiles', 4],
      ['requests_by_result', 4],
      ['error_rate', 4],
      ['error_budget', 4],
      ['error_budget_burn', 4],
      ['requests_in_flight', 4],
      ['sql_statements_per_request', 6],
      ['open_streams', 6],
      ['slowest_routes', 12],
    ]);
    expect([...ALWAYS_COMPARED]).toEqual(['key_figures', 'slowest_routes']);
  });
});

describe('key figures', () => {
  it('are six, in the design’s order, each against the period before', () => {
    const figures = keyFigures(monitorAnswers().key_figures);
    expect(figures.map((figure) => figure.label)).toEqual(KEY_FIGURES.map((figure) => figure.label));
    expect(figures).toHaveLength(6);
    expect(figures.map((figure) => [figure.value, figure.note])).toEqual([
      ['99.912%', '▼ 0.04 points against previous'],
      ['182', '▲ 14% against previous'],
      ['2.3 s', '▲ 6 times the previous'],
      ['6.9 min', 'same as previous'],
      ['37 of 40', '▲ 76% against previous'],
      ['7.2 h ago', '1 night missed in 30'],
    ]);
  });

  it('say so when there is no reading, and when the panel is unavailable', () => {
    const none = keyFigures({ panel: 'key_figures', kind: 'table', status: 'no_data', rows: [] });
    expect(none.map((figure) => figure.value)).toEqual(Array(6).fill('No reading'));
    const down = keyFigures({ panel: 'key_figures', kind: 'table', status: 'unavailable', detail: 'x' });
    expect(down.map((figure) => figure.value)).toEqual(Array(6).fill('Unavailable'));
    expect(keyFigures(undefined)).toHaveLength(6);
  });

  it('show connections without a limit as a count alone', () => {
    const answer = monitorAnswers().key_figures;
    answer.rows![4].cells.of = null;
    expect(keyFigures(answer)[4].value).toBe('37');
  });

  it('compare by ratio, by points, or not at all', () => {
    expect(againstPrevious(110, 100)).toBe('▲ 10% against previous');
    expect(againstPrevious(90, 100)).toBe('▼ 10% against previous');
    expect(againstPrevious(100.2, 100)).toBe('same as previous');
    expect(againstPrevious(400, 100)).toBe('▲ 4 times the previous');
    expect(againstPrevious(99.9, 99.95, true)).toBe('▼ 0.05 points against previous');
    expect(againstPrevious(99.951, 99.95, true)).toBe('same as previous');
    expect(againstPrevious(5, 0)).toBe('');
    expect(againstPrevious(0, 0)).toBe('same as previous');
    expect(againstPrevious(5, null)).toBe('');
    expect(againstPrevious(null, 5)).toBe('');
  });
});

describe('charts', () => {
  const answers = monitorAnswers();

  it('give each series the design’s colour, and its period before', () => {
    const spec = TRAFFIC_PANELS.find((panel) => panel.id === 'requests_by_result')!;
    const series = chartSeries(spec, answers.requests_by_result);
    expect(series.map((each) => [each.id, each.tone])).toEqual([
      ['ok', 'blue'],
      ['4xx', 'amber'],
      ['5xx', 'red'],
    ]);
    expect(series[0].previous).toHaveLength(ANSWER_TIMES.length);
    expect(chartSeries(TRAFFIC_PANELS[2], answers.latency_percentiles)[0].tone).toBeUndefined();
  });

  it('read a unit the chart kit does not know as a plain number', () => {
    expect([kitUnit('ms'), kitUnit('x'), kitUnit('perSec'), kitUnit('level'), kitUnit(undefined)]).toEqual([
      'ms',
      'x',
      'perSec',
      'n',
      'n',
    ]);
  });

  it('turn health levels into healthy, slow, failing and not collected', () => {
    const answer: PanelAnswer = {
      panel: 'service_health',
      kind: 'series',
      status: 'ok',
      series: [{ id: 'rest', name: 'REST', values: [0, 1, 2, null] }],
    };
    expect(healthRows(answer)).toEqual([{ name: 'REST', levels: [0, 1, 2, null] }]);
  });

  it('draw from another panel only when it is on the same times', () => {
    const p99 = alignedSeries(ANSWER_TIMES, answers.latency_percentiles, 'p99');
    expect(p99).toHaveLength(ANSWER_TIMES.length);
    expect(alignedSeries(ANSWER_TIMES.slice(1), answers.latency_percentiles, 'p99')).toBeNull();
    expect(alignedSeries(ANSWER_TIMES.map((t) => t + 60_000), answers.latency_percentiles, 'p99')).toBeNull();
    expect(alignedSeries(ANSWER_TIMES, { ...answers.latency_percentiles, status: 'unavailable' }, 'p99')).toBeNull();
    expect(alignedSeries(ANSWER_TIMES, undefined, 'p99')).toBeNull();
    expect(alignedSeries(ANSWER_TIMES, answers.latency_percentiles, 'p42')).toBeNull();
  });

  it('mark deploys, changes and threshold crossings, with their notes', () => {
    expect(eventMarks(answers.timeline).map((event) => [event.kind, event.label])).toEqual([
      ['deploy', 'REST 1.984.1'],
      ['alert', 'p99 over 1 s'],
      ['change', 'Export pool raised from 2 to 4 (by Ada)'],
    ]);
    expect(eventMarks({ panel: 'timeline', kind: 'events', status: 'unavailable' })).toEqual([]);
    expect(eventMarks(undefined)).toEqual([]);
  });
});

describe('the slowest routes', () => {
  it('print requests a second, the change against the period before, and what was not read', () => {
    const [slow, fast] = routeRows(monitorAnswers().slowest_routes);
    expect(slow).toMatchObject({
      route: '/v1/export/{tenant_slug}/{project_slug}/{version}',
      perSecond: '2.6',
      p50: '410 ms',
      p99: '4.2 s',
      against: '▲ 156%',
      errors: '1.2%',
      statements: '23.4',
      trendWords: 'p99 from 1.6 s to 1.8 s, highest 4.2 s',
    });
    // A route nobody asked for in the period before is new, not unchanged.
    expect(fast).toMatchObject({ perSecond: '41.0', against: 'New in this range', errors: '0%' });
  });

  it('say so for a route without a trend, and for a table without its range', () => {
    const answer = monitorAnswers().slowest_routes;
    delete answer.start;
    answer.rows![0].trend = [null, null];
    answer.rows![0].cells.statements = null;
    const [row] = routeRows(answer);
    expect(row).toMatchObject({ perSecond: 'No reading', statements: 'No reading', trendWords: 'no readings' });
  });

  it('draw a sparkline that breaks at a gap and shows a lone reading', () => {
    expect(sparkPath([], 110, 22)).toBe('');
    expect(sparkPath([null, null], 110, 22)).toBe('');
    const d = sparkPath([10, 20, null, 20], 110, 22);
    expect(d).toBe('M1.0 11.0L37.0 2.0M109.0 2.0h0');
    expect(sparkPath([5], 110, 22)).toBe('M55.0 2.0h0');
    expect(sparkPath([0, 0], 110, 22)).toBe('M1.0 20.0L109.0 20.0');
  });
});

describe('states', () => {
  const answers = monitorAnswers();
  const down = (panel: string, kind = 'series'): PanelAnswer => ({
    panel,
    kind,
    status: 'unavailable',
    detail: 'The metrics database did not answer.',
  });

  it('say the metrics database is down only when no panel answered', () => {
    expect(metricsDatabaseDown([down('error_rate'), down('key_figures', 'table')])).toBe(
      'The metrics database did not answer.',
    );
    expect(metricsDatabaseDown([down('error_rate'), answers.latency_percentiles])).toBeNull();
    // The timeline is PostgreSQL's: it says nothing about the metrics database.
    expect(metricsDatabaseDown([down('timeline', 'events')])).toBeNull();
    expect(metricsDatabaseDown([undefined])).toBeNull();
    expect(metricsDatabaseDown([{ panel: 'x', kind: 'series', status: 'unavailable' }])).toBe(
      'The metrics database did not answer.',
    );
  });

  it('name a service whose last two collections failed or are missing', () => {
    expect(servicesNotCollected(answers.collectors)).toEqual([]);
    const collectors = monitorAnswers().collectors;
    const last = ANSWER_TIMES.length - 1;
    // The mock answered nothing for the last five minutes; the worker has never been collected.
    for (let i = last - 4; i <= last; i++) collectors.series![4].values[i] = 0;
    collectors.series![5].values.fill(null);
    // One late reading in the step in progress is not an outage.
    collectors.series![2].values[last] = null;
    expect(servicesNotCollected(collectors)).toEqual(['Mock', 'Worker']);
  });

  it('names every service when collecting stopped altogether', () => {
    const collectors = monitorAnswers().collectors;
    const last = ANSWER_TIMES.length - 1;
    collectors.series!.forEach((series) => series.values.fill(null, last - 3));
    expect(servicesNotCollected(collectors)).toHaveLength(7);
  });

  it('name nobody when nothing is known', () => {
    const collectors = monitorAnswers().collectors;
    collectors.series!.forEach((series) => series.values.fill(null));
    expect(servicesNotCollected(collectors)).toEqual([]);
    expect(servicesNotCollected(down('collectors'))).toEqual([]);
    expect(servicesNotCollected(undefined)).toEqual([]);
    const one: PanelAnswer = { panel: 'collectors', kind: 'series', status: 'ok', series: [{ id: 'rest', name: 'REST', values: [0] }] };
    expect(servicesNotCollected(one)).toEqual(['REST']);
  });

  it('list names as a sentence reads them', () => {
    expect([listInWords([]), listInWords(['REST']), listInWords(['REST', 'Mock']), listInWords(['REST', 'Mock', 'Worker'])]).toEqual([
      '',
      'REST',
      'REST and Mock',
      'REST, Mock and Worker',
    ]);
  });

  it('take only a panel’s answer for one', () => {
    expect(isPanelAnswer(answers.error_rate)).toBe(true);
    expect(isPanelAnswer({ panel: 'x', status: 'fine' })).toBe(false);
    expect(isPanelAnswer({ status: 'ok' })).toBe(false);
    expect(isPanelAnswer(null)).toBe(false);
    expect(isPanelAnswer('ok')).toBe(false);
  });
});

describe('whether PostgreSQL answers', () => {
  const answer = (rows: Pick<PanelAnswer, 'rows'>): PanelAnswer => ({ panel: 'database', kind: 'table', status: 'ok', ...rows });

  it('says since when it does not', () => {
    expect(databaseState(answer(databaseRow('ok', null)))).toEqual({ answers: true, since: null });
    expect(databaseState(answer(databaseRow('unreachable', NOW - HOUR)))).toEqual({ answers: false, since: NOW - HOUR });
    expect(databaseState(answer(databaseRow('unreachable', null)))).toEqual({ answers: false, since: null });
  });

  it('is not known without an answer, which is not the same as "it answers"', () => {
    expect(databaseState(undefined)).toBeNull();
    expect(databaseState({ ...answer(databaseRow('ok', null)), status: 'no_data' })).toBeNull();
    expect(databaseState({ panel: 'database', kind: 'table', status: 'unavailable' })).toBeNull();
    expect(databaseState(answer({ rows: [] }))).toBeNull();
  });

  it('is asked in every view at a beat the refreshes share', () => {
    for (const { id } of OPERATIONS_RANGES) {
      expect(refreshEvery({ range: id, zoom: null, compare: false })! % DATABASE_CHECK_MS).toBe(0);
    }
  });
});

describe('Jobs and Database', () => {
  const at = (values: (number | null)[], previous?: (number | null)[]): PanelAnswer => ({
    panel: 'p',
    kind: 'series',
    status: 'ok',
    times: values.map((_, i) => i * 60_000),
    series: [{ id: 'a', name: 'A', values, previous }],
  });

  it('come after Traffic, and no panel is on the page twice', () => {
    expect(OPERATIONS_SECTIONS.map((section) => section.title)).toEqual(['Traffic', 'Jobs', 'Database']);
    expect(new Set(SECTION_PANELS.map((panel) => panel.id)).size).toBe(SECTION_PANELS.length);
    expect(panelsToAsk(['dead_rows'])).toEqual(['timeline', 'collectors', 'database', 'dead_rows']);
  });

  it('hold no limit of their own: the monitor API names the configured one', () => {
    for (const panel of SECTION_PANELS) expect(panel).not.toHaveProperty('limit');
  });

  it('start an axis where the design does, unless a reading is lower', () => {
    const spec = SECTION_PANELS.find((panel) => panel.id === 'cache_hit_ratio')!;
    expect(axisStart(spec, at([99, null, 95]))).toBe(90);
    expect(axisStart(spec, at([99, 61]))).toBeUndefined();
    expect(axisStart(spec, at([99, 98], [70, 99]))).toBeUndefined();
    expect(axisStart(SECTION_PANELS[0], at([1]))).toBeUndefined();
  });

  it('say since when no worker has answered', () => {
    expect(noWorkerSince(at([10, 20, null, null]))).toBe(60_000);
    expect(noWorkerSince(at([10, null, 20]))).toBeNull();
    expect(noWorkerSince(at([null, null]))).toBeNull();
    // One pool of two is still answering.
    const two = at([10, null]);
    two.series!.push({ id: 'b', name: 'B', values: [5, 5] });
    expect(noWorkerSince(two)).toBeNull();
    expect(noWorkerSince({ panel: 'p', kind: 'series', status: 'ok' })).toBeNull();
  });

  it('read a table of counts, leaving the period before out', () => {
    const answer: PanelAnswer = {
      panel: 'failures_by_stage',
      kind: 'table',
      status: 'ok',
      columns: [
        { id: 'format', name: 'Format', unit: 'text' },
        { id: 'parse', name: 'Parse', unit: 'n' },
        { id: 'parse_previous', name: 'Parse before', unit: 'n' },
        { id: 'unknown', name: 'Not known', unit: 'n' },
      ],
      rows: [{ id: 'RAML', cells: { format: 'RAML', parse: 3 } }],
    };
    expect(matrixCounts(answer)).toEqual({
      rowHeading: 'Format',
      rows: ['RAML'],
      columns: ['Parse', 'Not known'],
      counts: [[3, 0]],
    });
    expect(matrixCounts({ panel: 'p', kind: 'table', status: 'ok' })).toEqual({ rowHeading: '', rows: [], columns: [], counts: [] });
  });
});
