'use client';

/**
 * `<OpsTimeToolbar>` — the controls every chart on the page answers to (OPS-1.7, #8178).
 *
 * The mockup's sticky bar: the range buttons (optional — the page owns the range), the span on
 * screen in words, **Reset zoom** while zoomed, and **Compare with previous period**. Buttons that
 * hold a state say so with `aria-pressed`, not only with their fill.
 */

import * as React from 'react';
import { Button } from '../Button';
import { useOpsTime } from './OpsTimeContext';
import { formatTime } from './opsChartModel';

/** A range the reader can pick. */
export interface RangeChoice {
  /** Id (`"6h"`). */
  id: string;
  /** Label (`"6h"`). */
  label: string;
}

/** Props for {@link OpsTimeToolbar}. */
export interface OpsTimeToolbarProps {
  /** Ranges to offer; none, and the range is not the reader's to change here. */
  ranges?: readonly RangeChoice[];
  /** The range picked. */
  selected?: string;
  /** A range was picked. */
  onRange?: (id: string) => void;
}

/**
 * Render the toolbar. See {@link OpsTimeToolbarProps}.
 *
 * @returns The toolbar.
 */
export function OpsTimeToolbar({ ranges, selected, onRange }: OpsTimeToolbarProps) {
  const { span, zoom, setZoom, compare, setCompare, timeZone } = useOpsTime();
  const wide = 99 * 3_600_000;
  return (
    <div className="ops-toolbar" role="toolbar" aria-label="Time">
      {ranges && ranges.length ? (
        <div className="ops-toolbar__group" role="group" aria-label="Time range">
          {ranges.map((range) => (
            <Button
              key={range.id}
              size="sm"
              variant={!zoom && range.id === selected ? 'primary' : 'ghost'}
              aria-pressed={!zoom && range.id === selected}
              onClick={() => onRange?.(range.id)}
            >
              {range.label}
            </Button>
          ))}
        </div>
      ) : null}
      {zoom ? (
        <Button size="sm" variant="honey" onClick={() => setZoom(null)}>
          Reset zoom
        </Button>
      ) : null}
      <Button size="sm" variant={compare ? 'primary' : 'outline'} aria-pressed={compare} onClick={() => setCompare(!compare)}>
        Compare with previous period
      </Button>
      <span className="ops-toolbar__span" aria-live="polite">
        {formatTime(span[0], wide, timeZone)} to {formatTime(span[1], wide, timeZone)}
      </span>
    </div>
  );
}
