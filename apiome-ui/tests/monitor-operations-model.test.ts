/**
 * The Operations page's arithmetic (OPS-1.8, #8179): `src/app/monitor/operations/operationsModel.ts`.
 *
 * What a reader cannot check by eye: which view an address opens, what is asked for and how often,
 * the key figures against the period before, and when the page says that the metrics database is
 * down or that a service is not being collected.
 */
import { readFileSync } from 'fs';
import { join } from 'path';

import {
  DATABASE_CHECK_MS,
  OPERATIONS,
  sourceOf,
  OPERATIONS_RANGES,
  ALWAYS_COMPARED,
  CERTIFICATE_SOON_DAYS,
  DISK_ACT_BY,
  DATABASE_PANELS,
  MACHINES_PANELS,
  MAX_PANELS_PER_REQUEST,
  METRICS_PANELS,
  OUTSIDE_PANELS,
  RECORD_PANELS,
  SAFETY_PANELS,
  backupNights,
  backupSummary,
  certificateRows,
  certificateSummary,
  diskToForecast,
  multipleItems,
  panelQuery,
  DEFAULT_RANGE,
  ALERTS_PANEL,
  JOBS_PANELS,
  KEY_FIGURES,
  OPERATIONS_SECTIONS,
  SECTION_PANELS,
  TRAFFIC_PANELS,
  againstPrevious,
  alertsFigure,
  alignedSeries,
  answerableZoom,
  axisStart,
  chartSeries,
  containerRows,
  databaseState,
  deployWeeks,
  eventMarks,
  healthRows,
  inRequests,
  incidentRows,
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
  recordCoverage,
  recordDays,
  PRODUCT_PANELS,
  countAge,
  countedWords,
  freePlanUse,
  productCountLine,
  productFigures,
  productWaitingLine,
  recordFigures,
  refreshEvery,
  signUpLoss,
  signUpSteps,
  routeRows,
  servicesNotCollected,
  sparkPath,
  statementRows,
  viewQuery,
  viewSearch,
  type PanelAnswer,
} from '../src/app/monitor/operations/operationsModel';
import {
  ANSWERS_END,
  ANSWER_TIMES,
  BACKUP_NIGHTS,
  COUNTED_AT,
  DISK_TIMES,
  MISSED_NIGHT,
  databaseRow,
  monitorAnswers,
} from './helpers/monitor-answers';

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
      ['requests_by_client', 4],
      ['error_budget', 4],
      ['error_budget_burn', 4],
      ['requests_in_flight', 4],
      ['sql_statements_per_request', 6],
      ['open_streams', 6],
      ['slowest_routes', 12],
    ]);
    expect([...ALWAYS_COMPARED]).toEqual(['key_figures', 'slowest_routes', 'top_statements']);
  });
});

