'use client';

/**
 * The Operations page (OPS-1.8, #8179): whether users are being served well now, and when that
 * changed.
 *
 * Built like `docs/mockups/ops-dashboard/index.html`, the design the owner approved on 2026-12-24:
 * a sticky bar (range, zoom, compare, a button to each section), seven key figures, then
 * **Traffic**: the health strip of seven services with its events, the response time heatmap, percentiles, requests by result, error
 * rate, error budget, requests in flight, statements per request, open streams and the slowest
 * routes. Then (OPS-1.9, #8180) **Jobs**: the queue, the worker's slots, run time, outcomes, scheduler
 * lag and failures by format and stage; and **Database**: connections, statements, locks, cache,
 * transactions, the write-ahead log and the tables. Then (OPS-1.10, #8181) **Machines and storage**:
 * processor and memory by container against its limit, the disk with its 30-day forecast, and the
 * network at the proxy; and **Safety net**: 30 nights of backups with the last practised restore,
 * certificate days left, requests refused at the proxy and sign-ins. The extended design (OPS-1.20,
 * #8193) adds requests by client, webhook deliveries, jobs whose lease ran out, and the strip of
 * alert rules with its key figure; and (OPS-1.21, #8194) transactions, checkpoints, temporary files,
 * rows read and the costliest statements to Database, and to Machines and storage what each container
 * was held back, what work waited for, the disks' response time, event loops, REST's threads and the
 * table of containers. After Traffic come (OPS-1.18, #8191) **Seen from outside**: each public
 * address as a probe on another machine finds it, the time to first byte by step, and page load and
 * the delay after a click in the visitors' browsers; and **Track record**: the last 90 days in six
 * figures, a bar a day, the deploys of each week and the incidents, whose lines are written in the
 * admin console and only shown here. Then (OPS-1.19, #8192) **Product use**: what the worker counts
 * once an hour, in five figures with the count's age; projects by format, workspaces that did
 * something, quality scores, imports by outcome, questions answered over MCP, the sign-up steps and,
 * where the Free plan has a project limit, free workspaces by projects used. Counts only, never a
 * name; while PostgreSQL does not answer the counts wait for it. A limit line is the value the
 * monitor API answers with the panel, which reads it from the installation's own settings.
 *
 * **Every panel names its source** in its header (OPS-1.22, #8195), and the last section, **Cost of
 * watching**, adds it up: the table of sources with the panels that draw from each and the numbers
 * kept of it, the metrics database's own processor, memory and disk against their budgets, and the
 * page timing itself. A panel is drawn only once it has been in view; the last figure says how many
 * were, and how long that took.
 *
 * - **Numbers** come from the monitor API through `GET /api/monitor/batch`, by panel name
 *   (`useMonitorPanels.ts`). Only the panels in view are asked for.
 * - **Charts** are the chart kit's (`components/ui/opsCharts`, #8178), under one
 *   `OpsTimeProvider`: one cursor on every chart, drag across one to zoom them all.
 * - **The address holds the view**: `?range=24h&from=…&to=…&compare=1`. A copied address opens the
 *   same range and zoom.
 * - **Live**: the view is asked for again every 15 seconds to 5 minutes, by its range; the drawing
 *   on screen stays until the new one is ready. Nothing is asked while the tab is hidden, and a
 *   zoom, being a fixed span, is not refreshed.
 * - **PostgreSQL unreachable** (OPS-1.23, #8196): asked every 15 seconds in every view. A bar says
 *   since when, the range moves to the last hour once (the others still open), and the panels
 *   PostgreSQL feeds stop at its last reading, shaded. It clears by itself.
 * - **States**: each panel says when it is loading, has no reading yet, or is unavailable; a bar
 *   under the controls says when the metrics database is down, when a service is not being
 *   collected, and when the monitor API itself did not answer.
 *
 * Read-only: nothing here changes anything but the address and the session (sign out).
 *
 * **Two dashboards share this page** (OPS-1.25, #8200): {@link MonitorDashboard} draws whichever
 * {@link DashboardPage} it is given, Operations here and Adoption in `../adoption`. A switch at the
 * start of the bar goes from one to the other. The address says which one is open
 * (`/monitor`, `/monitor/adoption`), and each keeps its own range: coming back to a dashboard opens
 * the view it was left with.
 */

