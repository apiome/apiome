'use client';

/**
 * Operations charts — live gallery (OPS-1.7, #8178).
 *
 * `/design-system/ops-charts`: every chart of `components/ui/opsCharts` on sample data, laid out
 * like `docs/mockups/ops-dashboard/index.html` (the design the owner approved on 2026-12-24) so the
 * two can be compared side by side, in every theme (the switchers under the title).
 *
 * It is also where two of the ticket's acceptance criteria are checked in a real browser:
 *
 * - **"The cursor keeps up (under 16 ms a frame) with 30 panels of 300 points, measured."** The
 *   last section draws 30 panels of 300 points and **Measure** sweeps the cursor across them,
 *   timing each move from the store to the laid-out page (`e2e/ops-charts.spec.ts` reads it).
 * - **"The accessibility checks pass on the gallery."** The route is in the a11y gate's ledger
 *   (`e2e/a11y/routes.ts`).
 *
 * No session and no data: it renders signed out, like every `/design-system` gallery.
 */

import * as React from 'react';
import { flushSync } from 'react-dom';
import { Badge, Button } from '@/app/components/ui';
import {
  createCursorStore,
  ForecastChart,
  formatReading,
  HealthStrip,
  HeatmapChart,
  MatrixChart,
  OpsTimeProvider,
  OpsTimeToolbar,
  SmallMultiples,
  TimeChart,
  useCursor,
  useOpsTime,
  type CursorStore,
} from '@/app/components/ui/opsCharts';
import PreferenceAxes from '../PreferenceAxes';
import {
  DISK_HISTORY,
  FAILURE_MATRIX,
  GALLERY_EVENTS,
  GALLERY_NOW,
  GALLERY_RANGES,
  LATENCY_BUCKETS,
  gallerySample,
  stressSeries,
  type GalleryRangeId,
} from './sampleData';

/** The range buttons. */
const RANGE_CHOICES = (Object.keys(GALLERY_RANGES) as GalleryRangeId[]).map((id) => ({ id, label: id }));

/** How many cursor moves one measurement makes. */
const SWEEP_FRAMES = 120;

/** The frame budget the ticket sets: one frame at 60 Hz. */
const FRAME_BUDGET_MS = 16;

/**
 * A section of the gallery: a heading, a note, and a grid of panels.
 *
 * @param props.id Anchor and test id.
 * @param props.title Heading.
 * @param props.note What it shows.
 * @param props.children Panels.
 * @returns The section.
 */
function GallerySection({ id, title, note, children }: { id: string; title: string; note: string; children: React.ReactNode }) {
  return (
    <section className="flex scroll-mt-16 flex-col gap-2" aria-labelledby={`${id}-heading`} data-testid={id}>
      <h2 id={`${id}-heading`} className="text-lg font-semibold text-fg">
        {title}
      </h2>
      <p className="max-w-[80ch] text-sm text-fg-muted">{note}</p>
      <div className="ops-grid">{children}</div>
    </section>
  );
}

/** A measurement: the slowest and the middle move, in ms. */
interface Measurement {
  worst: number;
  median: number;
  frames: number;
}

/**
 * Wait for the next frame.
 *
 * @returns A promise that resolves on the next animation frame.
 */
function nextFrame(): Promise<void> {
  return new Promise((resolve) => requestAnimationFrame(() => resolve()));
}

/**
 * Sweep the cursor across the span and time each move: store → React render → commit → layout.
 *
 * Each move is made in `flushSync`, so React draws it before returning, and then the page's
 * layout is read, which makes the browser do the style and layout work the move caused. The time
 * is taken around both. A frame is given back between moves, so the browser paints as it would
 * under a moving pointer.
 *
 * @param store The cursor store.
 * @param span The span to sweep.
 * @returns The measurement.
 */
async function sweepCursor(store: CursorStore, span: readonly [number, number]): Promise<Measurement> {
  const durations: number[] = [];
  for (let k = 0; k <= SWEEP_FRAMES; k++) {
    await nextFrame();
    const t = span[0] + ((span[1] - span[0]) * k) / SWEEP_FRAMES;
    const start = performance.now();
    flushSync(() => store.set({ t, source: 'ops-sweep', viaKeyboard: false }));
    void document.body.offsetHeight;
    durations.push(performance.now() - start);
  }
  store.set({ t: null, source: null, viaKeyboard: false });
  const sorted = [...durations].sort((a, b) => a - b);
  return { worst: sorted[sorted.length - 1], median: sorted[sorted.length >> 1], frames: durations.length };
}

