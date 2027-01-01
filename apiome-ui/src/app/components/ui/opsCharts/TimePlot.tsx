'use client';

/**
 * `<TimePlot>` and its layers — the part every time chart shares (OPS-1.7, #8178).
 *
 * A time chart is a static drawing (axes, series, limit lines, event marks) plus three live
 * layers this module draws on top:
 *
 * - **the cursor line**, at the shared cursor's moment, on every time chart at once;
 * - **the readout** — the moment and every visible series' value — on the chart being pointed
 *   at (or moved through with the keyboard), and announced to a screen reader when moved by key;
 * - **the drag selection** while the reader drags across the plot to zoom.
 *
 * The static drawing is passed as `children` and built by the chart; this component re-renders
 * for the live layers without touching it.
 *
 * ## Input
 *
 * | Input | Does |
 * | --- | --- |
 * | Point (mouse, pen) | moves the cursor on every chart |
 * | Drag across (mouse, pen) | zooms every chart to the dragged span |
 * | Touch, slide | moves the cursor; the page still scrolls vertically (`touch-action: pan-y`) |
 * | Tab to the plot, ← → | one reading; Shift or Page Up/Down for ten; Home / End for the ends |
 * | `+` / `-` | zoom in on the cursor / zoom out |
 * | `0` | reset zoom |
 * | Escape | clear the cursor |
 */

import * as React from 'react';
import { cn } from '@lib/utils';
import { OPS_EVENT_WORDS, useCursor, useOpsTime, type OpsEvent } from './OpsTimeContext';
import {
  formatTime,
  linearScale,
  nearestIndex,
  stepCursor,
  timeTicks,
  visibleRange,
  zoomBy,
  zoomFromDrag,
  type CursorKey,
  type Scale,
  type TimeSpan,
} from './opsChartModel';

/** Room for the value axis's labels, as in the mockup. */
export const PLOT_LEFT = 62;
/** Right margin. */
export const PLOT_RIGHT = 8;
/** Top margin. */
export const PLOT_TOP = 6;
/** Room for the time axis's labels. */
export const PLOT_BOTTOM = 20;
/** Width used before the element has been measured (server render, jsdom). */
export const FALLBACK_WIDTH = 640;

/**
 * The width of an element, kept up to date as it resizes.
 *
 * @param fallback Width before the first measurement.
 * @returns A ref to attach and the width in CSS pixels.
 */
