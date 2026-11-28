'use client';

/**
 * The sources of **Generate a pact from a mock** beside recording (PFX-9.5, #7323), built to
 * `docs/mockups/contracts/pact-from-mock.html`:
 *
 * * {@link SourceChoice} — the radio group: **Record a session**, **Use past traffic**,
 *   **Build from scenarios**, **Keep it current from CI** (PFX-9.6, its panel in `CiPanel.tsx`);
 * * {@link TrafficPanel} — **From**, **Caller** and **Environment label** (shown, disabled, with
 *   why: captured calls carry no environment label), and the line of what the range holds;
 * * {@link ScenarioPanel} — operations × scenarios: each servable pair a checkbox, each pair the
 *   mock cannot serve a `—` that says why when chosen.
 *
 * Each panel only shows and reports; the page owns the state and generates the pact.
 */

import * as React from 'react';
import Link from 'next/link';
import { Label, MethodChip } from '@/app/components/ui';
import { badgeVariants } from '@/app/components/ui/Badge';
import {
  ENVIRONMENT_UNAVAILABLE,
  FROM_MOCK_SOURCES,
  SOURCE_CHOICES,
  TRAFFIC_WINDOWS,
  callerLabel,
  cellOf,
  disabledCount,
  pairKey,
  scenarioCountLine,
  trafficLine,
  type FromMockSource,
  type MatrixCell,
  type ScenarioMatrix,
  type TrafficSummary,
  type TrafficWindow,
} from '@lib/pact-from-mock-sources';

/** Where the version's scenarios are edited (the Published page's **Mock → Scenarios**). */
export const EDIT_SCENARIOS_ROUTE = '/ade/dashboard/published';

// --- the source ------------------------------------------------------------------------------------

/** What {@link SourceChoice} shows and does. */
export interface SourceChoiceProps {
  value: FromMockSource;
  onChange: (source: FromMockSource) => void;
  /** While recording, the source cannot change. */
  disabled: boolean;
}

/**
 * **Where the interactions come from** — the four sources as selectable cards.
 *
 * @param props - The choice.
 * @returns The radio group.
 */
export function SourceChoice({ value, onChange, disabled }: SourceChoiceProps) {
  return (
    <fieldset className="pfm-sources" data-testid="pfm-sources">
      <legend className="sr-only">Source</legend>
      {FROM_MOCK_SOURCES.map((source) => (
        <label
          key={source}
          className={source === value ? 'ver-radio-card is-selected' : 'ver-radio-card'}
          data-testid={`pfm-source-${source}`}
        >
          <input
            type="radio"
            name="pfm-source"
            value={source}
            checked={source === value}
            disabled={disabled && source !== value}
            onChange={() => onChange(source)}
          />
          <span>
            <span className="ver-radio-card__title">
              {SOURCE_CHOICES[source].title}
              {SOURCE_CHOICES[source].badge ? (
                <>
                  {' '}
                  {/* A span, not <Badge/> (a div): it sits inside the card's label text. */}
                  <span className={badgeVariants({ variant: 'honey' })}>
                    {SOURCE_CHOICES[source].badge}
                  </span>
                </>
              ) : null}
            </span>
            <span className="ver-radio-card__desc">{SOURCE_CHOICES[source].description}</span>
          </span>
        </label>
      ))}
    </fieldset>
  );
}

// --- past traffic ----------------------------------------------------------------------------------

/** What {@link TrafficPanel} shows and does. */
export interface TrafficPanelProps {
  window: TrafficWindow;
  onWindow: (window: TrafficWindow) => void;
  /** `''` for any caller, else an API key id or `none`. */
  caller: string;
  onCaller: (caller: string) => void;
  summary: TrafficSummary | null;
  loading: boolean;
  /** Why the history could not be read, or why it cannot be read yet. */
  problem: string | null;
}

/**
 * **Use past traffic** — the window, the caller and what the range holds.
 *
 * @param props - The filters and the summary.
 * @returns The panel.
 */
export function TrafficPanel({
  window,
  onWindow,
  caller,
  onCaller,
  summary,
  loading,
  problem,
}: TrafficPanelProps) {
  const callers = summary?.callers ?? [];
  const known = !caller || callers.some((item) => item.id === caller);
  return (
    <div className="pfm-record" data-testid="pfm-traffic">
      <div className="pfm-record__head">
        <span className="pfm-record__title">Use past traffic</span>
      </div>
      <div className="pfm-traffic">
        <div className="ppub-field">
          <Label htmlFor="pfm-traffic-window">From</Label>
          <select
            id="pfm-traffic-window"
            className="ppub-select"
            value={window}
            onChange={(event) => onWindow(event.target.value as TrafficWindow)}
          >
            {TRAFFIC_WINDOWS.map((item) => (
              <option key={item.id} value={item.id}>
                {item.label}
              </option>
            ))}
          </select>
        </div>
        <div className="ppub-field">
          <Label htmlFor="pfm-traffic-caller">Caller</Label>
          <select
            id="pfm-traffic-caller"
            className="ppub-select"
            value={caller}
            onChange={(event) => onCaller(event.target.value)}
          >
            <option value="">Anyone</option>
            {known ? null : <option value={caller}>The chosen caller (no calls in range)</option>}
            {callers.map((item) => (
              <option key={item.id} value={item.id}>
                {callerLabel(item)}
              </option>
            ))}
          </select>
        </div>
        <div className="ppub-field">
          <Label htmlFor="pfm-traffic-environment">Environment label</Label>
          <select
            id="pfm-traffic-environment"
            className="ppub-select"
            defaultValue="any"
            disabled
            aria-describedby="pfm-traffic-environment-hint"
          >
            <option value="any">Any</option>
          </select>
          <p className="ppub-hint" id="pfm-traffic-environment-hint">
            {ENVIRONMENT_UNAVAILABLE}
          </p>
        </div>
      </div>
      <p
        className={problem ? 'ppub-hint ppub-hint--danger' : 'ppub-hint'}
        role="status"
        data-testid="pfm-traffic-line"
      >
        {problem ??
          (loading ? 'Reading the capture history…' : summary ? trafficLine(summary) : '')}
      </p>
    </div>
  );
}

