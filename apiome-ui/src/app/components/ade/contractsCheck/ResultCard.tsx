'use client';

/**
 * The **Result** card of Check a payload (SCT-6.2, #7404), to
 * `docs/mockups/contract-testing/check.html` (Notes → States):
 *
 * * before the first check, an empty state; while checking, skeleton tiles (and for a batch, how
 *   many exchanges are being checked);
 * * a check that could not run is one banner with apiome-rest's sentence and **Try again**;
 * * a batch lists its exchanges (windowed) with each verdict, and shows the one picked;
 * * one exchange: its verdict, the operation it resolved to and how, four tiles, and its findings
 *   grouped by part — each with the spec fragment beside what was sent, where it is in the exchange
 *   and in the spec, and **Ignore with a reason**;
 * * an exchange that resolved to no operation says why, and offers the operations that tie
 *   (ambiguous) or names the methods the path has (no-method).
 */

import * as React from 'react';
import Link from 'next/link';
import { EyeOff, ScanSearch } from 'lucide-react';
import { Badge, Button, EmptyState, ErrorBanner, MethodChip, Skeleton } from '@/app/components/ui';
import {
  SEVERITY_LABEL,
  VERDICT_TEXT,
  groupFindings,
  operationName,
  resolutionText,
  resultTiles,
  shownValue,
  sideOf,
  specFragment,
  type CheckReport,
  type Finding,
  type IgnoreRule,
  type OperationRef,
  type ReportEntry,
} from '@lib/contracts-check';
import { count, type Json } from '@lib/contracts-check-payload';
import { WindowedRows } from './WindowedRows';

/** What the card shows. */
export type ResultState =
  | { phase: 'idle' }
  | { phase: 'checking'; exchanges: number }
  | { phase: 'failed'; failure: string }
  | { phase: 'done'; report: CheckReport };

/** Props for {@link ResultCard}. */
export interface ResultCardProps {
  state: ResultState;
  /** The index (in the report) of the exchange shown. */
  shown: number;
  onShow: (index: number) => void;
  /** The version's parsed document, for spec fragments; `null` when it could not be read. */
  document: Json | null;
  /** Where **Open in the spec** leads, or `null` when the project is not known. */
  specHref: string | null;
  /** This check's ignore rules (a finding's `ignored.rule` indexes them). */
  ignore: readonly IgnoreRule[];
  onIgnore: (finding: Finding, operation: OperationRef | null) => void;
  onStopIgnoring: (rule: number) => void;
  /** Pick an operation by hand and check again. */
  onPickOperation: (operation: OperationRef) => void;
  onRetry: () => void;
}

/**
 * Props for {@link EntryResult}: one exchange's result. The run page (SCT-6.5) draws it read-only —
 * without the handlers, a finding has no **Ignore with a reason** and an unresolved case offers no
 * operation to pick.
 */
export interface EntryResultProps {
  /** The version's parsed document, for spec fragments; `null` when it could not be read. */
  document: Json | null;
  /** Where **Open in the spec** leads, or `null`. */
  specHref: string | null;
  /** The ignore rules a finding's `ignored.rule` indexes (`[]` when they are not known). */
  ignore: readonly IgnoreRule[];
  onIgnore?: (finding: Finding, operation: OperationRef | null) => void;
  onStopIgnoring?: (rule: number) => void;
  onPickOperation?: (operation: OperationRef) => void;
  /** The heading over what the exchange held (`You sent` on the Check page, `Case has` on a run). */
  sentLabel?: string;
}

/** The badge tone of each severity. */
const SEVERITY_VARIANT = { error: 'danger', warning: 'warn', info: 'outline' } as const;

/**
 * The exchange a batch opens on: the first failed one, else the first unchecked, else the first.
 *
 * @param report - The report.
 * @returns The exchange's index.
 */
export function firstToShow(report: CheckReport): number {
  const pick = report.entries.find((entry) => entry.verdict === 'failed') ?? report.entries.find((entry) => entry.verdict === 'unchecked');
  return (pick ?? report.entries[0])?.index ?? 0;
}

/** A verdict as a badge. */
function VerdictBadge({ verdict }: { verdict: ReportEntry['verdict'] }) {
  return (
    <Badge status={VERDICT_TEXT[verdict].status} dot data-testid="ctk-verdict">
      {VERDICT_TEXT[verdict].label}
    </Badge>
  );
}

