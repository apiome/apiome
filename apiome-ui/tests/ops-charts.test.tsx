/**
 * The operations chart kit, rendered (OPS-1.7, #8178).
 *
 * `tests/ops-chart-model.test.ts` pins the arithmetic. This suite pins what a reader does with
 * the charts, through the DOM:
 *
 *   - **one cursor:** pointing at one chart marks the same moment on every time chart, and only
 *     the chart pointed at shows the readout, with every visible series;
 *   - **keyboard and touch:** arrow keys move the cursor and the readout is announced; a finger
 *     moves the cursor without zooming;
 *   - **drag to zoom, reset, hide a series, compare, limit lines, event marks;**
 *   - **a gap is drawn as a gap,** and reads "No reading" in the readout and the table;
 *   - **every chart has its numbers as a table;** state is never colour alone;
 *   - moving the cursor does not redraw the plots.
 *
 * jsdom has no layout, so every plot is at its fallback width (640 px): x = 62 + 570 × f.
 * Real timing and real colours are measured in a browser (`e2e/ops-charts.spec.ts`).
 */

import React from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import '@testing-library/jest-dom';

import {
  ForecastChart,
  forecast,
  HealthStrip,
  HeatmapChart,
  MatrixChart,
  OpsTimeProvider,
  OpsTimeToolbar,
  SmallMultiples,
  TimeChart,
  createCursorStore,
  forecastSentence,
  useOpsTime,
  blockCount,
  worstLevel,
  type CursorStore,
  type OpsEvent,
  type TimeSeries,
} from '../src/app/components/ui/opsCharts';

/** 12:00 UTC on 2026-12-24. */
const START = Date.UTC(2026, 11, 24, 12, 0);
const MIN = 60_000;
/** Eleven readings a minute apart: 12:00 … 12:10. */
const TIMES = Array.from({ length: 11 }, (_, i) => START + i * MIN);
const RANGE = [START, START + 10 * MIN] as const;

/** clientX of a fraction of the way across a fallback-width plot. */
const xAt = (f: number) => 62 + 570 * f;

const LATENCY: TimeSeries[] = [
  { id: 'p50', name: 'p50', values: TIMES.map((_, i) => 30 + i), previous: TIMES.map(() => 20) },
  { id: 'p99', name: 'p99', values: TIMES.map((_, i) => (i === 4 || i === 5 ? null : 400 + i)), previous: TIMES.map(() => 300) },
];
const BY_RESULT: TimeSeries[] = [
  { id: 'ok', name: '2xx', values: TIMES.map(() => 100) },
  { id: 'bad', name: '5xx', values: TIMES.map(() => 2) },
];
const EVENTS: OpsEvent[] = [
  { t: START + 3 * MIN, kind: 'deploy', label: 'REST 1.984.1' },
  { t: START + 6 * MIN, kind: 'alert', label: 'Oldest export waiting over 5 min' },
];

beforeAll(() => {
  // jsdom has no PointerEvent; a MouseEvent that carries the pointer fields is enough.
  if (!('PointerEvent' in window)) {
    class PointerEventPolyfill extends MouseEvent {
      pointerType: string;
      pointerId: number;
      constructor(type: string, init: PointerEventInit = {}) {
        super(type, init);
        this.pointerType = init.pointerType ?? 'mouse';
        this.pointerId = init.pointerId ?? 1;
      }
    }
    (window as unknown as { PointerEvent: unknown }).PointerEvent = PointerEventPolyfill;
  }
  window.HTMLElement.prototype.scrollIntoView = jest.fn();
  window.HTMLElement.prototype.hasPointerCapture = jest.fn();
  window.HTMLElement.prototype.releasePointerCapture = jest.fn();
  (window.SVGElement.prototype as unknown as { setPointerCapture: () => void }).setPointerCapture = jest.fn();
});

/**
 * Render charts inside one provider.
 *
 * @param children Charts.
 * @param store A cursor store to watch.
 * @returns The render result.
 */
function renderPage(children: React.ReactNode, store?: CursorStore) {
  return render(
    <OpsTimeProvider range={RANGE} events={EVENTS} timeZone="UTC" cursorStore={store}>
      <OpsTimeToolbar ranges={[{ id: '10m', label: '10m' }]} selected="10m" />
      {children}
    </OpsTimeProvider>,
  );
}

/** The plot of a panel, by its title. */
function plotOf(title: string): SVGSVGElement {
  const panel = screen.getByRole('region', { name: title });
  return panel.querySelector('svg.ops-plot__svg') as SVGSVGElement;
}