import * as React from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { cn } from '@lib/utils';
import {
  ForecastChart,
  HealthStrip,
  HeatmapChart,
  MatrixChart,
  OpsTimeProvider,
  OpsTimeToolbar,
  PanelSource,
  PanelSourceContext,
  SmallMultiples,
  TimeChart,
  formatReading,
  formatTime,
  useOpsTime,
  type OpsEvent,
  type PanelSourceName,
  type ReadoutRow,
  type TimeSpan,
} from '@/app/components/ui/opsCharts';
import { buildDocsHref } from '@/app/utils/docsLinks';
import MonitorSignOutButton from '../MonitorSignOutButton';
import { Button } from '@/app/components/ui/Button';
import {
  ALERTS_PANEL,
  COLLECTORS_PANEL,
  DATABASE_CHECK_MS,
  DATABASE_PANEL,
  DISK_ACT_BY,
  KEY_FIGURES_PANEL,
  OPERATIONS,
  OPERATIONS_RANGES,
  RECORD_DAYS_PANEL,
  TIMELINE_PANEL,
  TRACK_RECORD_PANEL,
  WAITING_FOR_DATABASE,
  WATCHING_COST_PANEL,
  alignedSeries,
  answerableZoom,
  axisStart,
  chartSeries,
  countedWords,
  databaseState,
  diskToForecast,
  eventMarks,
  freePlanUse,
  onPage,
  healthRows,
  keyFigures,
  kitUnit,
  listInWords,
  matrixCounts,
  metricsDatabaseDown,
  multipleItems,
  noWorkerSince,
  panelsToAsk,
  parseView,
  productCountLine,
  productFigures,
  productWaitingLine,
  rangeMs,
  recordCoverage,
  recordFigures,
  refreshEvery,
  servicesNotCollected,
  sourceOf,
  viewSearch,
  type Dashboard,
  type DatabaseState,
  type KeyFigure,
  type OperationsView,
  type PanelAnswer,
  type PanelSpec,
  type RangeId,
} from './operationsModel';
import { ADOPTION } from '../adoption/adoptionModel';
import { ActiveDid, RetentionCohorts } from '../adoption/AdoptionPanels';
import { CostFigures, NumberSources } from './CostPanels';
import { drawLog, type DrawLog } from './costModel';
import { FreeWorkspaces, SignUpSteps } from './ProductPanels';
import { DaysOnTarget, DeploysPerWeek, Incidents } from './RecordPanels';
import { BackupNights, CertificateDays } from './SafetyPanels';
import { Containers, CostliestStatements, SlowestRoutes } from './TablePanels';
import { useInView, useMonitorPanels, type WatchSlot } from './useMonitorPanels';

/** The guide to this page, on the documentation site. */
const GUIDE_HREF = buildDocsHref('apiome-docs/docs/admin/operations-dashboard.mdx');

/** The range buttons. */
const RANGE_CHOICES = OPERATIONS_RANGES.map(({ id, label }) => ({ id, label }));

/** What a chart calls the source of the panels that stop when it does. */
const POSTGRES = 'PostgreSQL';

/** What an alert rule's level is called: as the monitor API has it, 0, 1 and 2. */
const ALERT_WORDS = ['quiet', 'warning', 'firing'] as const;

/** Room for the alert rules' names, as in the design. */
const ALERT_NAMES_WIDTH = 176;

/** What the outside probe found, by level: the monitor API's 0, 1 and 2. */
const REACHED_WORDS = ['answered in time', 'answered slowly', 'failed'] as const;

/** Room for the addresses' names, as in the design. */
const ADDRESS_NAMES_WIDTH = 70;

/** What the disk forecast says when the machine has reported no disk. */
const NO_DISK = 'No disk has been read in the last 30 days.';

/** Space between the bar and the heading it jumped to, in pixels. */
const JUMP_GAP = 8;

/**
 * The id of a section's heading: what names the section, and what its button jumps to.
 *
 * @param section The section's id.
 * @returns The heading's id.
 */
const sectionHeadingId = (section: string) => `ops-${section}-heading`;

/** The grid class of a slot, by its columns. */
const SLOT_CLASS: Readonly<Record<number, string>> = {
  3: 'ops-slot--w3',
  4: '',
  6: 'ops-slot--w6',
  8: 'ops-slot--w8',
  12: 'ops-slot--w12',
};

/** The dashboards of the monitor site, in the switch's order. */
const DASHBOARDS: readonly Dashboard[] = [OPERATIONS, ADOPTION];

/**
 * Where a dashboard's view is kept while the other one is open, so that each keeps its own range.
 *
 * @param id The dashboard's id.
 * @returns The key in the tab's own storage.
 */
const keptViewKey = (id: string) => `apiome.monitor.view.${id}`;

/** What a dashboard's figures are drawn from. */
export interface FiguresProps {
  /** Every answer the page holds. */
  answers: Readonly<Record<string, PanelAnswer>>;
  /** When the page last asked, in epoch milliseconds. */
  now: number;
  /** PostgreSQL does not answer. */
  waiting: boolean;
  /** IANA zone the times are written in (default the reader's own). */
  timeZone?: string;
}

/** One dashboard as a page: its panels, its words, and what is its own. */
export interface DashboardPage {
  /** Its sections and panels, and what each is asked for with. */
  dashboard: Dashboard;
  /** The page's heading. */
  title: string;
  /** What the page is for, under the heading. */
  lede: string;
  /** The guide to this page, on the documentation site. */
  guideHref: string;
  /** The figures above the charts. */
  figures: (props: FiguresProps) => React.ReactNode;
  /**
   * When PostgreSQL stops answering, show the last hour first. That is where an outage is read on
   * Operations; Adoption's numbers move by the week, and its range stays.
   */
  lastHourOnOutage: boolean;
  /** What the bar says of this page while PostgreSQL does not answer, after since when. */
  outageWords: string;
}