/**
 * The live meter: how long the last cursor move took to render, from the store to commit.
 *
 * It subscribes to the cursor like every chart does and sits after them, so its layout effect
 * runs once every chart's cursor has been committed.
 *
 * @param props.store The cursor store.
 * @returns The reading.
 */
function LiveMeter({ store }: { store: CursorStore }) {
  const { t } = useCursor();
  const [last, setLast] = React.useState<number | null>(null);
  React.useLayoutEffect(() => {
    if (t === null) return;
    setLast(performance.now() - store.lastSetAt());
  }, [t, store]);
  return (
    <span className="text-sm text-fg-muted">
      Last move, pointer: {last === null ? 'point at a chart' : `${last.toFixed(1)} ms to commit`}
    </span>
  );
}

/**
 * The stress test: 30 panels of 300 points and a measured sweep of the cursor across them.
 *
 * @param props.store The cursor store.
 * @param props.width The range's width.
 * @returns The section.
 */
function StressSection({ store, width }: { store: CursorStore; width: number }) {
  const { span } = useOpsTime();
  const [shown, setShown] = React.useState(false);
  const [running, setRunning] = React.useState(false);
  const [result, setResult] = React.useState<Measurement | null>(null);
  const data = React.useMemo(() => (shown ? stressSeries(width) : null), [shown, width]);

  const measure = async () => {
    setRunning(true);
    setResult(await sweepCursor(store, span));
    setRunning(false);
  };

  return (
    <GallerySection
      id="ops-stress"
      title="Keeping up: 30 panels of 300 points"
      note={`Draw them, then measure: the cursor is swept across every chart ${SWEEP_FRAMES} times, and each move is timed from the cursor store to a laid-out page. The budget is ${FRAME_BUDGET_MS} ms, one frame at 60 Hz.`}
    >
      <div className="ops-panel ops-panel--w12">
        <div className="flex flex-wrap items-center gap-3">
          <Button variant={shown ? 'primary' : 'outline'} size="sm" aria-pressed={shown} onClick={() => setShown(!shown)}>
            Draw 30 panels of 300 points
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={!shown || running}
            title={!shown ? 'Draw the 30 panels first' : running ? 'A measurement is running' : undefined}
            onClick={measure}
          >
            {running ? 'Measuring…' : 'Measure the cursor'}
          </Button>
          <output
            className="text-sm text-fg"
            data-testid="ops-frame-meter"
            data-worst={result ? result.worst.toFixed(2) : undefined}
            data-median={result ? result.median.toFixed(2) : undefined}
            aria-live="polite"
          >
            {result
              ? `${result.worst <= FRAME_BUDGET_MS ? 'Within budget' : 'Over budget'}: slowest move ${result.worst.toFixed(1)} ms, median ${result.median.toFixed(1)} ms, over ${result.frames} moves.`
              : 'Not measured yet.'}
          </output>
          <LiveMeter store={store} />
        </div>
      </div>
      {data
        ? data.series.map((series, i) => (
            <TimeChart key={series[0].id} title={`Panel ${i + 1}`} times={data.times} series={series} unit="n" height={110} />
          ))
        : null}
    </GallerySection>
  );
}

/**
 * The gallery.
 *
 * @returns Every operations chart, on sample data.
 */