describe('one cursor for every chart', () => {
  it('pointing at one chart marks the same moment on every time chart, with one readout', () => {
    renderPage(
      <>
        <TimeChart title="Latency" times={TIMES} series={LATENCY} unit="ms" />
        <TimeChart title="Requests" kind="stack" times={TIMES} series={BY_RESULT} />
        <HealthStrip title="Service health" times={TIMES} rows={[{ name: 'REST', levels: TIMES.map(() => 0) }]} />
      </>,
    );
    expect(screen.queryAllByTestId('ops-cursor')).toHaveLength(0);

    fireEvent.pointerMove(plotOf('Latency'), { clientX: xAt(0.3), pointerType: 'mouse' });

    const cursors = screen.getAllByTestId('ops-cursor');
    expect(cursors).toHaveLength(3);
    // Both line charts share a frame, so their cursors sit at the same x.
    expect(cursors[0].getAttribute('d')).toBe(cursors[1].getAttribute('d'));

    const readouts = screen.getAllByTestId('ops-readout');
    expect(readouts).toHaveLength(1);
    const readout = readouts[0];
    expect(within(screen.getByRole('region', { name: 'Latency' })).getByTestId('ops-readout')).toBe(readout);
    expect(readout).toHaveTextContent('12:03');
    expect(readout).toHaveTextContent('33 ms');
    expect(readout).toHaveTextContent('p50');
    expect(readout).toHaveTextContent('403 ms');
  });

  it('a stack’s readout adds a total', () => {
    renderPage(<TimeChart title="Requests" kind="stack" times={TIMES} series={BY_RESULT} />);
    fireEvent.pointerMove(plotOf('Requests'), { clientX: xAt(0.5) });
    const readout = screen.getByTestId('ops-readout');
    expect(readout).toHaveTextContent('Total');
    expect(readout).toHaveTextContent('102');
  });

  it('leaving the chart clears the cursor', () => {
    renderPage(<TimeChart title="Latency" times={TIMES} series={LATENCY} unit="ms" />);
    const plot = plotOf('Latency');
    fireEvent.pointerMove(plot, { clientX: xAt(0.5) });
    expect(screen.getByTestId('ops-cursor')).toBeInTheDocument();
    fireEvent.pointerLeave(plot);
    expect(screen.queryByTestId('ops-cursor')).toBeNull();
    expect(screen.queryByTestId('ops-readout')).toBeNull();
  });

  it('moving the cursor redraws the cursor, not the plots', () => {
    renderPage(<TimeChart title="Latency" times={TIMES} series={LATENCY} unit="ms" />);
    const plot = plotOf('Latency');
    const line = plot.querySelector('.ops-line') as SVGPathElement;
    const d = line.getAttribute('d');
    fireEvent.pointerMove(plot, { clientX: xAt(0.2) });
    fireEvent.pointerMove(plot, { clientX: xAt(0.8) });
    expect(plot.querySelector('.ops-line')).toBe(line);
    expect(line.getAttribute('d')).toBe(d);
  });

  it('keeps up with 30 panels of 300 points: one move draws 30 cursors and one readout', () => {
    const many = Array.from({ length: 300 }, (_, i) => START + i * 2_000);
    const store = createCursorStore();
    renderPage(
      <>
        {Array.from({ length: 30 }, (_, p) => (
          <TimeChart
            key={p}
            title={`Panel ${p + 1}`}
            times={many}
            series={[{ id: `s${p}`, name: `Series ${p + 1}`, values: many.map((_, i) => (i * p) % 97) }]}
          />
        ))}
      </>,
      store,
    );
    act(() => store.set({ t: START + 150 * 2_000, source: null, viaKeyboard: false }));
    expect(screen.getAllByTestId('ops-cursor')).toHaveLength(30);
    expect(screen.queryAllByTestId('ops-readout')).toHaveLength(0);
  });

  it('useOpsTime outside a provider says what is missing', () => {
    const Probe = () => {
      useOpsTime();
      return null;
    };
    jest.spyOn(console, 'error').mockImplementation(() => undefined);
    expect(() => render(<Probe />)).toThrow('<OpsTimeProvider>');
    (console.error as jest.Mock).mockRestore();
  });
});

