'use client';

/**
 * What a trace check found (SCT-6.6, #7408), to `docs/mockups/contract-testing/workflow-trace.html`:
 *
 * * {@link MappingCard} — **Which call is which step**: every call with its step and how it was mapped,
 *   a step picker to fix one by hand, and an amber row for each step no call reached;
 * * {@link TraceResultCard} — the step rail with verdicts and, for the step picked, each of its calls:
 *   the operation check (the Check page's own result view), the success criteria with expected and
 *   actual, and the values passed between steps. Credential values are never shown.
 */

import * as React from 'react';
import { Route } from 'lucide-react';
import { Badge, EmptyState, ErrorBanner, MethodChip, Skeleton } from '@/app/components/ui';
import { SEVERITY_LABEL, VERDICT_TEXT, shownValue } from '@lib/contracts-check';
import type { Json } from '@lib/contracts-check-payload';
import {
  resultHeading,
  unsupportedReason,
  type FlowRow,
  type MappingRow,
  type RailStep,
  type TraceReport,
  type TraceStep,
  type WorkflowStep,
} from '@lib/contracts-trace';
import { EntryResult } from '../contractsCheck/ResultCard';
import { WindowedRows } from '../contractsCheck/WindowedRows';

/** How a criterion's outcome reads. */
const CRITERION_TEXT = { passed: 'Holds', failed: 'Does not hold', unchecked: 'Unchecked' } as const;

/** How a data-flow row's outcome reads. */
const flowText = (row: FlowRow): string => (row.outcome === 'passed' ? 'Same' : row.outcome === 'unchecked' ? 'Unchecked' : row.sent ? 'Differs' : 'Not sent');

/** Props for {@link MappingCard}. */
export interface MappingCardProps {
  rows: MappingRow[];
  /** The steps no call reached. */
  missing: readonly string[];
  steps: readonly WorkflowStep[];
  /** The step each call is named as (`''` when it is detected). */
  namedAs: (exchange: number) => string;
  busy: boolean;
  onStep: (exchange: number, stepId: string) => void;
}

/**
 * Step 2: which call is which step.
 *
 * @param props - The mapping, and what fixing one does.
 * @returns The card.
 */
export function MappingCard({ rows, missing, steps, namedAs, busy, onStep }: MappingCardProps) {
  const pickable = steps.filter((step) => step.targetKind === 'operation');
  return (
    <section className="ppub-card" aria-labelledby="ctt-map-h" data-testid="ctt-mapping">
      <h2 className="ppub-card__title" id="ctt-map-h">
        <span className="ppub-step" aria-hidden>
          2
        </span>
        Which call is which step
      </h2>
      <WindowedRows
        rows={rows}
        rowKey={(row) => row.exchange}
        columns={4}
        label="Calls and their steps"
        header={
          <tr>
            <th scope="col">#</th>
            <th scope="col">Call</th>
            <th scope="col">Step</th>
            <th scope="col">How</th>
          </tr>
        }
        renderRow={(row) => (
          <tr data-row className={row.mapped ? undefined : 'ctt-row--warn'} data-testid={`ctt-call-${row.exchange}`}>
            <td className="ctk-rows__num">{row.exchange + 1}</td>
            <td className="ctk-rows__call">
              <MethodChip method={row.call.method} />
              <span className="ctk-mono ctk-rows__target" title={row.call.target}>
                {row.call.target}
              </span>
            </td>
            <td>
              <select
                className="ppub-select ctt-pick"
                aria-label={`Step of call ${row.exchange + 1}`}
                value={namedAs(row.exchange)}
                disabled={busy}
                onChange={(event) => onStep(row.exchange, event.target.value)}
                data-testid={`ctt-step-of-${row.exchange}`}
              >
                <option value="">{namedAs(row.exchange) ? 'Detect the step' : row.stepId ? `${row.stepId} (detected)` : 'Pick a step'}</option>
                {pickable.map((step) => (
                  <option key={step.stepId} value={step.stepId}>
                    {step.stepId}
                  </option>
                ))}
              </select>
            </td>
            <td className="ctt-how">{row.how}</td>
          </tr>
        )}
      />
      {missing.length > 0 ? (
        <ul className="ctt-missing" data-testid="ctt-missing">
          {missing.map((stepId) => (
            <li key={stepId} className="ctt-row--warn">
              <Badge status="warn">Missing</Badge> No call reached <code className="ctk-code">{stepId}</code>.
            </li>
          ))}
        </ul>
      ) : null}
      <p className="ppub-hint">
        Mapped by walking the workflow from its first step. Change a step by hand when the guess is wrong; an ambiguous call is never guessed.
      </p>
    </section>
  );
}

