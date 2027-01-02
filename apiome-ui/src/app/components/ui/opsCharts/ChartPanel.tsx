'use client';

/**
 * `<ChartPanel>` — the frame every operations chart sits in (OPS-1.7, #8178).
 *
 * Title, where the number comes from, a **Data** button that opens the chart's numbers as a
 * table, and a legend whose entries are buttons: press one to hide that series, press it again
 * to bring it back. Hiding the last visible series brings them all back, so a chart can never be
 * emptied by accident.
 *
 * Layout follows `docs/mockups/ops-dashboard/index.html`: panels sit in a 12-column grid with a
 * 2 px gap (`.ops-grid`), and `span` picks how many columns a panel takes.
 */

import * as React from 'react';
import { cn } from '@lib/utils';
import { Button } from '../Button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '../Dialog';
import { chartCategoricalStyle, chartSeriesStyle, type ChartSeriesTone } from '../mcp/charts/chartTokens';

/** How many of the 12 grid columns a panel takes. */
export type PanelSpan = 3 | 4 | 6 | 8 | 12;

/** One legend entry. */
export interface LegendEntry {
  /** Stable id. */
  id: string;
  /** Series name, printed beside the swatch (colour is never the only signal). */
  name: string;
  /** Its colour; defaults to its place in the categorical order. */
  tone?: ChartSeriesTone;
}

/** A chart's numbers as a table: header cells and rows of text. */
export interface ChartTable {
  /** Column headings; the first is the row heading (usually Time). */
  columns: readonly string[];
  /** Rows of cell text. */
  rows: readonly (readonly string[])[];
}

/** Props for {@link ChartPanel}. */
export interface ChartPanelProps {
  /** The chart's title. */
  title: string;
  /**
   * A line on the numbers' state, printed small beside the title (`"Counted 12 min ago"`). The
   * source itself is named by {@link PanelSourceContext}, and printed before it.
   */
  source?: string;
  /** A longer note on the source, shown as its tooltip. */
  sourceNote?: string;
  /** Grid columns to take (default 4). */
  span?: PanelSpan;
  /** Legend entries; a legend is drawn when there are two or more. */
  legend?: readonly LegendEntry[];
  /** Draw the swatches as boxes (stacks, bars) rather than lines. */
  boxSwatches?: boolean;
  /** Ids of hidden series. */
  hidden?: ReadonlySet<string>;
  /** A legend entry was pressed. */
  onToggle?: (id: string) => void;
  /** Builds the Data dialog's table; no button when absent (a chart that already is a table). */
  table?: () => ChartTable;
  /** Extra note under the table, such as a limit line's value. */
  tableNote?: string;
  /** The plot. */
  children: React.ReactNode;
  /** Extra class on the panel. */
  className?: string;
  /** `data-testid` of the panel. */
  testId?: string;
}

/** Where a panel's numbers come from: a short name, and a sentence on what that is. */
export interface PanelSourceName {
  /** Names the source in the page's own data (`data-source`). */
  id: string;
  /** The name printed in the header (`"PostgreSQL views"`). */
  name: string;
  /** What it is, as the name's tooltip. */
  note?: string;
}

/**
 * The source of the panel drawn inside it (OPS-1.22, #8195).
 *
 * Whoever places a panel names its source here; every panel's header then prints it
 * ({@link PanelSource}), whatever draws the panel.
 */
export const PanelSourceContext = React.createContext<PanelSourceName | null>(null);

/**
 * The source's name in a panel's header, or nothing where none was named.
 *
 * @returns The name, with what it is as its tooltip.
 */
export function PanelSource() {
  const from = React.useContext(PanelSourceContext);
  if (!from) return null;
  return (
    <span className="ops-panel__source ops-panel__source--named" title={from.note} data-source={from.id}>
      {from.name}
    </span>
  );
}

/** The grid class for each span. */
const SPAN_CLASS: Readonly<Record<PanelSpan, string>> = {
  3: 'ops-panel--w3',
  4: '',
  6: 'ops-panel--w6',
  8: 'ops-panel--w8',
  12: 'ops-panel--w12',
};

/**
 * The text class a legend entry paints its swatch with.
 *
 * @param entry The entry.
 * @param index Its place, for the default tone.
 * @returns A `text-*` class.
 */