describe('keyboard and touch', () => {
  it('arrow keys move the cursor a reading at a time, and the readout is announced', () => {
    renderPage(<TimeChart title="Latency" times={TIMES} series={LATENCY} unit="ms" />);
    const plot = plotOf('Latency');
    expect(plot).toHaveAttribute('tabindex', '0');
    plot.focus();
    fireEvent.keyDown(plot, { key: 'ArrowRight' });
    expect(screen.getByTestId('ops-readout')).toHaveTextContent('12:00');
    fireEvent.keyDown(plot, { key: 'ArrowRight' });
    fireEvent.keyDown(plot, { key: 'ArrowRight', shiftKey: true });
    expect(screen.getByTestId('ops-readout')).toHaveTextContent('12:10');
    fireEvent.keyDown(plot, { key: 'Home' });
    const live = screen.getByRole('region', { name: 'Latency' }).querySelector('[aria-live="polite"]');
    expect(live).toHaveTextContent('12:00: p50 30 ms, p99 400 ms');
    fireEvent.keyDown(plot, { key: 'End' });
    expect(live).toHaveTextContent('12:10');
    fireEvent.keyDown(plot, { key: 'Escape' });
    expect(screen.queryByTestId('ops-cursor')).toBeNull();
  });

  it('leaving the plot by keyboard clears a keyboard cursor', () => {
    renderPage(<TimeChart title="Latency" times={TIMES} series={LATENCY} unit="ms" />);
    const plot = plotOf('Latency');
    fireEvent.keyDown(plot, { key: 'End' });
    expect(screen.getByTestId('ops-cursor')).toBeInTheDocument();
    fireEvent.blur(plot);
    expect(screen.queryByTestId('ops-cursor')).toBeNull();
  });

  it('a pointer readout is not announced', () => {
    renderPage(<TimeChart title="Latency" times={TIMES} series={LATENCY} unit="ms" />);
    fireEvent.pointerMove(plotOf('Latency'), { clientX: xAt(0.5) });
    const live = screen.getByRole('region', { name: 'Latency' }).querySelector('[aria-live="polite"]');
    expect(live).toHaveTextContent('');
  });

  it('a touch moves the cursor and never starts a zoom', () => {
    renderPage(<TimeChart title="Latency" times={TIMES} series={LATENCY} unit="ms" />);
    const plot = plotOf('Latency');
    fireEvent.pointerDown(plot, { clientX: xAt(0.2), pointerType: 'touch', button: 0 });
    expect(screen.getByTestId('ops-readout')).toHaveTextContent('12:02');
    fireEvent.pointerMove(plot, { clientX: xAt(0.8), pointerType: 'touch' });
    fireEvent.pointerUp(plot, { clientX: xAt(0.8), pointerType: 'touch' });
    expect(screen.queryByRole('button', { name: 'Reset zoom' })).toBeNull();
    expect(screen.getByTestId('ops-readout')).toHaveTextContent('12:08');
  });

  it('+ zooms in on the cursor, - zooms back out, 0 resets', () => {
    renderPage(<TimeChart title="Latency" times={TIMES} series={LATENCY} unit="ms" />);
    const plot = plotOf('Latency');
    fireEvent.keyDown(plot, { key: 'Home' });
    fireEvent.keyDown(plot, { key: '+' });
    expect(screen.getByRole('button', { name: 'Reset zoom' })).toBeInTheDocument();
    expect(screen.getByText(/12:00 to 24 Dec, 12:05/)).toBeInTheDocument();
    fireEvent.keyDown(plot, { key: '-' });
    expect(screen.queryByRole('button', { name: 'Reset zoom' })).toBeNull();
    fireEvent.keyDown(plot, { key: '=' });
    fireEvent.keyDown(plot, { key: '0' });
    expect(screen.queryByRole('button', { name: 'Reset zoom' })).toBeNull();
  });
});