export function useMeasuredWidth<T extends HTMLElement>(
  fallback = FALLBACK_WIDTH,
): [React.RefObject<T | null>, number] {
  const ref = React.useRef<T | null>(null);
  const [width, setWidth] = React.useState(fallback);
  React.useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => {
      const next = Math.round(el.clientWidth);
      if (next > 0) setWidth((current) => (current === next ? current : next));
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

/** The coordinates of one plot. */
export interface PlotFrame {
  /** Plot width (CSS px). */
  width: number;
  /** Plot height (CSS px). */
  height: number;
  /** Left edge of the drawing area. */
  left: number;
  /** Time → x. */
  x: Scale;
  /** The span drawn. */
  span: TimeSpan;
}

/**
 * The time scale of a plot.
 *
 * @param span The span on screen.
 * @param width The plot's width.
 * @param left The drawing area's left edge.
 * @returns The frame (without the value scale, which each chart makes).
 */
export function plotFrame(span: TimeSpan, width: number, height: number, left = PLOT_LEFT): PlotFrame {
  return { width, height, left, span, x: linearScale(span[0], span[1], left, width - PLOT_RIGHT) };
}

/** One line of the readout. */
export interface ReadoutRow {
  /** What it is. */
  name: string;
  /** Its value, as text. */
  value: string;
  /** `text-*` class for the swatch; none for a row with no series colour. */
  toneClass?: string;
}

/** Props for {@link TimePlot}. */
export interface TimePlotProps {
  /** Unique id of the chart, so only its readout shows. */
  chartId: string;
  /** What the plot shows, in words, including how to use it. */
  label: string;
  /** The plot's frame. */
  frame: PlotFrame;
  /** The chart's reading times — where the keyboard steps. */
  times: readonly number[];
  /** The readout's rows at a moment. */
  readout: (t: number) => ReadoutRow[];
  /** Where the cursor line starts and ends (default the plot area). */
  cursorExtent?: readonly [number, number];
  /** The static drawing. */
  children: React.ReactNode;
  /** Take a tab stop (default true). Small multiples give one to their first cell only. */
  focusable?: boolean;
  /** Extra class on the wrapper. */
  className?: string;
}

/**
 * The time under a pointer.
 *
 * @param clientX The pointer's x.
 * @param rect The plot's box.
 * @param frame The plot's frame.
 * @returns The time, clamped to the span.
 */
function timeAt(clientX: number, rect: DOMRect, frame: PlotFrame): number {
  const scale = rect.width / frame.width || 1;
  const px = (clientX - rect.left) / scale;
  const f = (px - frame.left) / (frame.width - frame.left - PLOT_RIGHT);
  const [a, b] = frame.span;
  return a + (b - a) * Math.max(0, Math.min(1, f));
}

/** Keys the plot handles, mapped to cursor moves. */
const CURSOR_KEYS: ReadonlySet<string> = new Set(['ArrowLeft', 'ArrowRight', 'Home', 'End', 'PageUp', 'PageDown']);

/**
 * A focusable, pointable time plot. See {@link TimePlotProps} and the module notes.
 *
 * @returns The plot.
 */
export function TimePlot({
  chartId,
  label,
  frame,
  times,
  readout,
  cursorExtent,
  children,
  focusable = true,
  className,
}: TimePlotProps) {
  const { cursor, range, span, setZoom } = useOpsTime();
  const [drag, setDrag] = React.useState<{ from: number; to: number } | null>(null);
  const extent = cursorExtent ?? [PLOT_TOP, frame.height - PLOT_BOTTOM];

  const move = (t: number, viaKeyboard = false) => cursor.set({ t, source: chartId, viaKeyboard });

  const onPointerDown = (event: React.PointerEvent<SVGSVGElement>) => {
    const t = timeAt(event.clientX, event.currentTarget.getBoundingClientRect(), frame);
    if (event.pointerType === 'touch') {
      move(t);
      return;
    }
    if (event.button !== 0) return;
    event.currentTarget.setPointerCapture?.(event.pointerId);
    setDrag({ from: t, to: t });
  };

  const onPointerMove = (event: React.PointerEvent<SVGSVGElement>) => {
    const t = timeAt(event.clientX, event.currentTarget.getBoundingClientRect(), frame);
    move(t);
    if (drag) setDrag({ from: drag.from, to: t });
  };

  const onPointerUp = (event: React.PointerEvent<SVGSVGElement>) => {
    if (!drag) return;
    const t = timeAt(event.clientX, event.currentTarget.getBoundingClientRect(), frame);
    setDrag(null);
    const next = zoomFromDrag(drag.from, t, span);
    if (next) setZoom(next);
  };

  const onPointerLeave = () => {
    if (drag) return;
    if (cursor.get().source === chartId && !cursor.get().viaKeyboard) cursor.set({ t: null, source: null, viaKeyboard: false });
  };

  const onKeyDown = (event: React.KeyboardEvent<SVGSVGElement>) => {
    const now = cursor.get().t;
    if (CURSOR_KEYS.has(event.key)) {
      const [lo, hi] = visibleRange(times, span);
      // `visibleRange` keeps one reading either side of the span; the keyboard stays inside it.
      const inLo = lo < hi && times[lo] < span[0] ? lo + 1 : lo;
      const inHi = hi > lo && times[hi] > span[1] ? hi - 1 : hi;
      const next = stepCursor(times, [inLo, inHi], now, event.key as CursorKey, event.shiftKey);
      if (next !== null) move(next, true);
      event.preventDefault();
      return;
    }
    if (event.key === '+' || event.key === '=') {
      const next = zoomBy(span, range, 0.5, now ?? undefined);
      if (next) setZoom(next);
      event.preventDefault();
    } else if (event.key === '-' || event.key === '_') {
      setZoom(zoomBy(span, range, 2, now ?? undefined));
      event.preventDefault();
    } else if (event.key === '0') {
      setZoom(null);
      event.preventDefault();
    } else if (event.key === 'Escape') {
      cursor.set({ t: null, source: null, viaKeyboard: false });
    }
  };

  const onBlur = () => {
    if (cursor.get().source === chartId && cursor.get().viaKeyboard) cursor.set({ t: null, source: null, viaKeyboard: false });
  };

  const selection = drag
    ? [frame.x(Math.min(drag.from, drag.to)), frame.x(Math.max(drag.from, drag.to))]
    : null;

  return (
    <div className={cn('ops-plot', className)}>
      <svg
        className="ops-plot__svg"
        width={frame.width}
        height={frame.height}
        viewBox={`0 0 ${frame.width} ${frame.height}`}
        role="img"
        aria-label={`${label}. Arrow keys move the time cursor on every chart; plus and minus zoom; 0 resets.`}
        tabIndex={focusable ? 0 : undefined}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={() => setDrag(null)}
        onPointerLeave={onPointerLeave}
        onKeyDown={onKeyDown}
        onBlur={onBlur}
      >
        {children}
        {selection ? (
          <rect
            className="ops-plot__selection"
            x={selection[0]}
            y={extent[0]}
            width={Math.max(0, selection[1] - selection[0])}
            height={extent[1] - extent[0]}
          />
        ) : null}
        <CursorLine x={frame.x} span={frame.span} extent={extent} />
      </svg>
      <Readout chartId={chartId} frame={frame} readout={readout} times={times} />
    </div>
  );
}

/**
 * The shared cursor, as a line. Subscribes to the cursor store; nothing else here does.
 *
 * @param props.x Time → x in this plot.
 * @param props.span The span drawn.
 * @param props.extent Top and bottom of the line.
 * @returns The line, or nothing when the cursor is off this span.
 */
export function CursorLine({ x, span, extent }: { x: Scale; span: TimeSpan; extent: readonly [number, number] }) {
  const { t } = useCursor();
  if (t === null || t < span[0] || t > span[1]) return null;
  const px = x(t).toFixed(1);
  return <path className="ops-cursor" d={`M${px} ${extent[0]}V${extent[1]}`} data-testid="ops-cursor" />;
}

/**
 * The readout of the chart being pointed at: the moment, then every visible series' value.
 *
 * @param props.chartId This chart.
 * @param props.frame Its frame, for placing the box beside the cursor.
 * @param props.readout Rows at a moment.
 * @param props.times Reading times, so the readout snaps to a reading.
 * @returns The box and a live region, or nothing when another chart has the cursor.
 */
function Readout({
  chartId,
  frame,
  readout,
  times,
}: {
  chartId: string;
  frame: PlotFrame;
  readout: (t: number) => ReadoutRow[];
  times: readonly number[];
}) {
  const { t, source, viaKeyboard } = useCursor();
  const { span, timeZone } = useOpsTime();
  if (t === null || source !== chartId) return null;
  const i = nearestIndex(times, t);
  const at = i >= 0 ? times[i] : t;
  const rows = readout(at);
  const when = formatTime(at, span[1] - span[0], timeZone);
  const px = frame.x(t);
  const flip = px > frame.width * 0.6;
  const words = `${when}: ${rows.map((row) => `${row.name} ${row.value}`).join(', ')}`;
  return (
    <>
      <div
        className={cn('ops-readout', flip && 'ops-readout--flip')}
        style={{ '--ops-readout-x': `${px}px` } as React.CSSProperties}
        aria-hidden
        data-testid="ops-readout"
      >
        <span className="ops-readout__time">{when}</span>
        {rows.map((row) => (
          <p key={row.name} className={cn('ops-readout__row', row.toneClass)}>
            <i className={cn('ops-readout__swatch', !row.toneClass && 'ops-readout__swatch--none')} />
            <b className="ops-readout__value">{row.value}</b>
            <span className="ops-readout__name">{row.name}</span>
          </p>
        ))}
      </div>
      <span className="sr-only" aria-live="polite">
        {viaKeyboard ? words : ''}
      </span>
    </>
  );
}

/**
 * Gridlines and value labels.
 *
 * @param props.frame The plot.
 * @param props.y Value → y.
 * @param props.domain `[y0, y1]`.
 * @param props.format Value → label.
 * @param props.ticks How many steps (default 4).
 * @returns The axis group.
 */
export function ValueAxis({
  frame,
  y,
  domain,
  format,
  ticks = 4,
}: {
  frame: PlotFrame;
  y: Scale;
  domain: readonly [number, number];
  format: (value: number) => string;
  ticks?: number;
}) {
  const lines = Array.from({ length: ticks + 1 }, (_, i) => domain[0] + ((domain[1] - domain[0]) * i) / ticks);
  return (
    <g className="ops-axis" aria-hidden>
      {lines.map((value, i) => (
        <React.Fragment key={i}>
          <path
            className={i === 0 ? 'ops-axis__base' : 'ops-axis__grid'}
            d={`M${frame.left} ${y(value).toFixed(1)}H${frame.width - PLOT_RIGHT}`}
          />
          <text className="ops-axis__label" x={frame.left - 6} y={y(value) + 4} textAnchor="end">
            {format(value)}
          </text>
        </React.Fragment>
      ))}
    </g>
  );
}

/**
 * Time labels along the bottom.
 *
 * @param props.frame The plot.
 * @param props.timeZone Zone for the labels.
 * @param props.baseline The y of the labels (default the plot's bottom).
 * @returns The labels.
 */
export function TimeAxis({ frame, timeZone, baseline }: { frame: PlotFrame; timeZone?: string; baseline?: number }) {
  const ticks = timeTicks(frame.span, frame.width - frame.left);
  const width = frame.span[1] - frame.span[0];
  return (
    <g className="ops-axis" aria-hidden>
      {ticks.map((t) => (
        <text key={t} className="ops-axis__label" x={frame.x(t)} y={(baseline ?? frame.height) - 4} textAnchor="middle">
          {width > 72 * 3_600_000
            ? new Intl.DateTimeFormat('en-GB', { month: 'short', day: 'numeric', timeZone }).format(t)
            : formatTime(t, width, timeZone)}
        </text>
      ))}
    </g>
  );
}

/**
 * Event marks: a dashed line per event in the span. An alert has a red, tighter dash; a deploy and
 * a change the muted ink — and each has its words in a `<title>`, so the shape is not the only
 * signal.
 *
 * @param props.frame The plot.
 * @param props.events The events.
 * @param props.extent Top and bottom.
 * @returns The marks.
 */
export function EventMarks({
  frame,
  events,
  extent,
}: {
  frame: PlotFrame;
  events: readonly OpsEvent[];
  extent: readonly [number, number];
}) {
  const inside = events.filter((event) => event.t > frame.span[0] && event.t < frame.span[1]);
  if (inside.length === 0) return null;
  return (
    <g aria-hidden>
      {inside.map((event) => (
        <path
          key={`${event.t}-${event.label}`}
          className={cn('ops-event', `ops-event--${event.kind}`)}
          d={`M${frame.x(event.t).toFixed(1)} ${extent[0]}V${extent[1]}`}
        >
          <title>{`${OPS_EVENT_WORDS[event.kind]}: ${event.label}`}</title>
        </path>
      ))}
    </g>
  );
}

/** Room the words "No readings" need. */
const STOPPED_LABEL_WIDTH = 84;

/**
 * The stretch after a source stopped answering: shaded, and named, so it cannot be taken for a
 * quiet time.
 *
 * @param props.frame The plot.
 * @param props.since The source's last reading, in epoch milliseconds.
 * @param props.extent Top and bottom.
 * @returns The shading up to the end of the span, or nothing when it starts after the span.
 */
export function StoppedArea({
  frame,
  since,
  extent,
}: {
  frame: PlotFrame;
  since: number;
  extent: readonly [number, number];
}) {
  if (since >= frame.span[1]) return null;
  const from = Math.max(frame.left, frame.x(since));
  const to = frame.width - PLOT_RIGHT;
  return (
    <g aria-hidden data-testid="ops-stopped">
      <rect className="ops-stopped" x={from} y={extent[0]} width={Math.max(0, to - from)} height={extent[1] - extent[0]} />
      <text className="ops-stopped__label" x={Math.min(from + 5, frame.width - STOPPED_LABEL_WIDTH)} y={extent[0] + 13}>
        No readings
      </text>
    </g>
  );
}

/**
 * A limit line — a target, an alert threshold — with its name and value printed on it.
 *
 * @param props.frame The plot.
 * @param props.y Value → y.
 * @param props.value The limit.
 * @param props.text What it is and its value (`"Alert 1%"`).
 * @returns The line, or nothing when it is above the axis.
 */
export function LimitLine({ frame, y, value, text, top }: { frame: PlotFrame; y: Scale; value: number; text: string; top: number }) {
  if (value > top) return null;
  const py = y(value);
  return (
    <g aria-hidden>
      <path className="ops-limit" d={`M${frame.left} ${py.toFixed(1)}H${frame.width - PLOT_RIGHT}`} />
      <text className="ops-limit__label" x={frame.left + 5} y={py - 5}>
        {text}
      </text>
    </g>
  );
}