export default function OpsChartsGalleryPage() {
  const [rangeId, setRangeId] = React.useState<GalleryRangeId>('6h');
  const width = GALLERY_RANGES[rangeId];
  const data = React.useMemo(() => gallerySample(width), [width]);
  const [store] = React.useState(createCursorStore);
  const range = React.useMemo(() => [GALLERY_NOW - width, GALLERY_NOW] as const, [width]);
  const at = (series: { values: readonly (number | null)[] }[], i: number) => series[0]?.values[i] ?? null;

  return (
    <main className="mx-auto flex max-w-[90rem] flex-col gap-6 p-[var(--page-pad)]" data-testid="ops-charts-gallery">
      <header className="flex flex-col gap-3">
        <h1 className="text-3xl font-semibold tracking-[-0.02em] text-fg">
          Operations charts{' '}
          <Badge variant="honey" size="lg">
            OPS-1.7
          </Badge>
        </h1>
        <p className="max-w-[80ch] text-sm text-fg-muted">
          <code className="mono">components/ui/opsCharts</code>: lines, stacks, a heatmap, small multiples, a matrix, a
          forecast and the service health strip, on sample data from{' '}
          <code className="mono">docs/mockups/ops-dashboard/index.html</code>. Point at any chart to read every chart at
          that moment; drag across one to zoom them all; Tab to a chart and use the arrow keys. A collector restart leaves a
          ten-minute gap in the data, drawn as a gap. Times are UTC.
        </p>
        <PreferenceAxes />
      </header>

      <OpsTimeProvider range={range} events={GALLERY_EVENTS} timeZone="UTC" cursorStore={store}>
        <div className="sticky top-0 z-10 bg-canvas py-2">
          <OpsTimeToolbar ranges={RANGE_CHOICES} selected={rangeId} onRange={(id) => setRangeId(id as GalleryRangeId)} />
        </div>

        <GallerySection
          id="ops-traffic"
          title="Traffic"
          note="The health strip, the latency heatmap with its p99, lines with a limit, and stacks. Every chart shares one cursor."
        >
          <HealthStrip
            title="Service health"
            times={data.times}
            rows={data.health}
            more={(i) => [
              { name: '5xx', value: formatReading('pct', at(data.errors, i)) },
              { name: 'REST p99', value: formatReading('ms', data.latency[2].values[i]) },
            ]}
            testId="ops-health-strip"
          />
          <HeatmapChart
            title="Response time distribution, REST"
            times={data.heatTimes}
            uppers={LATENCY_BUCKETS}
            counts={data.heatCounts}
            overlay={{ name: 'p99', values: data.heatP99 }}
            testId="ops-heatmap"
          />
          <TimeChart
            title="Latency percentiles"
            times={data.times}
            series={data.latency}
            unit="ms"
            height={248}
            limit={{ value: 1000, label: 'Target p99' }}
            testId="ops-latency"
          />
          <TimeChart title="Requests per second by result" kind="stack" times={data.times} series={data.byResult} testId="ops-by-result" />
          <TimeChart
            title="Error rate (5xx)"
            times={data.times}
            series={data.errors.map((s) => ({ ...s, tone: 'red' as const }))}
            unit="pct"
            limit={{ value: 1, label: 'Alert' }}
            testId="ops-errors"
          />
          <TimeChart
            title="Requests per second by client"
            kind="stack"
            times={data.times}
            series={data.byClient}
            source="App counter"
            testId="ops-by-client"
          />
        </GallerySection>

        <GallerySection id="ops-jobs" title="Jobs" note="A stack, a matrix that is its own table, and the alerts strip, where quiet is a flat line.">
          <TimeChart title="Waiting jobs by type" kind="stack" times={data.times} series={data.queue} span={6} height={190} />
          <MatrixChart
            title="Failures by format and stage"
            rowHeading="Format"
            rows={FAILURE_MATRIX.rows}
            columns={FAILURE_MATRIX.columns}
            counts={FAILURE_MATRIX.counts}
            span={6}
            testId="ops-matrix"
          />
          <HealthStrip
            title="Alerts firing"
            times={data.times}
            rows={data.alerts}
            words={['quiet', 'warning', 'firing']}
            calm
            labelWidth={176}
            listEvents={false}
            testId="ops-alerts"
          />
        </GallerySection>

        <GallerySection id="ops-machines" title="Machines" note="Small multiples on one scale, and a forecast to a threshold.">
          <SmallMultiples
            title="Processor by container, % of its limit"
            times={data.times}
            items={data.containers}
            source="cgroup files"
            testId="ops-multiples"
          />
          <ForecastChart
            title="Disk used, with 30-day forecast"
            times={DISK_HISTORY.times}
            values={DISK_HISTORY.values}
            threshold={{ value: 90, label: 'Act by' }}
            source="Host files"
            testId="ops-forecast"
          />
        </GallerySection>

        <StressSection store={store} width={width} />
      </OpsTimeProvider>
    </main>
  );
}