describe('zoom, compare, legend, limits and events', () => {
  it('dragging across one chart zooms every chart; Reset zoom puts it back', () => {
    renderPage(
      <>
        <TimeChart title="Latency" times={TIMES} series={LATENCY} unit="ms" />
        <TimeChart title="Requests" kind="stack" times={TIMES} series={BY_RESULT} />
      </>,
    );
    const plot = plotOf('Latency');
    expect(screen.getByText(/12:00 to 24 Dec, 12:10/)).toBeInTheDocument();
    fireEvent.pointerDown(plot, { clientX: xAt(0.2), button: 0, pointerType: 'mouse' });
    fireEvent.pointerMove(plot, { clientX: xAt(0.6), pointerType: 'mouse' });
    expect(plot.querySelector('.ops-plot__selection')).not.toBeNull();
    fireEvent.pointerUp(plot, { clientX: xAt(0.6), pointerType: 'mouse' });
    expect(plot.querySelector('.ops-plot__selection')).toBeNull();
    expect(screen.getByText(/12:02 to 24 Dec, 12:06/)).toBeInTheDocument();

    // The other chart follows: its axis now labels only 12:02 … 12:06.
    const labels = Array.from(plotOf('Requests').querySelectorAll('text')).map((t) => t.textContent);
    expect(labels.filter((l) => /^12:0[0-1]$/.test(l ?? ''))).toHaveLength(0);

    fireEvent.click(screen.getByRole('button', { name: 'Reset zoom' }));
    expect(screen.getByText(/12:00 to 24 Dec, 12:10/)).toBeInTheDocument();
  });

  it('a short drag is a click: no zoom', () => {
    renderPage(<TimeChart title="Latency" times={TIMES} series={LATENCY} unit="ms" />);
    const plot = plotOf('Latency');
    fireEvent.pointerDown(plot, { clientX: xAt(0.5), button: 0 });
    fireEvent.pointerUp(plot, { clientX: xAt(0.51) });
    expect(screen.queryByRole('button', { name: 'Reset zoom' })).toBeNull();
  });

  it('compare draws the previous period dashed and adds it to the readout', () => {
    renderPage(<TimeChart title="Latency" times={TIMES} series={LATENCY} unit="ms" />);
    const plot = plotOf('Latency');
    expect(plot.querySelectorAll('.ops-line--previous')).toHaveLength(0);
    const button = screen.getByRole('button', { name: 'Compare with previous period' });
    expect(button).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(button);
    expect(button).toHaveAttribute('aria-pressed', 'true');
    expect(plot.querySelectorAll('.ops-line--previous')).toHaveLength(2);
    fireEvent.pointerMove(plot, { clientX: xAt(0.5) });
    expect(screen.getByTestId('ops-readout')).toHaveTextContent('p50, previous period');
  });

  it('a stack compares its previous total', () => {
    const withPrevious = BY_RESULT.map((s) => ({ ...s, previous: s.values.map((v) => (v ?? 0) / 2) }));
    renderPage(<TimeChart title="Requests" kind="stack" times={TIMES} series={withPrevious} />);
    fireEvent.click(screen.getByRole('button', { name: 'Compare with previous period' }));
    expect(plotOf('Requests').querySelectorAll('.ops-line--total')).toHaveLength(1);
  });

  it('a legend entry hides its series; hiding the last brings them all back', () => {
    renderPage(<TimeChart title="Latency" times={TIMES} series={LATENCY} unit="ms" />);
    const plot = plotOf('Latency');
    const p50 = screen.getByRole('button', { name: 'p50' });
    const p99 = screen.getByRole('button', { name: 'p99' });
    expect(p50).toHaveAttribute('aria-pressed', 'true');
    expect(plot.querySelectorAll('.ops-line')).toHaveLength(2);

    fireEvent.click(p50);
    expect(p50).toHaveAttribute('aria-pressed', 'false');
    expect(plot.querySelectorAll('.ops-line')).toHaveLength(1);
    fireEvent.pointerMove(plot, { clientX: xAt(0.5) });
    expect(screen.getByTestId('ops-readout')).not.toHaveTextContent('p50');

    fireEvent.click(p99);
    expect(p50).toHaveAttribute('aria-pressed', 'true');
    expect(p99).toHaveAttribute('aria-pressed', 'true');
    expect(plot.querySelectorAll('.ops-line')).toHaveLength(2);
  });

  it('draws a limit line with its name and value', () => {
    renderPage(
      <TimeChart title="Errors" times={TIMES} series={[{ id: 'e', name: '5xx', values: TIMES.map(() => 0.8) }]} unit="pct" limit={{ value: 1, label: 'Alert' }} />,
    );
    const plot = plotOf('Errors');
    expect(plot.querySelector('.ops-limit')).not.toBeNull();
    expect(within(plot as unknown as HTMLElement).getByText('Alert 1%')).toBeInTheDocument();
  });

  it('draws event marks that differ by kind, each with its words', () => {
    renderPage(<TimeChart title="Latency" times={TIMES} series={LATENCY} unit="ms" />);
    const plot = plotOf('Latency');
    expect(plot.querySelectorAll('.ops-event--deploy')).toHaveLength(1);
    expect(plot.querySelectorAll('.ops-event--alert')).toHaveLength(1);
    expect(Array.from(plot.querySelectorAll('.ops-event title')).map((t) => t.textContent)).toEqual([
      'Deploy: REST 1.984.1',
      'Alert: Oldest export waiting over 5 min',
    ]);
  });
});

describe('a gap is drawn as a gap', () => {
  it('breaks the line, says "No reading" in the readout, and the stack breaks too', () => {
    renderPage(
      <>
        <TimeChart title="Latency" times={TIMES} series={LATENCY} unit="ms" />
        <TimeChart
          title="Stack"
          kind="stack"
          times={TIMES}
          series={[
            { id: 'a', name: 'A', values: TIMES.map(() => 1) },
            { id: 'b', name: 'B', values: TIMES.map((_, i) => (i === 7 ? null : 1)) },
          ]}
        />
      </>,
    );
    const lines = plotOf('Latency').querySelectorAll('.ops-line');
    expect(lines[1].getAttribute('d')!.match(/M/g)).toHaveLength(2);
    expect(lines[0].getAttribute('d')!.match(/M/g)).toHaveLength(1);
    const band = plotOf('Stack').querySelector('.ops-band')!;
    expect(band.getAttribute('d')!.match(/Z/g)).toHaveLength(2);

    fireEvent.pointerMove(plotOf('Latency'), { clientX: xAt(0.4) });
    expect(screen.getByTestId('ops-readout')).toHaveTextContent('No reading');
    expect(screen.getByTestId('ops-readout')).toHaveTextContent('p99');
  });
});