// --- scenarios -------------------------------------------------------------------------------------

/** What {@link ScenarioPanel} shows and does. */
export interface ScenarioPanelProps {
  matrix: ScenarioMatrix | null;
  loading: boolean;
  /** Why the matrix could not be read, or why it cannot be read yet. */
  problem: string | null;
  ticks: ReadonlySet<string>;
  onTick: (operation: string, scenario: string, ticked: boolean) => void;
}

/**
 * **Build from scenarios** — operations × scenarios.
 *
 * @param props - The matrix and the ticks.
 * @returns The panel.
 */
export function ScenarioPanel({ matrix, loading, problem, ticks, onTick }: ScenarioPanelProps) {
  const [why, setWhy] = React.useState<MatrixCell | null>(null);
  const disabled = matrix ? disabledCount(matrix) : 0;
  const ticked = matrix
    ? matrix.operations.reduce(
        (sum, row) =>
          sum +
          matrix.scenarios.filter(
            (column) =>
              ticks.has(pairKey(row.operation, column.name)) &&
              cellOf(matrix, row.operation, column.name).servable,
          ).length,
        0,
      )
    : 0;
  const lead =
    problem ??
    (loading
      ? 'Reading the mock’s scenarios…'
      : matrix && !matrix.operations.length
        ? (matrix.specReason ?? 'The mocked spec declares no operations.')
        : null);
  return (
    <div className="pfm-record" data-testid="pfm-scenarios">
      <div className="pfm-record__head">
        <span className="pfm-record__title">Operations × scenarios</span>
      </div>
      {lead || !matrix ? (
        <p
          className={problem ? 'ppub-hint ppub-hint--danger' : 'ppub-hint'}
          role="status"
          data-testid="pfm-scenarios-lead"
        >
          {lead ?? ''}
        </p>
      ) : (
        <>
          <div className="ppub-table-wrap pfm-matrix-wrap">
            <table className="ppub-table pfm-matrix" data-testid="pfm-matrix">
              <thead>
                <tr>
                  <th scope="col">Operation</th>
                  {matrix.scenarios.map((column) => (
                    <th
                      key={column.name}
                      scope="col"
                      className="pfm-matrix__scenario"
                      title={column.description ?? undefined}
                    >
                      {column.name}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {matrix.operations.map((row) => (
                  <tr key={row.operation} data-testid="pfm-matrix-row">
                    <th scope="row" className="pfm-matrix__operation">
                      <span className="pfm-request">
                        <MethodChip method={row.method} />
                        <span className="ppx__mono">{row.path}</span>
                      </span>
                    </th>
                    {matrix.scenarios.map((column) => {
                      const cell = cellOf(matrix, row.operation, column.name);
                      const label = `${row.operation} in ${column.name}`;
                      return (
                        <td key={column.name} className="pfm-matrix__cell">
                          {cell.servable ? (
                            <input
                              type="checkbox"
                              className="pfm-check"
                              checked={ticks.has(pairKey(row.operation, column.name))}
                              onChange={(event) => {
                                setWhy(null);
                                onTick(row.operation, column.name, event.target.checked);
                              }}
                              aria-label={`${label}${cell.status ? `, answers ${cell.status}` : ''}`}
                              title={cell.note ?? undefined}
                              data-testid="pfm-matrix-tick"
                            />
                          ) : (
                            <button
                              type="button"
                              className={
                                why &&
                                why.operation === cell.operation &&
                                why.scenario === cell.scenario
                                  ? 'pfm-matrix__off is-active'
                                  : 'pfm-matrix__off'
                              }
                              aria-label={`${label}: the mock cannot serve it. Show why`}
                              aria-controls="pfm-matrix-why"
                              title={cell.reason ?? undefined}
                              onClick={() => setWhy(cell)}
                              data-testid="pfm-matrix-off"
                            >
                              —
                            </button>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="ppub-hint" id="pfm-matrix-why" role="status" data-testid="pfm-matrix-why">
            {why ? (
              <>
                <span className="pfm-matrix__why">
                  {why.operation} · {why.scenario}:
                </span>{' '}
                {why.reason}
              </>
            ) : (
              <>
                {scenarioCountLine(ticked, disabled)}{' '}
                <Link href={EDIT_SCENARIOS_ROUTE} className="pfm-link">
                  Edit scenarios
                </Link>
              </>
            )}
          </p>
          {matrix.truncated ? (
            <p className="ppub-hint" data-testid="pfm-matrix-truncated">
              The first {matrix.operations.length} of {matrix.operationsTotal} operations are
              listed.
            </p>
          ) : null}
          {matrix.settingsProblem ? (
            <p className="ppub-hint ppub-hint--danger" data-testid="pfm-matrix-settings">
              {matrix.settingsProblem}
            </p>
          ) : null}
        </>
      )}
    </div>
  );
}