/** The Operations dashboard as a page. */
const OPERATIONS_PAGE: DashboardPage = {
  dashboard: OPERATIONS,
  title: 'Apiome operations',
  lede: 'Whether users are being served well now, and when that changed. Point at any chart to read every chart at that moment. Drag across one to zoom. Read-only.',
  guideHref: GUIDE_HREF,
  figures: ({ answers }) => (
    <FigureTiles
      label="Key figures"
      figures={keyFigures(answers[KEY_FIGURES_PANEL], answers[ALERTS_PANEL])}
      testId="monitor-key-figures"
    />
  ),
  lastHourOnOutage: true,
  outageWords:
    'These graphs come from the separate metrics database, so they keep working: the last hour is shown first, and the longer ranges still open. The panels PostgreSQL feeds stop at its last reading, and the track record and the product-use counts wait for it.',
};

/**
 * The Operations page.
 *
 * @param props.timeZone IANA zone the times are written in (default the reader's own). The page
 *   never sets it: it is for a drawing that must be the same on every machine, such as the docs
 *   fixture.
 * @returns The page.
 */
export default function OperationsDashboard({ timeZone }: { timeZone?: string } = {}) {
  return <MonitorDashboard page={OPERATIONS_PAGE} timeZone={timeZone} />;
}

/**
 * A dashboard of the monitor site.
 *
 * The view is read from the address once the page is in the browser: times are shown in the
 * reader's own time zone, which the server does not know.
 *
 * @param props.page The dashboard to draw.
 * @param props.timeZone IANA zone the times are written in (default the reader's own).
 * @returns The page.
 */
export function MonitorDashboard({ page, timeZone }: { page: DashboardPage; timeZone?: string }) {
  const [opened, setOpened] = React.useState<{ view: OperationsView; at: number; named: boolean } | null>(null);
  const opensOn = page.dashboard.opensOn;
  React.useEffect(() => {
    const at = Date.now();
    const address = new URLSearchParams(window.location.search);
    const view = parseView(address, at, opensOn);
    setOpened({ view, at, named: address.has('range') || view.zoom !== null });
  }, [opensOn]);

  return (
    <div className="ops-page" data-testid="monitor-site" data-dashboard={page.dashboard.id}>
      <header className="ops-page__header">
        <div className="ops-page__heading">
          <h1 className="ops-page__title">{page.title}</h1>
          <p className="ops-page__lede">{page.lede}</p>
        </div>
        <a className="ops-page__guide" href={page.guideHref} target="_blank" rel="noreferrer">
          How to read this page
        </a>
        <MonitorSignOutButton />
      </header>
      {opened ? (
        <Operations page={page} opened={opened.view} openedAt={opened.at} named={opened.named} timeZone={timeZone} />
      ) : (
        <p className="ops-page__opening" role="status" data-testid="monitor-opening">
          Opening the dashboard…
        </p>
      )}
    </div>
  );
}

/**
 * The switch between the dashboards: a link to each, the open one marked.
 *
 * A link to the other dashboard carries the view it was left with in this tab, so that each keeps
 * its own range. Without one it is the plain address, and that dashboard opens on its own range.
 *
 * @param props.open The dashboard on screen.
 * @returns The switch.
 */
function DashboardSwitch({ open }: { open: Dashboard }) {
  const [kept, setKept] = React.useState<Readonly<Record<string, string>>>({});
  React.useEffect(() => {
    const found: Record<string, string> = {};
    for (const each of DASHBOARDS) {
      try {
        const search = window.sessionStorage.getItem(keptViewKey(each.id));
        // Only a query this page wrote: never an address from somewhere else.
        if (search && search.startsWith('?')) found[each.id] = search;
      } catch {
        // No storage (a private window that refuses it): every dashboard opens on its own range.
      }
    }
    setKept(found);
  }, []);
  return (
    <div className="ops-page__views" role="group" aria-label="Dashboard" data-testid="monitor-dashboards">
      {DASHBOARDS.map((each) => {
        const here = each.id === open.id;
        return (
          <Button key={each.id} asChild size="sm" variant={here ? 'primary' : 'ghost'}>
            <Link
              href={here ? each.path : `${each.path}${kept[each.id] ?? ''}`}
              aria-current={here ? 'page' : undefined}
              data-dashboard={each.id}
            >
              {each.name}
            </Link>
          </Button>
        );
      })}
    </div>
  );
}

/**
 * The page once its view is known: the bar, the key figures and the sections.
 *
 * @param props.page The dashboard to draw.
 * @param props.opened The view the address held.
 * @param props.openedAt When the page opened, in epoch milliseconds.
 * @param props.named The address named a range or a zoom: somebody asked for that time.
 * @param props.timeZone IANA zone the times are written in (default the reader's own).
 * @returns Everything under the header.
 */