describe('every chart has its numbers as a table', () => {
  it('Data opens a table of every reading in view, gaps as "No reading"', () => {
    renderPage(<TimeChart title="Latency" times={TIMES} series={LATENCY} unit="ms" limit={{ value: 1000, label: 'Target p99' }} />);
    fireEvent.click(screen.getByRole('button', { name: 'Data for Latency' }));
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText(/Target p99: 1.0 s/)).toBeInTheDocument();
    const table = within(dialog).getByRole('table');
    const rows = within(table).getAllByRole('row');
    expect(rows).toHaveLength(12);
    expect(within(rows[0]).getAllByRole('columnheader').map((c) => c.textContent)).toEqual(['Time', 'p50', 'p99']);
    expect(within(rows[5]).getByRole('rowheader')).toHaveTextContent('12:04');
    expect(rows[5]).toHaveTextContent('No reading');
  });

  it('with compare on, the table has the previous period too', () => {
    renderPage(<TimeChart title="Latency" times={TIMES} series={LATENCY} unit="ms" />);
    fireEvent.click(screen.getByRole('button', { name: 'Compare with previous period' }));
    fireEvent.click(screen.getByRole('button', { name: 'Data for Latency' }));
    const headers = within(screen.getByRole('table')).getAllByRole('columnheader').map((c) => c.textContent);
    expect(headers).toEqual(['Time', 'p50', 'p50, previous', 'p99', 'p99, previous']);
  });

  it('the plot is labelled with what it shows in words', () => {
    renderPage(<TimeChart title="Latency" times={TIMES} series={LATENCY} unit="ms" />);
    expect(plotOf('Latency').getAttribute('aria-label')).toMatch(/p99: latest 410 ms, high 410 ms, low 400 ms, 1 gap/);
  });
});