export function legendTextClass(entry: { tone?: ChartSeriesTone }, index: number): string {
  return (entry.tone ? chartSeriesStyle(entry.tone) : chartCategoricalStyle(index)).textClass;
}

/**
 * Hidden-series state for one chart.
 *
 * @param ids Every series' id, in order.
 * @returns The hidden set and a toggle that never leaves every series hidden.
 */
export function useHiddenSeries(ids: readonly string[]): [ReadonlySet<string>, (id: string) => void] {
  const [hidden, setHidden] = React.useState<ReadonlySet<string>>(() => new Set());
  const key = ids.join('\u0000');
  const toggle = React.useCallback(
    (id: string) => {
      setHidden((current) => {
        const next = new Set(current);
        if (next.has(id)) next.delete(id);
        else next.add(id);
        const all = key.split('\u0000');
        return all.every((each) => next.has(each)) ? new Set() : next;
      });
    },
    [key],
  );
  return [hidden, toggle];
}

/**
 * Render a panel. See {@link ChartPanelProps}.
 *
 * @returns A `<section>` labelled by its title.
 */
export function ChartPanel({
  title,
  source,
  sourceNote,
  span = 4,
  legend,
  boxSwatches = false,
  hidden,
  onToggle,
  table,
  tableNote,
  children,
  className,
  testId,
}: ChartPanelProps) {
  const headingId = React.useId();
  const [open, setOpen] = React.useState(false);
  const data = open && table ? table() : null;

  return (
    <section
      className={cn('ops-panel', SPAN_CLASS[span], className)}
      aria-labelledby={headingId}
      data-testid={testId}
    >
      <header className="ops-panel__header">
        <h3 id={headingId} className="ops-panel__title">
          {title}
        </h3>
        <PanelSource />
        {source ? (
          <span className="ops-panel__source" title={sourceNote}>
            {source}
          </span>
        ) : null}
        {table ? (
          <Button
            variant="ghost"
            size="sm"
            className="ops-panel__data"
            onClick={() => setOpen(true)}
            aria-label={`Data for ${title}`}
          >
            Data
          </Button>
        ) : null}
      </header>
      {legend && legend.length > 1 ? (
        <div className="ops-legend" role="group" aria-label={`Series in ${title}`}>
          {legend.map((entry, index) => {
            const off = hidden?.has(entry.id) ?? false;
            return (
              <button
                key={entry.id}
                type="button"
                className={cn('ops-legend__item', legendTextClass(entry, index))}
                aria-pressed={!off}
                data-off={off || undefined}
                onClick={() => onToggle?.(entry.id)}
                title={off ? `Show ${entry.name}` : `Hide ${entry.name}`}
              >
                <i className={cn('ops-legend__swatch', boxSwatches && 'ops-legend__swatch--box')} aria-hidden />
                <span className="ops-legend__name">{entry.name}</span>
              </button>
            );
          })}
        </div>
      ) : null}
      <div className="ops-panel__plot">{children}</div>
      {table ? (
        <Dialog open={open} onOpenChange={setOpen}>
          <DialogContent size="xl">
            <DialogHeader>
              <DialogTitle>{title}</DialogTitle>
              <DialogDescription>
                {tableNote ?? 'Every reading in the span on screen.'}
              </DialogDescription>
            </DialogHeader>
            {data ? <ChartDataTable table={data} caption={`${title}, as numbers`} /> : null}
          </DialogContent>
        </Dialog>
      ) : null}
    </section>
  );
}

/**
 * A chart's numbers as a table.
 *
 * @param props.table The cells.
 * @param props.caption What the table is (read out, not shown).
 * @returns A scrolling table.
 */
export function ChartDataTable({ table, caption }: { table: ChartTable; caption: string }) {
  return (
    <div className="ops-table-scroll" tabIndex={0} role="region" aria-label={caption}>
      <table className="ops-table">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr>
            {table.columns.map((column, index) => (
              <th key={`${column}-${index}`} scope="col">
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.rows.map((row, r) => (
            <tr key={r}>
              {row.map((cell, c) =>
                c === 0 ? (
                  <th key={c} scope="row">
                    {cell}
                  </th>
                ) : (
                  <td key={c}>{cell}</td>
                ),
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