function Operations({
  page,
  opened,
  openedAt,
  named,
  timeZone,
}: {
  page: DashboardPage;
  opened: OperationsView;
  openedAt: number;
  named: boolean;
  timeZone?: string;
}) {
  const router = useRouter();
  const of = page.dashboard;
  const [view, setView] = React.useState(opened);
  const [now, setNow] = React.useState(openedAt);
  const [beat, setBeat] = React.useState(0);
  const [databaseBeat, setDatabaseBeat] = React.useState(0);
  const [inView, watch] = useInView();
  const bar = React.useRef<HTMLElement | null>(null);
  const names = React.useMemo(() => panelsToAsk(inView, of), [inView, of]);
  // A panel is drawn once it has been in view, and stays drawn after: one that only another panel
  // draws from is asked for, but not drawn before its own turn.
  const [seen, setSeen] = React.useState<ReadonlySet<string>>(inView);
  if ([...inView].some((id) => !seen.has(id))) setSeen(new Set([...seen, ...inView]));
  const [log] = React.useState(drawLog);
  const { answers, stale, problem, answeredAt } = useMonitorPanels(view, names, beat, databaseBeat, of);

  // The address follows the view, without a history entry for every drag. The view is kept for
  // this tab as well: the switch comes back to it.
  React.useEffect(() => {
    const search = viewSearch(view, of.opensOn);
    const address = `${window.location.pathname}${search}${window.location.hash}`;
    if (address !== `${window.location.pathname}${window.location.search}${window.location.hash}`) {
      window.history.replaceState(window.history.state, '', address);
    }
    try {
      window.sessionStorage.setItem(keptViewKey(of.id), search);
    } catch {
      // No storage: the other dashboard's link is the plain address.
    }
  }, [view, of]);

  // Back and forward open the view their address holds.
  React.useEffect(() => {
    const onPop = () => {
      const at = Date.now();
      setNow(at);
      setView(parseView(new URLSearchParams(window.location.search), at, of.opensOn));
    };
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, [of]);

  // Live refresh: a beat every so often while the tab is on screen, and one when it comes back.
  // Whether PostgreSQL answers is asked at every tick, in every view.
  const every = refreshEvery(view);
  React.useEffect(() => {
    let timer: ReturnType<typeof setInterval> | null = null;
    let waited = 0;
    const refresh = () => {
      waited = 0;
      if (every === null) return;
      setNow(Date.now());
      setBeat((count) => count + 1);
    };
    const tick = () => {
      setDatabaseBeat((count) => count + 1);
      waited += DATABASE_CHECK_MS;
      if (every !== null && waited >= every) refresh();
    };
    const start = () => {
      if (timer === null && document.visibilityState !== 'hidden') timer = setInterval(tick, DATABASE_CHECK_MS);
    };
    const stop = () => {
      if (timer !== null) clearInterval(timer);
      timer = null;
    };
    const onVisibility = () => {
      stop();
      if (document.visibilityState !== 'hidden') {
        setDatabaseBeat((count) => count + 1);
        refresh();
        start();
      }
    };
    start();
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      stop();
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [every]);

  // A session that ended (signed out elsewhere, or eight hours old) goes back to the password.
  React.useEffect(() => {
    if (problem === 'signed_out') router.refresh();
  }, [problem, router]);

  const range = React.useMemo<TimeSpan>(() => [now - rangeMs(view.range), now], [now, view.range]);

  // PostgreSQL stopped answering, or answers again: everything is asked for anew, and an outage
  // shows the last hour first. Once: a range chosen after that is the reader's.
  const databaseAnswer = answers[DATABASE_PANEL];
  const [database, setDatabase] = React.useState<DatabaseState | null>(null);
  const known = React.useRef<DatabaseState | null>(null);
  React.useEffect(() => {
    const state = databaseState(databaseAnswer);
    if (!state) return;
    const before = known.current;
    known.current = state;
    setDatabase(state);
    if (state.answers === (before?.answers ?? true)) return;
    setNow(Date.now());
    setBeat((count) => count + 1);
    if (page.lastHourOnOutage && !state.answers && (before || !named)) {
      setView((current) => ({ ...current, range: '1h', zoom: null }));
    }
  }, [databaseAnswer, named, page.lastHourOnOutage]);
  const postgresDown = database !== null && !database.answers;

  // The marks come from PostgreSQL: while it does not answer, those known before stay.
  const timeline = answers[TIMELINE_PANEL];
  const [marks, setMarks] = React.useState<OpsEvent[]>([]);
  React.useEffect(() => {
    if (timeline && timeline.status !== 'unavailable') setMarks(eventMarks(timeline));
  }, [timeline]);
  const marksKept = postgresDown && marks.length > 0;
  const marksMissing = timeline?.status === 'unavailable' && !marksKept;
  const events = React.useMemo(() => (marksMissing ? [] : marks), [marksMissing, marks]);

  const onRange = React.useCallback((id: string) => {
    setNow(Date.now());
    setView((current) => ({ ...current, range: id as RangeId, zoom: null }));
  }, []);
  const onZoom = React.useCallback((zoom: TimeSpan | null) => {
    const at = Date.now();
    if (!zoom) setNow(at);
    setView((current) => ({ ...current, zoom: answerableZoom(zoom, at) }));
  }, []);
  const onCompare = React.useCallback((compare: boolean) => {
    setView((current) => ({ ...current, compare }));
  }, []);

  // The bar stays at the top, and is taller where it wraps or carries a banner: the heading stops
  // under it. The focus goes along, so the keyboard carries on from the section.
  const onJump = React.useCallback((id: string) => {
    const heading = document.getElementById(sectionHeadingId(id));
    if (!heading) return;
    if (bar.current) heading.style.scrollMarginTop = `${bar.current.offsetHeight + JUMP_GAP}px`;
    heading.scrollIntoView();
    heading.focus({ preventScroll: true });
  }, []);

  const notCollected = servicesNotCollected(answers[COLLECTORS_PANEL]);
  const databaseDown = metricsDatabaseDown(of.metricsPanels.map((name) => answers[name]));
  const clock = (t: number) => formatTime(t, 0, timeZone);

  return (
    <OpsTimeProvider
      range={range}
      events={events}
      zoom={view.zoom}
      onZoomChange={onZoom}
      compare={view.compare}
      onCompareChange={onCompare}
      timeZone={timeZone}
    >
      <nav ref={bar} className="ops-page__nav" aria-label="Dashboard controls">
        <DashboardSwitch open={of} />
        <OpsTimeToolbar ranges={RANGE_CHOICES} selected={view.range} onRange={onRange} />
        <span className="ops-page__live" data-testid="monitor-live">
          {view.zoom
            ? 'Zoomed: not refreshing'
            : answeredAt
              ? `Live, updated ${clock(answeredAt)}`
              : 'Live'}
        </span>
        <div className="ops-page__jump" role="group" aria-label="Go to section">
          {of.sections.map((section) => (
            <Button key={section.id} size="sm" variant="ghost" onClick={() => onJump(section.id)}>
              {section.title}
            </Button>
          ))}
        </div>
        {problem === 'unreachable' ? (
          <p className="ops-page__banner ops-page__banner--down" role="status" data-testid="monitor-unreachable">
            The monitor API did not answer.{' '}
            {answeredAt ? `What is drawn was read at ${clock(answeredAt)}. ` : ''}The page keeps trying.
          </p>
        ) : databaseDown ? (
          <p className="ops-page__banner ops-page__banner--down" role="status" data-testid="monitor-database-down">
            {databaseDown} Nothing can be drawn until it does. The page keeps trying.
          </p>
        ) : postgresDown ? (
          <p className="ops-page__banner ops-page__banner--down" role="status" data-testid="monitor-postgres-down">
            <strong>
              Database unreachable
              {database.since === null ? '' : ` since ${formatTime(database.since, now - database.since, timeZone)}`}.
            </strong>{' '}
            {page.outageWords}
          </p>
        ) : null}
        {!databaseDown && notCollected.length > 0 ? (
          <p className="ops-page__banner" role="status" data-testid="monitor-not-collected">
            {listInWords(notCollected)} {notCollected.length === 1 ? 'is' : 'are'} not being collected: the metrics
            database gets no answer from {notCollected.length === 1 ? 'it' : 'them'}. What{' '}
            {notCollected.length === 1 ? 'it publishes' : 'they publish'} shows a gap until it does.
          </p>
        ) : null}
        {marksMissing ? (
          <p className="ops-page__banner" role="status" data-testid="monitor-timeline-unavailable">
            Deploys and changes are not marked on the charts. {timeline?.detail ?? 'PostgreSQL did not answer.'}
          </p>
        ) : null}
      </nav>

      <main className="ops-page__main">
        <Slot id={of.figures} watch={watch} busy={stale.has(of.figures)} bare>
          {page.figures({ answers, now, waiting: postgresDown, timeZone })}
        </Slot>

        {of.sections.map((section) => (
          <section
            key={section.id}
            aria-labelledby={sectionHeadingId(section.id)}
            data-testid={`monitor-${section.id}`}
          >
            <h2 id={sectionHeadingId(section.id)} className="ops-page__section" tabIndex={-1}>
              {section.title} <small>{section.about}</small>
            </h2>
            {section.figures ? (
              <Slot id={section.figures} watch={watch} busy={stale.has(section.figures)} bare>
                {section.figures === TRACK_RECORD_PANEL ? (
                  <RecordFigures answer={answers[section.figures]} days={answers[RECORD_DAYS_PANEL]} />
                ) : section.figures === WATCHING_COST_PANEL ? (
                  <CostFigures
                    answer={answers[section.figures]}
                    dashboards={DASHBOARDS}
                    onPage={of.panels.filter((spec) => onPage(spec, answers[spec.id])).length}
                    log={log}
                  />
                ) : (
                  <ProductFigures
                    answer={answers[section.figures]}
                    now={now}
                    waiting={postgresDown}
                    timeZone={timeZone}
                  />
                )}
              </Slot>
            ) : null}
            <div className="ops-grid">
              {section.panels.map((spec) =>
                // Where the Free plan has no project limit, or no hosting bill is set, the panel is
                // not on the page at all, and it is not there before its answer says otherwise.
                !onPage(spec, answers[spec.id]) ? null : (
                  <Slot
                    key={spec.id}
                    id={spec.id}
                    watch={watch}
                    busy={stale.has(spec.id)}
                    className={SLOT_CLASS[spec.span]}
                  >
                    <Drawn
                      spec={spec}
                      answers={answers}
                      inView={seen.has(spec.id)}
                      clock={clock}
                      now={now}
                      waiting={postgresDown}
                      log={log}
                    />
                  </Slot>
                ),
              )}
            </div>
          </section>
        ))}
      </main>
    </OpsTimeProvider>
  );
}

/**
 * A panel's place in the page: what is watched for coming into view.
 *
 * It keeps its place whatever is inside (a chart, or the words for no data), so the page does not
 * jump as panels arrive. While a newer answer is on its way it is `aria-busy` and the drawing
 * stays.
 *
 * @param props.id The panel's name.
 * @param props.watch Starts watching the slot.
 * @param props.busy A newer answer is on its way.
 * @param props.bare Not a grid item (the key figures).
 * @param props.className Its grid class.
 * @param props.children The panel.
 * @returns The slot.
 */
function Slot({
  id,
  watch,
  busy,
  bare = false,
  className,
  children,
}: {
  id: string;
  watch: WatchSlot;
  busy: boolean;
  bare?: boolean;
  className?: string;
  children: React.ReactNode;
}) {
  const ref = React.useRef<HTMLDivElement | null>(null);
  React.useEffect(() => (ref.current ? watch(id, ref.current) : undefined), [id, watch]);
  return (
    <div
      ref={ref}
      className={cn(!bare && 'ops-slot', className)}
      data-panel={id}
      data-busy={busy || undefined}
      aria-busy={busy}
    >
      {children}
    </div>
  );
}

/** When working out a panel's drawing started, and how long it took: written while it is drawn. */
interface DrawClock {
  from: number;
  took: number;
}

/**
 * Starts a panel's clock. Drawn just before the panel, and again whenever the panel's answer is
 * another one.
 *
 * @param props.clock The panel's clock.
 * @param props.of What the panel is drawn from: the mark is drawn again with it.
 * @returns Nothing to see.
 */
function DrawStart({ clock }: { clock: DrawClock; of: unknown }) {
  'use no memo';
  clock.from = performance.now();
  return null;
}

/**
 * Stops a panel's clock. Drawn just after the panel: what passed since {@link DrawStart} is the
 * time it took to work out the panel's drawing.
 *
 * @param props.clock The panel's clock.
 * @param props.of What the panel is drawn from: the mark is drawn again with it.
 * @returns Nothing to see.
 */
function DrawEnd({ clock }: { clock: DrawClock; of: unknown }) {
  'use no memo';
  clock.took = performance.now() - clock.from;
  return null;
}

/**
 * A panel with its source named, drawn once it has been in view, and timed (OPS-1.22, #8195).
 *
 * Out of view and never seen, the panel is its placeholder: nothing is drawn from an answer that
 * arrived for another panel's sake. Each drawing from a new answer is timed and written to the
 * page's record, which the last section's figure reads.
 *
 * @param props.spec The panel.
 * @param props.answers Every answer the page holds.
 * @param props.inView The panel's slot is, or has been, in view.
 * @param props.clock Writes a time as the rest of the page does.
 * @param props.now When the page last asked, in epoch milliseconds.
 * @param props.waiting PostgreSQL does not answer.
 * @param props.log The page's record of its own drawing.
 * @returns The panel.
 */
function Drawn({
  spec,
  answers,
  inView,
  clock,
  now,
  waiting,
  log,
}: {
  spec: PanelSpec;
  answers: Readonly<Record<string, PanelAnswer>>;
  inView: boolean;
  clock: (t: number) => string;
  now: number;
  waiting: boolean;
  log: DrawLog;
}) {
  const source = React.useMemo<PanelSourceName>(() => {
    const { id, name, what } = sourceOf(spec.source);
    return { id, name, note: what };
  }, [spec.source]);
  const shown = React.useMemo(() => (inView ? answers : {}), [inView, answers]);
  const answer = shown[spec.id];
  const [timer] = React.useState<DrawClock>(() => ({ from: 0, took: 0 }));
  React.useLayoutEffect(() => {
    if (answer) log.record(spec.id, timer.took);
  }, [answer, log, spec.id, timer]);
  return (
    <PanelSourceContext.Provider value={source}>
      <DrawStart clock={timer} of={answer} />
      <Panel spec={spec} answers={shown} clock={clock} now={now} waiting={waiting} />
      <DrawEnd clock={timer} of={answer} />
    </PanelSourceContext.Provider>
  );
}

/**
 * Figures as tiles: the seven above the charts, the track record's six and product use's five.
 *
 * @param props.label What the figures are, for a reader who cannot see where they stand.
 * @param props.figures The figures.
 * @param props.testId `data-testid` of the tiles.
 * @returns The tiles.
 */
export function FigureTiles({ label, figures, testId }: { label: string; figures: readonly KeyFigure[]; testId: string }) {
  return (
    <dl className="ops-kpi" aria-label={label} data-testid={testId}>
      {figures.map((figure) => (
        <div key={figure.id} className="ops-kpi__tile" data-figure={figure.id}>
          <dt className="ops-kpi__label">{figure.label}</dt>
          <dd className="ops-kpi__value">{figure.value}</dd>
          {figure.note ? <dd className="ops-kpi__note">{figure.note}</dd> : null}
        </div>
      ))}
    </dl>
  );
}

/**
 * The track record's figures, and how many days they cover while that is not all 90.
 *
 * @param props.answer The `track_record` panel's answer, or `undefined` before it arrives.
 * @param props.days The `days_on_target` panel's answer, or `undefined` before it arrives.
 * @returns The tiles and the line under them.
 */
function RecordFigures({ answer, days }: { answer: PanelAnswer | undefined; days: PanelAnswer | undefined }) {
  const coverage = recordCoverage(days);
  return (
    <>
      <FigureTiles label="Track record figures" figures={recordFigures(answer)} testId="monitor-record-figures" />
      {coverage ? (
        <p className="ops-kpi__coverage" data-testid="monitor-record-coverage">
          {coverage}
        </p>
      ) : null}
    </>
  );
}

/**
 * Product use's five figures, and under them how old the count is.
 *
 * While PostgreSQL does not answer there are no figures: the counts wait for it, and the line says
 * so, with the time of the last count. A figure is never shown as zero for want of one.
 *
 * @param props.answer The `product_figures` panel's answer, or `undefined` before it arrives.
 * @param props.now When the page last asked, in epoch milliseconds.
 * @param props.waiting PostgreSQL does not answer.
 * @param props.timeZone IANA zone the times are written in (default the reader's own).
 * @returns The tiles and the line under them, or the line alone.
 */
function ProductFigures({
  answer,
  now,
  waiting,
  timeZone,
}: {
  answer: PanelAnswer | undefined;
  now: number;
  waiting: boolean;
  timeZone?: string;
}) {
  // A count older than a day has its date beside its time.
  const clock = (t: number) => formatTime(t, now - t, timeZone);
  if (waiting) {
    return (
      <p className="ops-kpi__coverage" role="status" data-testid="monitor-product-waiting">
        {productWaitingLine(answer, clock)}
      </p>
    );
  }
  const line = productCountLine(answer, now, clock);
  return (
    <>
      <FigureTiles label="Product use figures" figures={productFigures(answer)} testId="monitor-product-figures" />
      {line ? (
        <p className="ops-kpi__coverage" data-testid="monitor-product-counted" data-old={answer?.old || undefined}>
          {line}
        </p>
      ) : null}
    </>
  );
}

/**
 * One panel of a section: its chart, or the words for why there is none.
 *
 * @param props.spec The panel.
 * @param props.answers Every answer the page holds (a panel may draw from another's).
 * @param props.clock Writes a time as the rest of the page does.
 * @param props.now When the page last asked, in epoch milliseconds.
 * @param props.waiting PostgreSQL does not answer: what is counted from its tables waits for it.
 * @returns The panel.
 */
function Panel({
  spec,
  answers,
  clock,
  now,
  waiting,
}: {
  spec: PanelSpec;
  answers: Readonly<Record<string, PanelAnswer>>;
  clock: (t: number) => string;
  now: number;
  waiting: boolean;
}) {
  const answer = answers[spec.id];
  const testId = `monitor-panel-${spec.id}`;
  const errors = answers.error_rate;
  const latency = answers.latency_percentiles;
  const { span, timeZone } = useOpsTime();

  // The health strip's readout adds what REST answered at that moment.
  const more = React.useMemo(() => {
    if (spec.draw !== 'strip') return undefined;
    const failed = alignedSeries(answer?.times, errors, '5xx');
    const p99 = alignedSeries(answer?.times, latency, 'p99');
    if (!failed && !p99) return undefined;
    return (i: number): ReadoutRow[] => [
      ...(failed ? [{ name: '5xx', value: formatReading('pct', failed[i]) }] : []),
      ...(p99 ? [{ name: 'REST p99', value: formatReading('ms', p99[i]) }] : []),
    ];
  }, [spec.draw, answer?.times, errors, latency]);

  if (spec.counted && waiting) {
    return (
      <PanelWords spec={spec} state="waiting" testId={testId}>
        {WAITING_FOR_DATABASE}
      </PanelWords>
    );
  }
  if (!answer) {
    return (
      <PanelWords spec={spec} state="loading" testId={testId}>
        Loading…
      </PanelWords>
    );
  }
  // The table of sources is the page's own: without a count it still says what each source is.
  if (spec.draw === 'sources') {
    return <NumberSources title={spec.title} dashboards={DASHBOARDS} answer={answer} testId={testId} />;
  }
  if (answer.status === 'unavailable') {
    return (
      <PanelWords spec={spec} state="unavailable" testId={testId}>
        Unavailable. {answer.detail ?? 'Its source did not answer.'}
      </PanelWords>
    );
  }
  // Set while PostgreSQL does not answer, on the panels it feeds: a chart is drawn up to there and
  // shaded after, also when nothing of the range was read.
  const stopped = answer.stopped_at === undefined ? undefined : { at: answer.stopped_at, source: POSTGRES };
  if (answer.status === 'no_data' && stopped && !(spec.draw === 'chart' && answer.times?.length)) {
    return (
      <PanelWords spec={spec} state="no-data" testId={testId}>
        No readings: {POSTGRES} has not answered since{' '}
        {formatTime(stopped.at, Math.max(span[1] - span[0], span[1] - stopped.at), timeZone)}.
      </PanelWords>
    );
  }
  if (answer.status === 'no_data' && !stopped) {
    return (
      <PanelWords spec={spec} state="no-data" testId={testId}>
        {spec.empty ??
          (spec.draw === 'backups'
            ? 'No backup yet. The nights appear here once the first backup is taken.'
            : spec.draw === 'certificates'
              ? 'No certificate is being read. They appear here once the proxy holds one.'
              : spec.draw === 'forecast'
                ? NO_DISK
                : 'No readings in this range yet. They appear here once the services have been collected.')}
      </PanelWords>
    );
  }

  const times = answer.times ?? [];
  switch (spec.draw) {
    case 'strip':
      return <HealthStrip title={spec.title} times={times} rows={healthRows(answer)} more={more} testId={testId} />;
    case 'alerts':
      // The events are listed under the health strip; here they are only marked.
      return (
        <HealthStrip
          title={spec.title}
          times={times}
          rows={healthRows(answer)}
          words={ALERT_WORDS}
          calm
          labelWidth={ALERT_NAMES_WIDTH}
          listEvents={false}
          testId={testId}
        />
      );
    case 'reachable':
      return (
        <HealthStrip
          title={spec.title}
          times={times}
          rows={healthRows(answer)}
          words={REACHED_WORDS}
          labelWidth={ADDRESS_NAMES_WIDTH}
          listEvents={false}
          span={spec.span}
          testId={testId}
        />
      );
    case 'heatmap': {
      const p99 = alignedSeries(answer.times, latency, 'p99');
      return (
        <HeatmapChart
          title={spec.title}
          times={times}
          uppers={answer.uppers ?? []}
          counts={answer.counts ?? []}
          overlay={p99 ? { name: 'p99', values: p99 } : undefined}
          height={spec.height}
          span={spec.span}
          testId={testId}
        />
      );
    }
    case 'routes':
      return <SlowestRoutes title={spec.title} answer={answer} testId={testId} />;
    case 'statements':
      return <CostliestStatements title={spec.title} answer={answer} testId={testId} />;
    case 'containers':
      return <Containers title={spec.title} answer={answer} testId={testId} />;
    case 'matrix': {
      const matrix = matrixCounts(answer);
      return matrix.rows.length > 0 ? (
        <MatrixChart title={spec.title} {...matrix} span={spec.span} testId={testId} />
      ) : (
        <PanelWords spec={spec} state="nothing" testId={testId}>
          No import or export failed in this range.
        </PanelWords>
      );
    }
    case 'multiples':
      return <SmallMultiples title={spec.title} times={times} items={multipleItems(answer)} span={spec.span} testId={testId} />;
    case 'forecast': {
      const disk = diskToForecast(answer);
      return disk ? (
        <ForecastChart
          title={spec.title}
          source={disk.why}
          times={times}
          values={disk.values}
          threshold={{ value: DISK_ACT_BY, label: 'Act by' }}
          height={spec.height}
          span={spec.span}
          testId={testId}
        />
      ) : (
        <PanelWords spec={spec} state="no-data" testId={testId}>
          {NO_DISK}
        </PanelWords>
      );
    }
    case 'backups':
      return <BackupNights title={spec.title} answer={answer} now={now} span={spec.span} testId={testId} />;
    case 'days':
      return <DaysOnTarget title={spec.title} answer={answer} span={spec.span} testId={testId} />;
    case 'deploys':
      return <DeploysPerWeek title={spec.title} answer={answer} span={spec.span} testId={testId} />;
    case 'incidents':
      return answer.rows?.length ? (
        <Incidents title={spec.title} answer={answer} now={now} testId={testId} />
      ) : (
        <PanelWords spec={spec} state="nothing" testId={testId}>
          No incident in the last 90 days.
        </PanelWords>
      );
    case 'certificates':
      return <CertificateDays title={spec.title} answer={answer} span={spec.span} testId={testId} />;
    case 'steps':
      return <SignUpSteps title={spec.title} answer={answer} now={now} span={spec.span} testId={testId} />;
    case 'cohorts':
      return <RetentionCohorts title={spec.title} answer={answer} now={now} span={spec.span} testId={testId} />;
    case 'did':
      return <ActiveDid title={spec.title} answer={answer} now={now} span={spec.span} testId={testId} />;
    case 'plan': {
      const use = freePlanUse(answer);
      return use ? (
        <FreeWorkspaces title={spec.title} use={use} answer={answer} now={now} span={spec.span} testId={testId} />
      ) : null;
    }
    default: {
      const silentSince = spec.id === 'worker_slots_in_use' ? noWorkerSince(answer) : null;
      const source = spec.counted
        ? countedWords(answer, now) || undefined
        : silentSince === null
          ? undefined
          : `No worker since ${clock(silentSince)}`;
      return (
        <TimeChart
          title={spec.title}
          source={source}
          kind={answer.chart === 'stack' ? 'stack' : 'line'}
          times={times}
          series={chartSeries(spec, answer)}
          unit={kitUnit(answer.unit)}
          height={spec.height}
          min={axisStart(spec, answer)}
          max={spec.max}
          limit={answer.limit}
          stopped={stopped}
          span={spec.span}
          testId={testId}
        />
      );
    }
  }
}

/**
 * A panel that has words instead of a chart: loading, no reading yet, nothing to count, waiting for
 * PostgreSQL, or unavailable.
 *
 * @param props.spec The panel.
 * @param props.state Which of the five.
 * @param props.testId `data-testid` of the panel.
 * @param props.children The words.
 * @returns The panel, as tall as its chart will be.
 */
function PanelWords({
  spec,
  state,
  testId,
  children,
}: {
  spec: PanelSpec;
  state: 'loading' | 'no-data' | 'nothing' | 'waiting' | 'unavailable';
  testId: string;
  children: React.ReactNode;
}) {
  const headingId = React.useId();
  return (
    <section className="ops-panel" aria-labelledby={headingId} data-testid={testId} data-state={state}>
      <header className="ops-panel__header">
        <h3 id={headingId} className="ops-panel__title">
          {spec.title}
        </h3>
        <PanelSource />
      </header>
      <p
        className={cn('ops-state', `ops-state--${state}`)}
        style={{ minHeight: spec.room }}
        role={state === 'loading' ? undefined : 'status'}
      >
        {children}
      </p>
    </section>
  );
}