describe('key figures', () => {
  it('are seven, in the design’s order, each against the period before', () => {
    const answers = monitorAnswers();
    const figures = keyFigures(answers.key_figures, answers.alerts_firing);
    expect(figures.map((figure) => figure.label)).toEqual(KEY_FIGURES.map((figure) => figure.label));
    expect(figures).toHaveLength(7);
    expect(figures.map((figure) => [figure.value, figure.note])).toEqual([
      ['99.912%', '▼ 0.04 points against previous'],
      ['182', '▲ 14% against previous'],
      ['2.3 s', '▲ 6 times the previous'],
      ['6.9 min', 'same as previous'],
      ['37 of 40', '▲ 76% against previous'],
      ['1', 'Certificate under 30 days'],
      ['7.2 h ago', '1 night missed in 30'],
    ]);
  });

  it('say so when there is no reading, and when the panel is unavailable', () => {
    const none = keyFigures({ panel: 'key_figures', kind: 'table', status: 'no_data', rows: [] }, { ...monitorAnswers().alerts_firing, status: 'no_data', series: [] });
    expect(none.map((figure) => figure.value)).toEqual(Array(7).fill('No reading'));
    const down = keyFigures(
      { panel: 'key_figures', kind: 'table', status: 'unavailable', detail: 'x' },
      { panel: 'alerts_firing', kind: 'series', status: 'unavailable', detail: 'x' },
    );
    expect(down.map((figure) => figure.value)).toEqual(Array(7).fill('Unavailable'));
    expect(keyFigures(undefined, undefined).map((figure) => figure.value)).toEqual(Array(7).fill('Loading…'));
  });

  it('show connections without a limit as a count alone', () => {
    const answer = monitorAnswers().key_figures;
    answer.rows![4].cells.of = null;
    expect(keyFigures(answer, undefined)[4].value).toBe('37');
  });

  it('name the rules that warn or fire at the end of the range, and say none when all are quiet', () => {
    const answer = monitorAnswers().alerts_firing;
    const last = ANSWER_TIMES.length - 1;
    // The last two times have no level yet: the one before them counts.
    answer.series![0].values[last - 2] = 2;
    expect(alertsFigure(answer)).toEqual({ value: '2', note: 'Database unreachable, Certificate under 30 days' });
    answer.series!.forEach((rule) => (rule.values[last - 2] = 0));
    expect(alertsFigure(answer)).toEqual({ value: '0', note: 'none' });
    // A rule that could not be read then is not counted; the others still are.
    answer.series![0].values[last - 2] = null;
    answer.series![9].values[last - 2] = 2;
    expect(alertsFigure(answer)).toEqual({ value: '1', note: 'Backup missed' });
  });

  it('count no rule from readings that stopped long before the end of the range', () => {
    const answer = monitorAnswers().alerts_firing;
    const stop = (minutes: number) =>
      answer.series!.forEach((rule) => rule.values.fill(null, ANSWER_TIMES.length - minutes));
    stop(5);
    expect(alertsFigure(answer).value).toBe('1');
    stop(6);
    expect(alertsFigure(answer)).toEqual({ value: 'No reading', note: '' });
    stop(ANSWER_TIMES.length);
    expect(alertsFigure(answer).value).toBe('No reading');
  });

  it('count the step before, on a long range whose newest step has only begun', () => {
    const answer = monitorAnswers().alerts_firing;
    answer.times = ANSWER_TIMES.map((_, i) => ANSWERS_END - (ANSWER_TIMES.length - 1 - i) * HOUR);
    answer.series!.forEach((rule) => (rule.values = rule.values.map((_, i) => (i === ANSWER_TIMES.length - 1 ? null : 0))));
    expect(alertsFigure(answer)).toEqual({ value: '0', note: 'none' });
  });

  it('ask for the alert rules with them: one figure is counted from those', () => {
    expect(panelsToAsk(['key_figures'])).toEqual(['timeline', 'collectors', 'database', 'key_figures', 'alerts_firing']);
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

describe('the statements that take the most database time', () => {
  it('print calls, mean time, share and the change against the range before', () => {
    const rows = statementRows(monitorAnswers().top_statements);
    expect(rows[0]).toMatchObject({
      id: '-7036512490216634781',
      statement: 'SELECT versions',
      callsPerSecond: '41',
      mean: '2.9 ms',
      share: '38%',
      bar: 38.4,
      against: '▲ 28%',
    });
    expect(rows[0].trendWords).toMatch(/^time per second from .* ms to .* ms, highest 224 ms$/);
    // Two statements can have one name: their ids tell them apart.
    expect(rows[4]).toMatchObject({ statement: 'SELECT versions', against: 'New in this range' });
    expect(rows[5]).toMatchObject({ share: 'under 1%', against: 'same as previous' });
  });

  it('fall back to the id without a name, and say what was not read', () => {
    const [row] = statementRows({ panel: 'top_statements', kind: 'table', status: 'ok', rows: [{ id: '17', cells: {} }] });
    expect(row).toEqual({
      id: '17',
      statement: '17',
      callsPerSecond: 'No reading',
      mean: 'No reading',
      share: 'No reading',
      bar: 0,
      against: 'No reading',
      trend: [],
      trendWords: 'no readings',
    });
  });

  it('carry no text of a statement, whatever else an answer holds', () => {
    const answer = monitorAnswers().top_statements;
    answer.rows![0].cells.query = "SELECT * FROM users WHERE email = 'ada@example.com'";
    expect(JSON.stringify(statementRows(answer))).not.toContain('ada@example.com');
  });
});

describe('the containers', () => {
  const row = (cells: Record<string, number | string | null>) =>
    containerRows({ panel: 'containers', kind: 'table', status: 'ok', rows: [{ id: 'rest', cells }] })[0];

  it('flag a restart and an out-of-memory kill, and nothing that did not happen', () => {
    const rows = containerRows(monitorAnswers().containers);
    expect(rows.find((each) => each.container === 'apiome-worker')).toEqual({
      container: 'apiome-worker',
      version: '1.984.1',
      up: '1.9 h',
      restarts: { text: '2', flagged: true },
      oomKills: { text: '1', flagged: true },
      processor: '42%',
      memory: '58%',
      heldBack: '3.4%',
    });
    expect(rows.filter((each) => each.restarts.flagged).map((each) => each.container)).toEqual(['apiome-worker', 'mcp']);
    expect(rows.filter((each) => each.oomKills.flagged)).toHaveLength(1);
  });

  it('give the time up in hours, and in days from two on', () => {
    expect(row({ up: 40 }).up).toBe('40 s');
    expect(row({ up: 47 * 3600 }).up).toBe('47.0 h');
    expect(row({ up: 48 * 3600 }).up).toBe('2 d');
    expect(row({ up: 41.9 * 86_400 }).up).toBe('41 d');
  });

  it('tell a container without a limit from one that was not read', () => {
    expect(row({ processor: 12, held_back: null }).heldBack).toBe('No limit');
    expect(row({ processor: 12, held_back: 0 }).heldBack).toBe('0%');
    expect(row({})).toEqual({
      container: 'rest',
      version: 'Not known',
      up: 'No reading',
      restarts: { text: 'No reading', flagged: false },
      oomKills: { text: 'No reading', flagged: false },
      processor: 'No reading',
      memory: 'No reading',
      heldBack: 'No reading',
    });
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

  it('come in the design’s order, and no panel is on the page twice', () => {
    expect(OPERATIONS_SECTIONS.map((section) => section.title).slice(0, 6)).toEqual([
      'Traffic',
      'Seen from outside',
      'Track record',
      'Product use',
      'Jobs',
      'Database',
    ]);
    expect(new Set(SECTION_PANELS.map((panel) => panel.id)).size).toBe(SECTION_PANELS.length);
    expect(panelsToAsk(['dead_rows'])).toEqual(['timeline', 'collectors', 'database', 'dead_rows']);
  });

  it('hold no limit of their own: the monitor API names the configured one', () => {
    for (const panel of SECTION_PANELS) expect(panel).not.toHaveProperty('limit');
  });

  it('has the design’s Jobs panels in the design’s order', () => {
    expect(JOBS_PANELS.map((panel) => [panel.id, panel.span])).toEqual([
      ['jobs_waiting', 6],
      ['jobs_oldest_waiting', 6],
      ['worker_slots_in_use', 4],
      ['job_run_time', 4],
      ['jobs_finished', 4],
      ['scheduler_lag', 4],
      ['failures_by_stage', 8],
      ['webhook_deliveries', 6],
      ['job_lease_expiries', 6],
    ]);
  });

  it('has the design’s Database panels in the design’s order', () => {
    expect(DATABASE_PANELS.map((panel) => [panel.id, panel.span])).toEqual([
      ['connections_by_service', 6],
      ['statement_time', 6],
      ['lock_waits', 4],
      ['cache_hit_ratio', 4],
      ['longest_transaction', 4],
      ['write_ahead_log', 4],
      ['dead_rows', 4],
      ['table_sizes', 4],
      ['transactions', 3],
      ['checkpoints', 3],
      ['temporary_files', 3],
      ['rows_read', 3],
      ['top_statements', 12],
    ]);
  });

  it('go in requests of 40 panels at most, which is what the monitor API answers', () => {
    const everything = panelsToAsk(['key_figures', ...SECTION_PANELS.map((panel) => panel.id)]);
    expect(MAX_PANELS_PER_REQUEST).toBe(40);
    const parts = inRequests(everything);
    expect(parts.map((part) => part.length)).toEqual([40, everything.length - 40]);
    expect(parts.flat()).toEqual(everything);
    expect(inRequests(everything.slice(0, 40))).toHaveLength(1);
    expect(inRequests([])).toEqual([]);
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

describe('Machines and storage, and Safety net (OPS-1.10, #8181)', () => {
  const DAY = 86_400_000;
  const view = { range: '1h', zoom: null, compare: true } as const;

  it('come last but for what watching costs, in the design’s order', () => {
    expect(OPERATIONS_SECTIONS.map((section) => [section.id, section.title, section.about]).slice(6)).toEqual([
      ['machines', 'Machines and storage', 'each container against its limit'],
      ['safety', 'Safety net', 'alerts, backups, certificates and the public edge'],
      ['cost', 'Cost of watching', 'budgets for the metrics database, and this page timing itself'],
    ]);
    expect(MACHINES_PANELS.map((panel) => [panel.id, panel.draw, panel.span])).toEqual([
      ['container_cpu', 'multiples', 12],
      ['container_memory', 'multiples', 12],
      ['disk_used', 'forecast', 8],
      ['proxy_network', 'chart', 4],
      ['held_back', 'chart', 4],
      ['time_waiting', 'chart', 4],
      ['disk_response_time', 'chart', 4],
      ['event_loop_delay', 'chart', 6],
      ['rest_threads_busy', 'chart', 6],
      ['containers', 'containers', 12],
    ]);
    expect(SAFETY_PANELS.map((panel) => [panel.id, panel.draw, panel.span])).toEqual([
      ['alerts_firing', 'alerts', 12],
      ['backups', 'backups', 6],
      ['certificates', 'certificates', 6],
      ['proxy_refusals', 'chart', 6],
      ['sign_ins', 'chart', 6],
    ]);
  });

  it('asks for the disk and the backups over 30 days in every view, and never for the period before', () => {
    const zoomed = { range: '6h', zoom: [ANSWERS_END - 2 * 3_600_000, ANSWERS_END - 3_600_000], compare: true } as const;
    for (const name of ['disk_used', 'backups']) {
      expect(panelQuery(view, name)).toEqual({ time: { range: '30d' }, compare: false });
      expect(panelQuery(zoomed, name)).toEqual({ time: { range: '30d' }, compare: false });
    }
    // Every other panel follows the view, and the ones that always compare still do.
    expect(panelQuery(view, 'proxy_network')).toEqual({ time: { range: '1h' }, compare: true });
    expect(panelQuery({ ...view, compare: false }, 'certificates')).toEqual({ time: { range: '1h' }, compare: false });
    expect(panelQuery({ ...view, compare: false }, 'key_figures')).toEqual({ time: { range: '1h' }, compare: true });
    expect(panelQuery(zoomed, 'sign_ins').time).toEqual(viewQuery(zoomed));
  });

  it('does not take the backups for the metrics database: they are read from a directory', () => {
    expect(METRICS_PANELS).toContain('disk_used');
    expect(METRICS_PANELS).not.toContain('backups');
    const answers = monitorAnswers();
    const down = METRICS_PANELS.map((name) => ({ ...answers[name], status: 'unavailable' as const }));
    expect(metricsDatabaseDown(down)).toBe('The metrics database did not answer.');
  });

  it('does not take the alert rules for it either: a past zoom is read from what PostgreSQL recorded', () => {
    expect(METRICS_PANELS).not.toContain(ALERTS_PANEL);
  });

  it('draws one small chart per container, named as the monitor API names it', () => {
    const items = multipleItems(monitorAnswers().container_cpu);
    expect(items).toHaveLength(10);
    expect(items.map((item) => item.name)).toContain('caddy (of the machine)');
    expect(items[0].values).toHaveLength(ANSWER_TIMES.length);
  });

  it('forecasts the disk that needs acting on first', () => {
    const answer = monitorAnswers().disk_used;
    expect(DISK_ACT_BY).toBe(90);
    // Both fill; `/` reaches 90% first.
    expect(diskToForecast(answer)).toMatchObject({ name: '/', why: '/, the first to fill of 2 disks' });
    const series = (id: string, values: (number | null)[]) => ({ id, name: id, values });
    const flat = DISK_TIMES.map(() => 40);
    const fuller = DISK_TIMES.map(() => 88);
    const over = DISK_TIMES.map((_, i) => 80 + i / 20);
    const filling = answer.series![0].values;
    const of = (...all: ReturnType<typeof series>[]) => diskToForecast({ ...answer, series: all });
    // A disk already over the line goes before one that is only heading for it.
    expect(of(series('/', filling), series('/data', over))?.why).toBe('/data, the fullest of 2 disks');
    // None is filling: the fullest.
    expect(of(series('/', flat), series('/data', fuller))?.why).toBe('/data, the fullest of 2 disks');
    // One disk is not chosen from anything.
    expect(of(series('/', filling))?.why).toBe('/');
    // A disk that was never read is not a disk to show.
    expect(of(series('/', filling), series('/gone', DISK_TIMES.map(() => null)))?.why).toBe('/');
    expect(of(series('/gone', DISK_TIMES.map(() => null)))).toBeNull();
    expect(diskToForecast({ panel: 'disk_used', kind: 'series', status: 'ok' })).toBeNull();
  });

  it('reads the 30 nights, with the missed one and each backup’s size and time', () => {
    const nights = backupNights(monitorAnswers().backups);
    expect(nights.map((night) => night.night)).toEqual(BACKUP_NIGHTS);
    expect(nights.filter((night) => night.state === 'missed').map((night) => night.night)).toEqual([MISSED_NIGHT]);
    expect(nights[17]).toEqual({
      night: '2026-12-12',
      day: '12 Dec',
      state: 'missed',
      megabytes: null,
      seconds: null,
      words: '12 Dec: no backup',
    });
    expect(nights[29]).toMatchObject({ night: '2026-12-24', day: '24 Dec', state: 'taken', words: '24 Dec: 26.4 GB, 13 min' });
    expect(nights[29].megabytes).toBeCloseTo(26.42 * 1024, 0);
  });

  it('tells a night with nothing yet from a missed one, and a backup older than its fields', () => {
    const row = (night: string, cells: Record<string, number | string | null>) => ({ id: night, cells: { night, ...cells } });
    const nights = backupNights({
      panel: 'backups',
      kind: 'table',
      status: 'ok',
      rows: [
        row('2026-12-22', { state: 'none', size_bytes: null, duration_seconds: null }),
        row('2026-12-23', { state: 'taken', size_bytes: 300 * 1_048_576, duration_seconds: null }),
        row('2026-12-24', { state: 'taken', size_bytes: null, duration_seconds: null }),
        row('not a day', { state: 'something new' }),
      ],
    });
    expect(nights.map((night) => night.words)).toEqual([
      '22 Dec: nothing yet',
      '23 Dec: 300 MB',
      '24 Dec: size not recorded',
      'not a day: nothing yet',
    ]);
    expect(nights.map((night) => night.state)).toEqual(['none', 'taken', 'taken', 'none']);
  });

  it('says the nights missed and the last practised restore in the design’s words', () => {
    const answer = monitorAnswers().backups;
    expect(backupSummary(answer, ANSWERS_END)).toBe('One night missed. Last restore practised 19 days ago.');
    const restored = (days: number, result?: string) => ({
      ...answer,
      restore: { practised_at: new Date(ANSWERS_END - days * DAY - 60_000).toISOString(), result },
    });
    expect(backupSummary(restored(0), ANSWERS_END)).toBe('One night missed. Last restore practised today.');
    expect(backupSummary(restored(1), ANSWERS_END)).toBe('One night missed. Last restore practised yesterday.');
    expect(backupSummary(restored(40, 'fail'), ANSWERS_END)).toBe('One night missed. Last restore practised 40 days ago, and it failed.');
    expect(backupSummary(restored(3, 'warn'), ANSWERS_END)).toBe(
      'One night missed. Last restore practised 3 days ago, over its time or data-loss target.',
    );
    // Days of the calendar: a restore late on the 23rd was yesterday at noon on the 24th, and at its end.
    const lateYesterday = { ...answer, restore: { practised_at: '2026-12-23T23:30:00Z' } };
    expect(backupSummary(lateYesterday, ANSWERS_END)).toBe('One night missed. Last restore practised yesterday.');
    expect(backupSummary(lateYesterday, ANSWERS_END + 11 * 3_600_000)).toBe('One night missed. Last restore practised yesterday.');
    expect(backupSummary({ ...answer, restore: undefined }, ANSWERS_END)).toBe('One night missed. No restore has been practised.');
    const taken = answer.rows!.map((each) => ({ ...each, cells: { ...each.cells, state: 'taken' } }));
    expect(backupSummary({ ...answer, rows: taken }, ANSWERS_END)).toBe('No night missed. Last restore practised 19 days ago.');
    const three = answer.rows!.map((each, i) => ({ ...each, cells: { ...each.cells, state: i < 3 ? 'missed' : 'taken' } }));
    expect(backupSummary({ ...answer, rows: three }, ANSWERS_END)).toMatch(/^3 nights missed\. /);
  });

  it('marks a certificate with under 30 days left, the soonest first', () => {
    expect(CERTIFICATE_SOON_DAYS).toBe(30);
    const rows = certificateRows(monitorAnswers().certificates);
    expect(rows.map((row) => [row.hostname, row.text, row.soon])).toEqual([
      ['mock.example.com', '22 days', true],
      ['docs.acme.example', '41 days', false],
      ['studio.example.com', '58 days', false],
      ['api.example.com', '64 days', false],
      ['mcp.example.com', '64 days', false],
      ['app.example.com', '71 days', false],
      ['browse.example.com', '71 days', false],
    ]);
    expect(rows[0].share).toBeCloseTo((22.4 / 90) * 100, 6);
    expect(certificateSummary(rows)).toBe('Under 30 days left: mock.example.com. The proxy should have renewed it by now.');
    expect(certificateSummary(rows.slice(1))).toBe('Every certificate has 30 days or more.');
  });

  it('draws the line at 30 days exactly, and says when one has a day, hours or nothing left', () => {
    const days = (...left: (number | null)[]) =>
      certificateRows({
        panel: 'certificates',
        kind: 'table',
        status: 'ok',
        rows: left.map((days_left, i) => ({ id: `h${i}`, cells: { hostname: `h${i}`, days_left } })),
      });
    const rows = days(30, 29.99, 1.5, 0.4, -2, 400, null);
    expect(rows.map((row) => [row.text, row.soon])).toEqual([
      ['Ended', true],
      ['Under a day', true],
      ['1 day', true],
      ['29 days', true],
      ['30 days', false],
      ['400 days', false],
    ]);
    expect(rows.map((row) => Math.round(row.share))).toEqual([0, 0, 2, 33, 33, 100]);
    expect(certificateSummary(rows)).toBe('Under 30 days left: h4, h3, h2 and h1. The proxy should have renewed them by now.');
  });
});

describe('Seen from outside, and Track record (OPS-1.18, #8191)', () => {
  const table = (rows: Record<string, number | string | null>[]): PanelAnswer => ({
    panel: 'p',
    kind: 'table',
    status: 'ok',
    rows: rows.map((cells, i) => ({ id: String(cells.id ?? i), cells })),
  });
  const figure = (answer: PanelAnswer, id: string) => recordFigures(answer).find((each) => each.id === id)!;

  it('has the design’s panels in the design’s order', () => {
    expect(OUTSIDE_PANELS.map((panel) => [panel.id, panel.draw, panel.span])).toEqual([
      ['outside_reachable', 'reachable', 6],
      ['outside_first_byte_steps', 'chart', 6],
      ['browser_page_load', 'chart', 6],
      ['browser_click_delay', 'chart', 6],
    ]);
    expect(RECORD_PANELS.map((panel) => [panel.id, panel.draw, panel.span])).toEqual([
      ['days_on_target', 'days', 8],
      ['deploys_per_week', 'deploys', 4],
      ['incidents', 'incidents', 12],
    ]);
  });

  it('asks for the track record alike in every view, with the days its figures cover', () => {
    for (const name of ['track_record', ...RECORD_PANELS.map((panel) => panel.id)]) {
      expect(panelQuery({ range: '1h', zoom: null, compare: true }, name)).toEqual({ time: { range: '30d' }, compare: false });
      // PostgreSQL's: it says nothing of the metrics database.
      expect(METRICS_PANELS).not.toContain(name);
    }
    expect(METRICS_PANELS).toContain('outside_reachable');
    expect(panelsToAsk(['track_record'])).toEqual(['timeline', 'collectors', 'database', 'track_record', 'days_on_target']);
  });

  it('never rounds the time on target up', () => {
    const at = (value: number) => figure(table([{ id: 'time_on_target', value, note: '1 minutes off' }]), 'time_on_target').value;
    expect([100, 99.9992, 99.9662, 99.57, 99.29].map(at)).toEqual(['100.00%', '99.99%', '99.96%', '99.57%', '99.29%']);
  });

  it('tells no incident, one that goes on, and no reading apart', () => {
    const none = table([{ id: 'incidents', value: 0 }, { id: 'noticed_after', value: null }, { id: 'back_after', value: null }]);
    expect([figure(none, 'incidents').value, figure(none, 'noticed_after').value, figure(none, 'back_after').value]).toEqual([
      '0',
      'No incident',
      'No incident',
    ]);
    const open = table([{ id: 'incidents', value: 1 }, { id: 'noticed_after', value: 180 }, { id: 'back_after', value: null }]);
    expect([figure(open, 'noticed_after').value, figure(open, 'back_after').value]).toEqual(['3 min', 'Not yet']);
    const unread = table([{ id: 'incidents', value: null }, { id: 'noticed_after', value: null }]);
    expect(recordFigures(unread).map((each) => each.value)).toEqual(Array(6).fill('No reading'));
    expect(recordFigures(undefined).map((each) => each.value)).toEqual(Array(6).fill('Loading…'));
    expect(recordFigures({ ...none, status: 'unavailable' }).map((each) => each.value)).toEqual(Array(6).fill('Unavailable'));
  });

  it('calls a day bad when an incident ran over 30 minutes, not at 30', () => {
    const days = recordDays(
      table([
        { day: '2026-12-20', state: 'none', minutes_off: null, longest: 0 },
        { day: '2026-12-21', state: 'on_target', minutes_off: 0, longest: 0 },
        { day: '2026-12-22', state: 'off_target', minutes_off: 1, longest: 30 },
        { day: '2026-12-23', state: 'off_target', minutes_off: 31, longest: 31 },
      ]),
    );
    expect(days.map((day) => [day.state, day.words])).toEqual([
      ['none', '20 Dec: nothing read'],
      ['on_target', '21 Dec: on target'],
      ['short', '22 Dec: 1 minute off target'],
      ['long', '23 Dec: 31 minutes off target'],
    ]);
  });

  it('says how many days it covers only when that is not all of them', () => {
    const { days_on_target: full } = monitorAnswers();
    expect(recordCoverage(full)).toBe('');
    expect(recordCoverage(undefined)).toBe('');
    expect(recordCoverage({ ...full, status: 'unavailable', rows: [] })).toBe('');
    // A day in the middle that nothing was read is not covered either.
    full.rows![40].cells.state = 'none';
    expect(recordCoverage(full)).toMatch(/^Covers 89 of the 90 days, from 26 Sept?: nothing was read on the others\.$/);
    full.rows!.forEach((row) => (row.cells.state = 'none'));
    expect(recordCoverage({ ...full, status: 'no_data' })).toBe('Covers no day yet.');
  });

  it('puts a week’s deploys in words', () => {
    const weeks = deployWeeks(
      table([
        { week: '2026-12-14', deploys: 1, needed_fix: 0 },
        { week: '2026-12-21', deploys: 4, needed_fix: 2 },
      ]),
    );
    expect(weeks.map((week) => week.words)).toEqual(['Week of 14 Dec: 1 deploy', 'Week of 21 Dec: 4 deploys, 2 needed a fix']);
  });

  it('gives an incident the UTC day it started, and says when it goes on', () => {
    const rows = incidentRows(
      table([
        { started: '2026-12-24T00:10:00+00:00', noticed_after: 180, back_after: null, saw: 'Slow', cause: null, changed: '' },
        { started: '2026-12-23T23:50:00+00:00', noticed_after: 480, back_after: 2640 },
        { started: null, noticed_after: null, back_after: 60 },
      ]),
      ANSWERS_END,
    );
    expect(rows.map((row) => [row.day, row.noticed, row.back])).toEqual([
      ['Today', '3 min', 'Not yet'],
      ['23 Dec', '8 min', '44 min'],
      ['Not known', 'No reading', '60 s'],
    ]);
    expect([rows[0].saw, rows[0].cause, rows[0].changed]).toEqual([
      { text: 'Slow', written: true },
      { text: 'Not written yet', written: false },
      { text: 'Not written yet', written: false },
    ]);
  });
});

describe('Product use (OPS-1.19, #8192)', () => {
  const clock = (t: number) => new Date(t).toISOString().slice(11, 16);
  const view = { range: '1h', zoom: null, compare: true } as const;
  /** A table of steps: `null` is a step too few people took. */
  const steps = (...people: (number | null)[]): PanelAnswer => ({
    panel: 'sign_up_steps',
    kind: 'table',
    status: 'ok',
    rows: people.map((count, i) => ({ id: `s${i}`, cells: { step: `Step ${i + 1}`, people: count }, ...(count === null ? { too_few: true } : {}) })),
  });
  /** Free workspaces by projects used, of a limit. */
  const plan = (limit: number | undefined, ...used: (number | null)[]): PanelAnswer => ({
    panel: 'free_plan_use',
    kind: 'table',
    status: 'ok',
    ...(limit === undefined ? {} : { limit: { value: limit, label: 'Free plan' } }),
    rows: used.map((count, n) => ({ id: String(n), cells: { used: `${n} of ${limit}`, workspaces: count }, ...(count === null ? { too_few: true } : {}) })),
  });

  it('comes after the track record, with the design’s panels in the design’s order', () => {
    const section = OPERATIONS_SECTIONS[3];
    expect([section.id, section.title, section.about, section.figures]).toEqual([
      'product',
      'Product use',
      'what people do with Apiome',
      'product_figures',
    ]);
    expect(section.panels).toBe(PRODUCT_PANELS);
    expect(PRODUCT_PANELS.map((panel) => [panel.id, panel.draw, panel.span, panel.counted ?? false])).toEqual([
      ['projects_by_format', 'chart', 6, true],
      ['active_workspaces', 'chart', 6, true],
      ['quality_scores', 'chart', 4, true],
      ['imports_by_outcome', 'chart', 4, false],
      ['mcp_questions', 'chart', 4, false],
      ['sign_up_steps', 'steps', 6, true],
      ['free_plan_use', 'plan', 6, true],
    ]);
  });

  it('asks for the last count alike in every view, and for the free plan with the sign-up steps', () => {
    for (const name of ['product_figures', 'sign_up_steps', 'free_plan_use']) {
      expect(panelQuery(view, name)).toEqual({ time: { range: '30d' }, compare: false });
    }
    expect(panelQuery(view, 'projects_by_format')).toEqual({ time: { range: '1h' }, compare: true });
    expect(panelsToAsk(['sign_up_steps'])).toEqual(['timeline', 'collectors', 'database', 'sign_up_steps', 'free_plan_use']);
    // The metrics database answers them: with every one unavailable, it is what is down.
    for (const panel of PRODUCT_PANELS) expect(METRICS_PANELS).toContain(panel.id);
  });

  it('prints five figures, with versions a project worked out from the two counts', () => {
    const figures = productFigures(monitorAnswers().product_figures);
    expect(figures.map((figure) => [figure.label, figure.value, figure.note])).toEqual([
      ['Workspaces', '258', '35 on a paid plan'],
      ['Projects in the library', '1,387', 'one spec is one project'],
      ['Versions on record', '9,412', '6.8 a project'],
      ['Median quality score', '81', 'of 100'],
      ['Agents connected now', '64', 'over MCP'],
    ]);
  });

  it('never makes a zero of a figure that is held back, missing, loading or unavailable', () => {
    const answer = monitorAnswers().product_figures;
    answer.rows = [
      { id: 'workspaces', cells: { value: null }, too_few: true },
      { id: 'versions', cells: { value: 40 } },
    ];
    expect(productFigures(answer).map((figure) => [figure.value, figure.note])).toEqual([
      ['Too few to say', ''],
      ['No count', ''],
      // Without the projects there is nothing to divide by.
      ['40', ''],
      ['No count', ''],
      ['No reading', ''],
    ]);
    expect(productFigures(undefined).every((figure) => figure.value === 'Loading…')).toBe(true);
    expect(productFigures({ ...answer, status: 'unavailable' }).every((figure) => figure.value === 'Unavailable')).toBe(true);
    // A count of nobody is a count: zero is shown when it was counted.
    answer.rows = [{ id: 'projects', cells: { value: 0 } }, { id: 'versions', cells: { value: 0 } }];
    expect(productFigures(answer).slice(1, 3).map((figure) => [figure.value, figure.note])).toEqual([
      ['0', 'one spec is one project'],
      ['0', ''],
    ]);
  });

  it('says how old a count is, and that it waits for a new one when it is old', () => {
    const answer = monitorAnswers().projects_by_format;
    expect(countAge(answer, NOW)).toEqual({ at: COUNTED_AT, seconds: 23 * 60, old: false });
    expect(countedWords(answer, NOW)).toBe('Counted 23 min ago');
    expect(countedWords(answer, COUNTED_AT + 20_000)).toBe('Counted under a minute ago');
    // A clock that is behind the server's makes no count of the future.
    expect(countAge(answer, COUNTED_AT - 5000)?.seconds).toBe(0);
    expect(countedWords({ ...answer, counted_at: NOW - 3.2 * HOUR, old: true }, NOW)).toBe(
      'Counted 3.2 h ago, waiting for a new count',
    );
    expect(countAge({ ...answer, counted_at: undefined }, NOW)).toBeNull();
    expect(countedWords(undefined, NOW)).toBe('');
  });

  it('writes the line under the figures: the age, the time, and the workspaces left out', () => {
    const answer = monitorAnswers().product_figures;
    expect(productCountLine(answer, NOW, clock)).toBe('Counted 23 min ago, at 11:37. 2 workspaces are left out of every count.');
    answer.rows!.find((row) => row.id === 'left_out')!.cells.value = 1;
    expect(productCountLine(answer, NOW, clock)).toBe('Counted 23 min ago, at 11:37. 1 workspace is left out of every count.');
    answer.rows!.find((row) => row.id === 'left_out')!.cells.value = 0;
    expect(productCountLine({ ...answer, old: true }, NOW, clock)).toBe(
      'Counted 23 min ago, at 11:37. Waiting for a new count: a run failed since, or the next one is late. The numbers are still that count’s.',
    );
    expect(productCountLine({ ...answer, counted_at: undefined }, NOW, clock)).toBe(
      'Nothing has been counted yet. The worker counts once an hour.',
    );
    expect(productCountLine(undefined, NOW, clock)).toBe('');
    expect(productCountLine({ ...answer, status: 'unavailable' }, NOW, clock)).toBe('');
    expect(productWaitingLine(answer, clock)).toMatch(/can’t be read right now\. The last count was made at 11:37\.$/);
    expect(productWaitingLine(undefined, clock)).toMatch(/can’t be read right now\.$/);
  });

  it('gives each sign-up step its share of those who signed up, and names the biggest loss', () => {
    const rows = signUpSteps(monitorAnswers().sign_up_steps);
    expect(rows.map((row) => [row.name, row.text, Math.round(row.share)])).toEqual([
      ['Signed up', '312 · 100%', 100],
      ['Imported a first spec', '221 · 71%', 71],
      ['Saw its quality score', '199 · 64%', 64],
      ['Imported a second version', '118 · 38%', 38],
      ['Connected an agent over MCP', 'Too few to say', 0],
    ]);
    expect(rows[4]).toMatchObject({ count: null, tooFew: true });
    expect(signUpLoss(rows)).toBe(
      'Most are lost between “Saw its quality score” and “Imported a second version”: 41% stop there. A step too few people took is not compared.',
    );
    expect(signUpLoss(signUpSteps(steps(200, 100, 90)))).toBe('Most are lost between “Step 1” and “Step 2”: 50% stop there.');
  });

  it('works nothing out across a step that is held back, and says when no loss can be named', () => {
    // The loss from step 1 to step 3 is not laid at a step nobody may know the number of.
    const held = signUpSteps(steps(200, null, 40, 30));
    expect(signUpLoss(held)).toBe('Most are lost between “Step 3” and “Step 4”: 25% stop there. A step too few people took is not compared.');
    expect(signUpLoss(signUpSteps(steps(200, null, 40)))).toBe(
      'No two steps next to each other are counted. A step too few people took is not compared.',
    );
    expect(signUpLoss(signUpSteps(steps(50, 50, 50)))).toBe('Nobody stopped between the steps that are counted.');
    expect(signUpLoss(signUpSteps(steps(0, 0)))).toBe('Nobody signed up in these 30 days.');
    expect(signUpLoss([])).toBe('');
    // Without the first step there is no share to name: the bars compare what is shown.
    const headless = signUpSteps(steps(null, 80, 40));
    expect(headless.map((row) => [row.text, row.share])).toEqual([
      ['Too few to say', 0],
      ['80', 100],
      ['40', 50],
    ]);
    // A step the count does not hold is no zero either.
    const missing = steps(10, 5);
    missing.rows![1].cells.people = undefined;
    expect(signUpSteps(missing)[1]).toMatchObject({ count: null, tooFew: false, text: 'No count', share: 0 });
  });

  it('draws free workspaces only where the Free plan has a project limit', () => {
    const use = freePlanUse(monitorAnswers().free_plan_use)!;
    expect(use.limit).toBe(5);
    expect(use.rows.map((row) => [row.name, row.text, row.atLimit])).toEqual([
      ['0 of 5', '44', false],
      ['1 of 5', '61', false],
      ['2 of 5', '38', false],
      ['3 of 5', '27', false],
      ['4 of 5', '19', false],
      ['5 of 5, the limit', '34', true],
    ]);
    expect(use.rows[1].share).toBe(100);
    expect(use.note).toBe('34 free workspaces have used all 5 projects. A paid plan is for them.');
    // No limit named, nothing counted, not known, not arrived: no panel.
    expect(freePlanUse(plan(undefined))).toBeNull();
    expect(freePlanUse({ ...plan(5, 1, 2), status: 'no_data' })).toBeNull();
    expect(freePlanUse({ ...plan(5, 1, 2), status: 'unavailable' })).toBeNull();
    expect(freePlanUse({ ...plan(5), limit: { value: 0, label: 'Free plan' } })).toBeNull();
    expect(freePlanUse(undefined)).toBeNull();
  });

  it('puts the workspaces at the limit in words, whether many, one, none or too few', () => {
    expect(freePlanUse(plan(2, 30, 20, 1))!.note).toBe('1 free workspace has used all 2 projects. A paid plan is for it.');
    expect(freePlanUse(plan(2, 30, 20, 0))!.note).toBe('No free workspace has used all 2 projects.');
    expect(freePlanUse(plan(1, 30, 1200))!.note).toBe('1,200 free workspaces have used the one project. A paid plan is for them.');
    const held = freePlanUse(plan(2, 30, 20, null))!;
    expect(held.note).toBe('Too few free workspaces have used all 2 projects to say how many.');
    expect(held.rows[2]).toMatchObject({ count: null, tooFew: true, text: 'Too few to say', share: 0 });
    // With a high limit the monitor API lists only the numbers in use: the limit's row may be missing.
    expect(freePlanUse({ ...plan(50, 3, 4), limit: { value: 50, label: 'Free plan' } })!.note).toBe('');
  });

  it('says in a series’ name when its count is too small to show', () => {
    const answer = monitorAnswers().active_workspaces;
    answer.series![0].too_few = true;
    expect(chartSeries(PRODUCT_PANELS[1], answer).map((series) => [series.name, series.tone])).toEqual([
      ['In the last hour (too few to say)', 'blue'],
      ['In the last day', 'emerald'],
      ['In the last 7 days', 'violet'],
    ]);
  });
});

describe('the guide', () => {
  it('names the unit and source of every panel of the page (OPS-1.11, #8182)', () => {
    const guide = readFileSync(join(__dirname, '../../apiome-docs/docs/admin/operations-dashboard.mdx'), 'utf8');
    const reference = guide.split('## Every panel: unit and source')[1].split('\n## ')[0];
    const rows = new Map(
      reference
        .split('\n')
        .filter((line) => line.startsWith('| '))
        .map((line) => line.split('|').map((cell) => cell.trim()))
        .map(([, , title, unit, source]) => [title, { unit, source }]),
    );
    for (const spec of OPERATIONS.panels) {
      const row = rows.get(spec.title);
      expect({ panel: spec.title, source: row?.source }).toEqual({ panel: spec.title, source: sourceOf(spec.source).name });
      expect(row?.unit).toBeTruthy();
    }
  });
});