/** One tile of a result (`null` draws a skeleton while the check runs). */
export function Tile({ label, value }: { label: string; value: number | null }) {
  return (
    <div className="ctk-tile">
      <span className="ctk-caps">{label}</span>
      {value === null ? <Skeleton className="ctk-tile__skeleton" /> : <span className="ctk-tile__value">{value}</span>}
    </div>
  );
}

/**
 * What **Spec expects** and **You sent** show for a finding of an exchange.
 *
 * @param finding - The finding.
 * @param document - The version's parsed document, or `null`.
 * @returns The spec fragment (else what the rule expected) and what was sent; `null` for a side the
 *   report says nothing about.
 */
function exchangeSides(finding: Finding, document: Json | null): { expects: string | null; sent: string | null } {
  // A message's finding points into the version's AsyncAPI document, which this page does not hold:
  // the OpenAPI document must not answer for it.
  const pointsAtMessage = sideOf(finding.exchangePointer) === 'message';
  return {
    expects: (pointsAtMessage ? null : specFragment(document, finding.specPointer)) ?? ('expected' in finding ? shownValue(finding.expected) : null),
    sent: 'actual' in finding ? shownValue(finding.actual) : null,
  };
}

/**
 * One finding: what differs, where, and the spec beside what was sent. Shared with the payload test
 * (SCT-9.5), which says itself what each side shows and lets the place be shown in its editor.
 *
 * @param props - The finding; `expects` and `sent` (the two sides, `null` to leave one out); the
 *   ignore rule that covers it; and what it can do — `null` handlers draw no button, and `onReveal`
 *   makes the finding's place a button.
 * @returns The list item.
 */
export function FindingBlock({
  finding,
  expects: fragment,
  sent,
  rule,
  sentLabel,
  onIgnore,
  onStopIgnoring,
  onReveal,
}: {
  finding: Finding;
  expects: string | null;
  sent: string | null;
  rule: IgnoreRule | null;
  sentLabel: string;
  onIgnore: (() => void) | null;
  onStopIgnoring: (() => void) | null;
  onReveal?: () => void;
}) {
  const where = `at ${finding.exchangePointer || '/'}${finding.specPointer ? ` · spec #${finding.specPointer}` : ''}`;
  return (
    <li className={finding.ignored ? 'ctk-finding ctk-finding--ignored' : 'ctk-finding'} data-testid="ctk-finding">
      <div className="ctk-finding__head">
        {finding.ignored ? <Badge variant="outline">Ignored</Badge> : <Badge variant={SEVERITY_VARIANT[finding.severity]}>{SEVERITY_LABEL[finding.severity]}</Badge>}
        <span className="ctk-finding__message">{finding.message}</span>
        <code className="ctk-code">{finding.code}</code>
      </div>
      {onReveal ? (
        <button type="button" className="ctk-finding__where ctk-finding__reveal" title="Show in the payload editor" onClick={onReveal} data-testid="ctk-finding-reveal">
          {where}
        </button>
      ) : (
        <p className="ctk-finding__where">{where}</p>
      )}
      {fragment !== null || sent !== null ? (
        <div className="ctk-compare">
          {fragment !== null ? (
            <div>
              <div className="ctk-caps">Spec expects</div>
              <pre className="ctk-pre ctk-pre--spec">{fragment}</pre>
            </div>
          ) : null}
          {sent !== null ? (
            <div>
              <div className="ctk-caps">{sentLabel}</div>
              <pre className="ctk-pre ctk-pre--sent">{sent}</pre>
            </div>
          ) : null}
        </div>
      ) : null}
      {finding.ignored ? (
        <div className="ctk-finding__actions">
          <span className="ppub-hint">
            {onStopIgnoring ? 'Ignored for this check' : 'Ignored'}: {rule?.reason || finding.ignored.reason}
          </span>
          {onStopIgnoring ? (
            <Button size="sm" variant="outline" onClick={onStopIgnoring}>
              Stop ignoring
            </Button>
          ) : null}
        </div>
      ) : onIgnore ? (
        <div className="ctk-finding__actions">
          <Button size="sm" variant="outline" onClick={onIgnore}>
            <EyeOff aria-hidden />
            Ignore with a reason
          </Button>
        </div>
      ) : null}
    </li>
  );
}

/**
 * One exchange's result: the operation it resolved to, four tiles, and its findings grouped by part,
 * each with the spec fragment beside what the exchange held.
 *
 * @param props - The exchange and what a finding can do (see {@link EntryResultProps}).
 * @returns The result.
 */