describe('HealthStrip', () => {
  const rows = [
    { name: 'REST', levels: TIMES.map((_, i) => (i < 3 ? 0 : i < 6 ? 2 : 1) as 0 | 1 | 2) },
    { name: 'Mock', levels: TIMES.map((_, i) => (i === 8 ? null : 0) as 0 | null) },
  ];

  it('shows state by block height as well as colour, and says so in words', () => {
    renderPage(<HealthStrip title="Service health" times={TIMES} rows={rows} testId="strip" />);
    const strip = screen.getByTestId('strip');
    const heights = (cls: string) => new Set(Array.from(strip.querySelectorAll(cls)).map((r) => r.getAttribute('height')));
    expect(heights('.ops-strip__block--ok')).toEqual(new Set(['14']));
    expect(heights('.ops-strip__block--warn')).toEqual(new Set(['9']));
    expect(heights('.ops-strip__block--fail')).toEqual(new Set(['15']));
    expect(strip.querySelectorAll('.ops-strip__block--gap').length).toBeGreaterThan(0);
    expect(strip).toHaveTextContent('Full block: healthy');
    expect(strip).toHaveTextContent('Tall block: failing its target');
    expect(strip).toHaveTextContent('Outline: no reading');
    // Events in the span are listed in words under the strip.
    expect(strip).toHaveTextContent('Deploy: REST 1.984.1');
  });

  it('reads each row’s state at the cursor', () => {
    renderPage(<HealthStrip title="Service health" times={TIMES} rows={rows} more={() => [{ name: '5xx', value: '0.1%' }]} />);
    fireEvent.pointerMove(plotOf('Service health'), { clientX: 80 + (640 - 80 - 8) * 0.4 });
    const readout = screen.getByTestId('ops-readout');
    expect(readout).toHaveTextContent('failing its target');
    expect(readout).toHaveTextContent('5xx');
  });

  it('calm mode reads only the rules that are not quiet', () => {
    renderPage(
      <HealthStrip
        title="Alerts"
        times={TIMES}
        rows={[{ name: 'Disk', levels: TIMES.map(() => 0) }]}
        words={['quiet', 'warning', 'firing']}
        calm
      />,
    );
    fireEvent.pointerMove(plotOf('Alerts'), { clientX: 400 });
    expect(screen.getByTestId('ops-readout')).toHaveTextContent('Every rule');
    expect(screen.getByRole('region', { name: 'Alerts' })).toHaveTextContent('Flat line: quiet');
  });

  it('draws no gap between readings that are further apart than a block is wide, and keeps a real one', () => {
    // Eleven readings over ten minutes, in a strip with room for some eighty blocks.
    renderPage(
      <HealthStrip
        title="Alerts"
        times={TIMES}
        rows={[
          { name: 'Disk', levels: TIMES.map(() => 0) },
          { name: 'Worker', levels: TIMES.map((_, i) => (i === 4 ? null : 0)) },
        ]}
        calm
      />,
    );
    const blocks = (name: string) => [
      ...screen.getByRole('region', { name: 'Alerts' }).querySelectorAll('.ops-strip__name'),
    ]
      .find((label) => label.textContent === name)!
      .parentElement!.querySelectorAll('.ops-strip__block');
    expect(blocks('Disk')).toHaveLength(TIMES.length - 1);
    expect([...blocks('Disk')].filter((block) => block.classList.contains('ops-strip__block--gap'))).toHaveLength(0);
    expect([...blocks('Worker')].map((block) => block.classList.contains('ops-strip__block--gap')).indexOf(true)).toBe(4);
    expect([...blocks('Worker')].filter((block) => block.classList.contains('ops-strip__block--gap'))).toHaveLength(1);
  });

  it.each([
    ['at the end of the span', 10 * MIN],
    ['after the end of the span', 9.5 * MIN],
  ])('draws the newest reading in the last block when it is %s', (_where, length) => {
    render(
      <OpsTimeProvider range={[START, START + length]} timeZone="UTC">
        <HealthStrip title="Alerts" times={TIMES} rows={[{ name: 'Disk', levels: TIMES.map((_, i) => (i === 10 ? 2 : 0)) }]} calm />
      </OpsTimeProvider>,
    );
    const blocks = [...screen.getByRole('region', { name: 'Alerts' }).querySelectorAll('.ops-strip__block')];
    expect(blocks.map((block) => block.classList.contains('ops-strip__block--fail')).indexOf(true)).toBe(blocks.length - 1);
  });

  it('draws nothing in the last block from after the step a zoom ends in', () => {
    // Zoomed to 12:00 … 12:05 while the readings go on to 12:10, and the rule fires from 12:06.
    render(
      <OpsTimeProvider range={[START, START + 5 * MIN]} timeZone="UTC">
        <HealthStrip title="Alerts" times={TIMES} rows={[{ name: 'Disk', levels: TIMES.map((_, i) => (i > 5 ? 2 : 0)) }]} calm />
      </OpsTimeProvider>,
    );
    const strip = screen.getByRole('region', { name: 'Alerts' });
    expect(strip.querySelectorAll('.ops-strip__block--quiet')).toHaveLength(5);
    expect(strip.querySelectorAll('.ops-strip__block--fail')).toHaveLength(0);
  });

  it('has as many blocks as fit, and no more than there are readings', () => {
    const grid = (count: number, step: number) => Array.from({ length: count }, (_, i) => START + i * step);
    // Seven days on an hourly step, in 1,190 px and in 400 px.
    expect(blockCount(grid(169, 60 * MIN), [START, START + 168 * 60 * MIN], 1190)).toBe(168);
    expect(blockCount(grid(169, 60 * MIN), [START, START + 168 * 60 * MIN], 400)).toBe(57);
    // Nothing to tell the step by, and a span shorter than one step.
    expect(blockCount([], RANGE, 700)).toBe(100);
    expect(blockCount(grid(3, 60 * MIN), RANGE, 700)).toBe(1);
  });

  it('worstLevel takes the worst reading in a slice, and null when there is none', () => {
    expect(worstLevel(TIMES, [0, 2, 1, 0, 0, 0, 0, 0, 0, 0, 0], START, START + 3 * MIN)).toBe(2);
    expect(worstLevel(TIMES, TIMES.map(() => null), START, START + 3 * MIN)).toBeNull();
    expect(worstLevel(TIMES, TIMES.map(() => 0), START + 100 * MIN, START + 200 * MIN)).toBeNull();
  });
});