/** One call of the picked step. */
function Attempt({ step, many, document }: { step: TraceStep; many: boolean; document: Json | null }) {
  return (
    <div className="ctt-attempt" data-testid={`ctt-attempt-${step.exchange}`}>
      {many ? (
        <h4 className="ctt-attempt__title">
          Call {step.exchange + 1} · attempt {step.attempt}
          <Badge status={VERDICT_TEXT[step.verdict].status} dot>
            {VERDICT_TEXT[step.verdict].label}
          </Badge>
          {step.superseded ? <span className="ppub-hint">Retried: the next attempt counts.</span> : null}
        </h4>
      ) : null}

      <section className="ctk-group" aria-label="Operation">
        <div className="ctk-caps">Operation</div>
        {step.operation ? (
          <EntryResult entry={step.operation} props={{ document, specHref: null, ignore: [], sentLabel: 'Call has' }} />
        ) : (
          <p className="ppub-hint">The call was not checked against the step’s operation.</p>
        )}
      </section>

      {step.criteria.length > 0 ? (
        <section className="ctk-group" aria-label="Success criteria">
          <div className="ctk-caps">Success criteria</div>
          <div className="ppx__table-wrap">
            <table className="ppx__table ctx-table" data-testid="ctt-criteria">
              <thead>
                <tr>
                  <th scope="col">Expected</th>
                  <th scope="col">Actual</th>
                  <th scope="col">Outcome</th>
                </tr>
              </thead>
              <tbody>
                {step.criteria.map((criterion, index) => (
                  <tr key={`${criterion.condition}${index}`}>
                    <td className="ctt-value">
                      {criterion.expected}
                      {criterion.implicit ? <span className="ctt-note">The step declares none, so the status must be 2XX.</span> : null}
                    </td>
                    <td className="ctt-value">
                      {criterion.actual ?? '—'}
                      {criterion.outcome === 'unchecked' && criterion.message ? <span className="ctt-note">{criterion.message}</span> : null}
                    </td>
                    <td>
                      <Badge status={VERDICT_TEXT[criterion.outcome].status}>{CRITERION_TEXT[criterion.outcome]}</Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}

      {step.dataflow.length > 0 ? (
        <section className="ctk-group" aria-label="Data passed between steps">
          <div className="ctk-caps">Data passed between steps</div>
          <div className="ppx__table-wrap">
            <table className="ppx__table ctx-table" data-testid="ctt-dataflow">
              <thead>
                <tr>
                  <th scope="col">Request value</th>
                  <th scope="col">Expression</th>
                  <th scope="col">From earlier steps</th>
                  <th scope="col">Sent</th>
                  <th scope="col">Outcome</th>
                </tr>
              </thead>
              <tbody>
                {step.dataflow.map((row, index) => (
                  <tr key={`${row.target}${index}`}>
                    <td>{row.target}</td>
                    <td className="ctt-value">{row.expression}</td>
                    <td className="ctt-value">{row.credential ? 'Not shown' : 'expected' in row ? shownValue(row.expected) : '—'}</td>
                    <td className="ctt-value">{row.credential && row.sent ? 'Not shown' : 'actual' in row ? shownValue(row.actual) : '—'}</td>
                    <td>
                      <Badge status={VERDICT_TEXT[row.outcome].status}>{flowText(row)}</Badge>
                      {row.message ? <span className="ctt-note">{row.message}</span> : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}

      {step.findings.length > 0 ? (
        <ul className="ctk-findings" data-testid="ctt-findings">
          {step.findings.map((finding) => (
            <li key={`${finding.code}${finding.specPointer}`} className="ctk-finding">
              <div className="ctk-finding__head">
                <Badge status={finding.severity === 'error' ? 'failed' : 'warn'}>{SEVERITY_LABEL[finding.severity]}</Badge>
                <span className="ctk-finding__message">{finding.message}</span>
                <code className="ctk-code">{finding.code}</code>
              </div>
            </li>
          ))}
        </ul>
      ) : null}
      {step.unchecked.map((reason) => (
        <p key={reason} className="ppub-hint">
          Not checked: {reason}
        </p>
      ))}
    </div>
  );
}

/** What the Result card shows. */
export type TraceResultState =
  | { phase: 'idle' }
  | { phase: 'checking' }
  | { phase: 'failed'; failure: string; code: string | null }
  | { phase: 'done'; report: TraceReport };

/** Props for {@link TraceResultCard}. */
export interface TraceResultCardProps {
  state: TraceResultState;
  rail: RailStep[];
  steps: readonly WorkflowStep[];
  /** The step shown. */
  shown: string;
  onShow: (stepId: string) => void;
  /** The API's document, for spec fragments. */
  document: Json | null;
  onRetry: () => void;
}

/**
 * The Result card.
 *
 * @param props - The check's state, the rail and the step shown.
 * @returns The card.
 */
export function TraceResultCard({ state, rail, steps, shown, onShow, document, onRetry }: TraceResultCardProps) {
  const report = state.phase === 'done' ? state.report : null;
  const heading = report ? resultHeading(report, rail) : null;
  const picked = rail.find((step) => step.stepId === shown) ?? null;
  const stored = steps.find((step) => step.stepId === shown);
  const reason = stored ? unsupportedReason(stored) : null;
  return (
    <section className="ppub-card" aria-labelledby="ctt-result-h" aria-live="polite" data-testid="ctt-result">
      <div className="ppub-card__head">
        <div className="ctk-result-title">
          <h2 className="ppub-card__title" id="ctt-result-h">
            Result
          </h2>
          {heading ? (
            <Badge status={heading.status} dot data-testid="ctt-verdict">
              {heading.label}
            </Badge>
          ) : null}
        </div>
        {report ? <span className="ppub-hint">Checked against {report.specRef}</span> : null}
      </div>
      {state.phase === 'idle' ? (
        <EmptyState variant="compact" titleAs="h3" icon={<Route aria-hidden />} title="Nothing checked yet" description="Upload a trace or a HAR, then Check trace." data-testid="ctt-empty" />
      ) : null}
      {state.phase === 'checking' ? (
        <div className="ctt-split" role="status" aria-label="Checking the trace" data-testid="ctt-checking">
          <Skeleton className="ctt-skeleton" />
          <Skeleton className="ctt-skeleton" />
        </div>
      ) : null}
      {state.phase === 'failed' ? (
        <ErrorBanner title="The trace check could not run." description={state.failure} onRetry={onRetry} retryLabel="Try again" data-testid="ctt-error" />
      ) : null}
      {report && report.order.findings.length > 0 ? (
        <ul className="ctk-findings" aria-label="Order of the calls" data-testid="ctt-order">
          {report.order.findings.map((finding, index) => (
            <li key={`${finding.code}${index}`} className="ctk-finding">
              <div className="ctk-finding__head">
                <Badge status={finding.severity === 'error' ? 'failed' : 'warn'}>{SEVERITY_LABEL[finding.severity]}</Badge>
                <span className="ctk-finding__message">{finding.message}</span>
                <code className="ctk-code">{finding.code}</code>
              </div>
            </li>
          ))}
        </ul>
      ) : null}
      {report ? (
        <div className="ctt-split">
          <ol className="ctt-rail" aria-label="Steps of the workflow" data-testid="ctt-rail">
            {rail.map((step) => (
              <li key={step.stepId}>
                <button
                  type="button"
                  className="ctt-rail__step"
                  aria-current={step.stepId === shown ? 'step' : undefined}
                  onClick={() => onShow(step.stepId)}
                  data-testid={`ctt-rail-${step.stepId}`}
                >
                  <span className="ctt-rail__name">{step.stepId}</span>
                  <Badge status={step.badge.status} dot>
                    {step.badge.label}
                  </Badge>
                  <span className="ctt-rail__detail">{step.detail}</span>
                </button>
              </li>
            ))}
          </ol>
          {picked ? (
            <div className="ctt-step" data-testid="ctt-step">
              <h3 className="ctt-step__title">{picked.stepId}</h3>
              {picked.attempts.length === 0 ? (
                <p className="ppub-hint" data-testid="ctt-step-none">
                  {reason ? `${reason} Steps like it are not supported yet and are left out of the verdict.` : picked.badge.status === 'failed' ? 'No call of the trace reached this step.' : 'The calls took another branch of the workflow, so this step was not expected.'}
                </p>
              ) : (
                [...picked.attempts].reverse().map((step) => <Attempt key={step.exchange} step={step} many={picked.attempts.length > 1} document={document} />)
              )}
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