export function EntryResult({ entry, props }: { entry: ReportEntry; props: EntryResultProps }) {
  const tiles = resultTiles(entry);
  const { resolution } = entry;
  const operation = resolution.operation;
  const groups = groupFindings(entry.findings);
  const resolved = resolution.outcome === 'matched' || resolution.outcome === 'hint-mismatch';
  return (
    <div className="ctk-entry" data-testid="ctk-entry-result">
      {operation ? (
        <p className="ctk-operation" data-testid="ctk-resolved">
          <MethodChip method={operation.method} block={false} />
          <span className="ctk-mono">{operation.path}</span>
          <span className="ppub-hint">
            {operation.operationId ? `${operation.operationId} · ` : ''}
            {resolutionText(resolution)}
          </span>
          {props.specHref ? (
            <Link className="ctk-link" href={props.specHref} data-testid="ctk-open-spec">
              Open in the spec
            </Link>
          ) : null}
        </p>
      ) : null}
      <div className="ctk-tiles" data-testid="ctk-tiles">
        <Tile label="Errors" value={tiles.errors} />
        <Tile label="Warnings" value={tiles.warnings} />
        <Tile label="Unchecked" value={tiles.unchecked} />
        <Tile label="Ignored" value={tiles.ignored} />
      </div>

      {!resolved ? (
        <div className="ctk-unresolved" data-testid="ctk-unresolved">
          <p className="ctk-unresolved__title">
            {entry.message ? 'No message was checked' : 'No operation was checked'}:{' '}
            {resolution.reason || entry.reason || (entry.message ? 'it matches no message of this version' : 'the request matches no operation of this version')}
            {/[.!?]$/.test(resolution.reason || entry.reason || '') ? '' : '.'}
          </p>
          {entry.message ? (
            resolution.candidates.length > 0 ? (
              <p className="ppub-hint" data-testid="ctk-message-candidates">
                It could be {resolution.candidates.map((candidate) => candidate.operationId ?? candidate.path).join(', ')}. Add “messageId” to the message to name one.
              </p>
            ) : null
          ) : resolution.candidates.length > 0 && !props.onPickOperation ? (
            <p className="ppub-hint">
              More than one operation fits: {resolution.candidates.map((candidate) => `${candidate.method} ${candidate.path}`).join(', ')}.
            </p>
          ) : resolution.candidates.length > 0 ? (
            <>
              <p className="ppub-hint">More than one operation fits. Pick the one this exchange belongs to:</p>
              <div className="ctk-candidates">
                {resolution.candidates.map((candidate) => (
                  <Button key={`${candidate.method} ${candidate.path}`} size="sm" variant="outline" onClick={() => props.onPickOperation?.(candidate)}>
                    Check against {candidate.method} {candidate.path}
                    {candidate.operationId ? ` · ${candidate.operationId}` : ''}
                  </Button>
                ))}
              </div>
            </>
          ) : resolution.methods.length > 0 ? (
            <p className="ppub-hint">
              This path has {resolution.methods.join(', ')}.{props.onPickOperation ? ' Change the method, or pick the operation under Against.' : ''}
            </p>
          ) : props.onPickOperation ? (
            <p className="ppub-hint">Pick the operation under Against to check this exchange against it.</p>
          ) : null}
        </div>
      ) : entry.verdict === 'passed' && tiles.errors === 0 && groups.length === 0 ? (
        <p className="ctk-passed" data-testid="ctk-passed">
          Every part of the {entry.message ? 'message' : 'exchange'} fits{' '}
          {operation ? <code className="ctk-code">{operationName(operation)}</code> : entry.message ? 'its message' : 'its operation'}.
        </p>
      ) : entry.reason ? (
        <p className="ppub-hint" data-testid="ctk-reason">
          {entry.reason}
        </p>
      ) : null}

      {groups.map((group) => (
        <section key={`${group.side}/${group.part}`} className="ctk-group" aria-label={group.title}>
          <h3 className="ctk-caps">{group.title}</h3>
          <ul className="ctk-findings">
            {group.findings.map((finding, position) => (
              <FindingBlock
                key={`${finding.code}${finding.exchangePointer}${position}`}
                finding={finding}
                {...exchangeSides(finding, props.document)}
                rule={finding.ignored ? (props.ignore[finding.ignored.rule] ?? null) : null}
                sentLabel={props.sentLabel ?? 'You sent'}
                onIgnore={props.onIgnore ? () => props.onIgnore?.(finding, operation) : null}
                onStopIgnoring={props.onStopIgnoring ? () => finding.ignored && props.onStopIgnoring?.(finding.ignored.rule) : null}
              />
            ))}
          </ul>
        </section>
      ))}

      {entry.unchecked.length > 0 ? (
        <section className="ctk-group" aria-label="Not checked">
          <h3 className="ctk-caps">Not checked</h3>
          <ul className="ctk-findings">
            {entry.unchecked.map((part) => (
              <li key={`${part.part}${part.exchangePointer}`} className="ctk-finding" data-testid="ctk-unchecked-part">
                <div className="ctk-finding__head">
                  <Badge variant="outline">Unchecked</Badge>
                  <span className="ctk-finding__message">{part.reason}</span>
                </div>
                <p className="ctk-finding__where">at {part.exchangePointer || '/'}</p>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}

/**
 * The Result card.
 *
 * @param props - The check's state and what a finding can do.
 * @returns The card.
 */
export function ResultCard(props: ResultCardProps) {
  const { state } = props;
  const report = state.phase === 'done' ? state.report : null;
  const entry = report ? (report.entries.find((item) => item.index === props.shown) ?? report.entries[0] ?? null) : null;
  const batch = report !== null && report.entries.length > 1;
  return (
    <section className="ppub-card" aria-labelledby="ctk-result-h" aria-live="polite" data-testid="ctk-result">
      <div className="ppub-card__head">
        <div className="ctk-result-title">
          <h2 className="ppub-card__title" id="ctk-result-h">
            Result
          </h2>
          {report && !batch && entry ? <VerdictBadge verdict={entry.verdict} /> : null}
          {report && batch ? <VerdictBadge verdict={report.verdict} /> : null}
        </div>
        {report && batch ? (
          <span className="ppub-hint" data-testid="ctk-batch-summary">
            {count(report.entries.length, 'exchange')}: {report.byVerdict.passed} passed · {report.byVerdict.failed} failed · {report.byVerdict.unchecked}{' '}
            unchecked
          </span>
        ) : null}
      </div>

      {state.phase === 'idle' ? (
        <EmptyState
          variant="compact"
          titleAs="h3"
          icon={<ScanSearch aria-hidden />}
          title="Nothing checked yet"
          description="Paste a request or a response, then Check."
          data-testid="ctk-result-empty"
        />
      ) : null}

      {state.phase === 'checking' ? (
        <div data-testid="ctk-result-checking">
          <p className="ppub-hint" role="status">
            {state.exchanges > 1 ? `Checking ${count(state.exchanges, 'exchange')}…` : 'Checking…'}
          </p>
          <div className="ctk-tiles">
            <Tile label="Errors" value={null} />
            <Tile label="Warnings" value={null} />
            <Tile label="Unchecked" value={null} />
            <Tile label="Ignored" value={null} />
          </div>
        </div>
      ) : null}

      {state.phase === 'failed' ? (
        <ErrorBanner
          title="The check could not run."
          description={state.failure}
          onRetry={props.onRetry}
          retryLabel="Try again"
          data-testid="ctk-result-error"
        />
      ) : null}

      {report && batch ? (
        <WindowedRows
          rows={report.entries}
          rowKey={(item) => item.index}
          columns={3}
          label="Checked exchanges"
          data-testid="ctk-batch"
          header={
            <tr>
              <th scope="col">Verdict</th>
              <th scope="col">Call</th>
              <th scope="col">Operation</th>
            </tr>
          }
          renderRow={(item) => (
            <tr data-row data-testid="ctk-batch-row" aria-current={entry?.index === item.index ? 'true' : undefined}>
              <td>
                <button type="button" className="ctk-rows__open" onClick={() => props.onShow(item.index)}>
                  <Badge status={VERDICT_TEXT[item.verdict].status} dot>
                    {VERDICT_TEXT[item.verdict].label}
                  </Badge>
                  <span className="sr-only">
                    {' '}
                    — show the findings of {item.name ?? `${item.method ?? ''} ${item.target ?? `exchange ${item.index + 1}`}`}
                  </span>
                </button>
              </td>
              <td className="ctk-rows__call">
                <MethodChip method={item.method} />
                <span className="ctk-mono ctk-rows__target" title={item.target ?? undefined}>
                  {item.target ?? item.name ?? `Exchange ${item.index + 1}`}
                </span>
              </td>
              <td className="ctk-mono">{item.resolution.operation ? operationName(item.resolution.operation) : item.message ? 'No message' : 'No operation'}</td>
            </tr>
          )}
        />
      ) : null}

      {entry ? <EntryResult entry={entry} props={props} /> : null}

      {report ? (
        <p className="ppub-hint" data-testid="ctk-credentials-note">
          Credential values are never shown or kept: the check only looks for a credential where the operation needs one.
        </p>
      ) : null}
    </section>
  );
}

export default ResultCard;