describe('HeatmapChart', () => {
  const counts = TIMES.map((_, i) => (i === 2 ? null : [5, 50, 10, 0]));

  it('shades cells by share, leaves a gap column empty, and reads the column at the cursor', () => {
    renderPage(
      <HeatmapChart
        title="Distribution"
        times={TIMES}
        uppers={[5, 10, 20, 40]}
        counts={counts}
        overlay={{ name: 'p99', values: TIMES.map((_, i) => (i === 2 ? null : 18)) }}
        testId="heat"
      />,
    );
    const heat = screen.getByTestId('heat');
    const cells = heat.querySelectorAll('.ops-heat__cell');
    // 10 columns with readings × 3 non-empty buckets.
    expect(cells).toHaveLength(30);
    expect(new Set(Array.from(cells).map((c) => c.getAttribute('data-level'))).size).toBeGreaterThan(1);
    expect(heat).toHaveTextContent('p99 18 ms');

    fireEvent.pointerMove(plotOf('Distribution'), { clientX: xAt(0.5) });
    const readout = screen.getByTestId('ops-readout');
    expect(readout).toHaveTextContent('Requests');
    expect(readout).toHaveTextContent('65');
    expect(readout).toHaveTextContent('5 ms to 10 ms');
    fireEvent.pointerMove(plotOf('Distribution'), { clientX: xAt(0.2) });
    expect(screen.getByTestId('ops-readout')).toHaveTextContent('No reading');
  });

  it('has its counts as a table', () => {
    renderPage(<HeatmapChart title="Distribution" times={TIMES} uppers={[5, 10]} counts={counts.map((c) => c && c.slice(0, 2))} />);
    fireEvent.click(screen.getByRole('button', { name: 'Data for Distribution' }));
    const headers = within(screen.getByRole('table')).getAllByRole('columnheader').map((c) => c.textContent);
    expect(headers).toEqual(['Time', 'under 5 ms', '5 ms to 10 ms']);
  });
});

describe('SmallMultiples', () => {
  const items = [
    { name: 'rest', values: TIMES.map((_, i) => 40 + i * 5) },
    { name: 'worker', values: TIMES.map(() => 20) },
  ];

  it('flags a hot peak in text, shares the cursor, and reads every cell', () => {
    renderPage(<SmallMultiples title="Processor" times={TIMES} items={items} testId="multi" />);
    const multi = screen.getByTestId('multi');
    expect(multi).toHaveTextContent('now 90%, peak ▲ 90%');
    expect(multi).toHaveTextContent('now 20%, peak 20%');
    const plots = multi.querySelectorAll('svg.ops-plot__svg');
    expect(plots).toHaveLength(2);
    // One tab stop for the whole set.
    expect(Array.from(plots).filter((p) => p.getAttribute('tabindex') === '0')).toHaveLength(1);

    fireEvent.pointerMove(plots[1], { clientX: 100 });
    expect(screen.getAllByTestId('ops-cursor')).toHaveLength(2);
    const readout = screen.getByTestId('ops-readout');
    expect(readout).toHaveTextContent('rest');
    expect(readout).toHaveTextContent('worker');
  });
});

describe('MatrixChart', () => {
  it('prints every count in its cell, shaded by level', () => {
    renderPage(
      <MatrixChart title="Failures" rowHeading="Format" rows={['OpenAPI', 'GraphQL']} columns={['Parse', 'Write']} counts={[[0, 30], [3]]} />,
    );
    const table = screen.getByRole('table');
    const cells = within(table).getAllByRole('cell');
    expect(cells.map((c) => c.textContent)).toEqual(['0', '30', '3', '0']);
    expect(cells.map((c) => c.getAttribute('data-level'))).toEqual(['0', '5', '3', '0']);
    expect(within(table).getAllByRole('rowheader').map((c) => c.textContent)).toEqual(['OpenAPI', 'GraphQL']);
    expect(screen.queryByRole('button', { name: /Data for/ })).toBeNull();
  });
});

describe('ForecastChart', () => {
  const DAY = 86_400_000;
  const times = Array.from({ length: 31 }, (_, i) => START + (i - 30) * DAY);

  it('says when the trend crosses the threshold and how sure that is, on the chart and in its label', () => {
    renderPage(
      <ForecastChart title="Disk" times={times} values={times.map((_, i) => 50 + i)} threshold={{ value: 90, label: 'Act by' }} />,
    );
    const panel = screen.getByRole('region', { name: 'Disk' });
    expect(panel).toHaveTextContent('80% now, 90% in about 10 days, between 7 and 17');
    expect(panel).toHaveTextContent('Act by 90%');
    expect(panel.querySelector('svg')!.getAttribute('aria-label')).toBe('Disk: 80% now, 90% in about 10 days, between 7 and 17');
    expect(panel.querySelector('.ops-forecast__band')!.getAttribute('d')).toMatch(/^M/);
    fireEvent.click(screen.getByRole('button', { name: 'Data for Disk' }));
    expect(within(screen.getByRole('table')).getAllByRole('columnheader').map((c) => c.textContent)).toEqual([
      'Day',
      'Measured',
      'Forecast',
    ]);
    // Four weeks ahead fit in the 30 days drawn, each with its range.
    const ahead = within(screen.getByRole('table')).getAllByRole('row').filter((row) => / to /.test(row.textContent ?? ''));
    expect(ahead).toHaveLength(4);
  });

  it('draws no forecast from under a week of readings, and says how many days there are', () => {
    const few = times.slice(0, 4);
    renderPage(<ForecastChart title="Disk" times={few} values={few.map((_, i) => 50 + i)} threshold={{ value: 90, label: 'Act by' }} />);
    const panel = screen.getByRole('region', { name: 'Disk' });
    expect(panel).toHaveTextContent('53% now. No forecast yet: 3 days of readings, and it takes 7');
    expect(panel.querySelector('.ops-forecast__band')!.getAttribute('d')).toBe('');
    expect(panel.querySelector('.ops-line--previous')!.getAttribute('d')).toBe('');
    // What was measured is still drawn, and still in the table; no forecast row is.
    expect(panel.querySelector('.ops-line:not(.ops-line--previous)')!.getAttribute('d')).toMatch(/^M/);
    fireEvent.click(screen.getByRole('button', { name: 'Data for Disk' }));
    const rows = within(screen.getByRole('table')).getAllByRole('row');
    expect(rows).toHaveLength(1 + few.length);
    expect(screen.getByRole('dialog')).toHaveTextContent('A forecast takes a week of them');
  });

  it('forecastSentence covers over, flat, soon, far, a short history and no reading', () => {
    const at = (values: (number | null)[]) => forecast(values.map((_, i) => i * DAY), values, 90);
    const rising = (from: number, perDay: number, count = 31) => Array.from({ length: count }, (_, i) => from + i * perDay);
    expect(forecastSentence('pct', at(rising(65, 1)), 90)).toBe('95% now, already over 90%');
    expect(forecastSentence('pct', at(rising(50, 0)), 90)).toBe('50% now, not heading for 90%');
    expect(forecastSentence('pct', at(rising(80, -1)), 90)).toBe('50% now, not heading for 90%');
    expect(forecastSentence('pct', at(rising(58, 0.5)), 90)).toBe('73% now, 90% in about 34 days, between 24 and 57');
    expect(forecastSentence('pct', at(rising(59, 1)), 90)).toBe('89% now, 90% in about 1 day, between 1 and 2');
    expect(forecastSentence('pct', at(rising(20, 0.3)), 90)).toBe('29% now, 90% in about 203 days, between 145 and 339');
    expect(forecastSentence('pct', at(rising(20, 0.2)), 90)).toBe('26% now, 90% in about 320 days, between 229 and more than a year');
    expect(forecastSentence('pct', at(rising(20, 0.01)), 90)).toBe('20% now, 90% more than a year away');
    expect(forecastSentence('pct', at(rising(50, 1, 2)), 90)).toBe('51% now. No forecast yet: 1 day of readings, and it takes 7');
    expect(forecastSentence('pct', at([null, null]), 90)).toBe('No readings yet');
  });
});

describe('a source that stopped answering (OPS-1.23, #8196)', () => {
  const stopped = { at: TIMES[Math.floor(TIMES.length / 2)], source: 'PostgreSQL' };

  it('shades everything after its last reading, and names it', () => {
    renderPage(<TimeChart title="Latency" times={TIMES} series={LATENCY} unit="ms" stopped={stopped} />);
    const area = screen.getByTestId('ops-stopped').querySelector('rect') as SVGRectElement;
    const x = Number(area.getAttribute('x'));
    expect(x).toBeGreaterThan(200);
    // Up to the right edge of the drawing area.
    expect(x + Number(area.getAttribute('width'))).toBe(640 - 8);
    expect(screen.getByText('No readings')).toBeInTheDocument();
    expect(screen.getByRole('img').getAttribute('aria-label')).toMatch(/no readings since .*: PostgreSQL did not answer/);
  });

  it('says so in the readout there, and reads values before it', () => {
    renderPage(<TimeChart title="Latency" times={TIMES} series={LATENCY} unit="ms" stopped={stopped} />);
    const plot = screen.getByRole('img');
    fireEvent.keyDown(plot, { key: 'End' });
    expect(screen.getByTestId('ops-readout')).toHaveTextContent('PostgreSQL did not answer');
    fireEvent.keyDown(plot, { key: 'Home' });
    expect(screen.getByTestId('ops-readout')).not.toHaveTextContent('PostgreSQL did not answer');
  });

  it('draws nothing for a stop after the span, and the whole plot for one before it', () => {
    const { unmount } = renderPage(
      <TimeChart title="Latency" times={TIMES} series={LATENCY} stopped={{ ...stopped, at: TIMES[TIMES.length - 1] + 86_400_000 }} />,
    );
    expect(screen.queryByTestId('ops-stopped')).not.toBeInTheDocument();
    unmount();
    renderPage(<TimeChart title="Latency" times={TIMES} series={[]} stopped={{ ...stopped, at: 0 }} />);
    expect(screen.getByTestId('ops-stopped').querySelector('rect')).toHaveAttribute('x', '62');
  });
});
