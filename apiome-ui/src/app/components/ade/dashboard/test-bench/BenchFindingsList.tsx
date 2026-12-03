'use client';

/**
 * BenchFindingsList (IXH-5.3, #5115).
 *
 * The findings half of a validation result: a status line (valid / invalid / not validated —
 * never guessed), the path-anchored findings as clickable rows (click reveals the value in the
 * payload editor), and the diagnostics that limited the check, kept visually distinct from
 * failures of the payload itself.
 *
 * Since SCT-9.5 (#7480) a result that the contract rules judged — the validate call named a
 * strictness and a reading, and the schema is from an OpenAPI document — reads as a contract check
 * does ({@link SchemaEntryResult}): a verdict, **Spec expects** beside **You sent**, and the
 * required properties the payload leaves out, by name. Any other schema (a registry type, an XML
 * grammar) keeps the plain validation below, and says why strictness and reading did not apply.
 *
 * Bounded per IXH-3.6: above {@link TEST_BENCH_FINDINGS_VIRTUALIZE_ABOVE} rows the list is
 * windowed (`computeWindowedRange`, spacer rows keep the scrollbar honest, a "windowed" note
 * makes the behavior discoverable), and a server-side `truncated` report states
 * "showing X of Y findings" — truncation is never silent.
 */

import { useState } from 'react';
import { AlertTriangle, CheckCircle2, HelpCircle, XCircle } from 'lucide-react';
import { TEST_BENCH_FINDINGS_VIRTUALIZE_ABOVE } from '@/app/utils/preview-budgets';
import { computeWindowedRange } from '@/app/utils/windowed-rows';
import { Badge } from '@/app/components/ui/Badge';
import type { BenchFinding, BenchValidationPayload } from '@/app/utils/schema-test-bench';
import type { Finding, IgnoreRule } from '@lib/contracts-check';
import { judgedEntry, notJudgedReason } from '@lib/contracts-check-schema';
import { SchemaEntryResult } from './SchemaEntryResult';

/** Uniform row height for the windowed list (px). */
const FINDING_ROW_HEIGHT = 56;
/** Viewport height when the list windows (px). */
const FINDINGS_VIEWPORT_HEIGHT = 336;

export interface BenchFindingsListProps {
  /** The validation payload to render, or `null` before the first run. */
  result: BenchValidationPayload | null;
  /** Called when a finding row is activated (click/Enter) — reveals it in the editor. */
  onSelectFinding: (finding: BenchFinding) => void;
  /** This check's ignore rules, for a judged result (the Contracts page only). */
  ignore?: readonly IgnoreRule[];
  /** Ignore a judged finding; without it no finding offers **Ignore with a reason**. */
  onIgnore?: (finding: Finding) => void;
  /** Stop ignoring by rule index. */
  onStopIgnoring?: (rule: number) => void;
}

/** The status line: valid / invalid / not-validated, with the honest `valid: null` case. */
function StatusLine({ result }: { result: BenchValidationPayload }) {
  if (result.ok === false) {
    const message =
      typeof result.error === 'object' && result.error?.message
        ? result.error.message
        : 'This payload could not be checked.';
    return (
      <p
        data-testid="test-bench-status"
        className="vdlg-bench__status"
        data-tone="warn"
      >
        <AlertTriangle aria-hidden /> {message}
      </p>
    );
  }
  if (result.valid === true) {
    return (
      <p
        data-testid="test-bench-status"
        className="vdlg-bench__status"
        data-tone="ok"
      >
        <CheckCircle2 aria-hidden /> Payload is valid against the schema.
      </p>
    );
  }
  if (result.valid === false) {
    return (
      <p
        data-testid="test-bench-status"
        className="vdlg-bench__status"
        data-tone="rose"
      >
        <XCircle aria-hidden />
        Payload is invalid — {result.total_findings ?? result.findings?.length ?? 0} finding
        {(result.total_findings ?? result.findings?.length ?? 0) === 1 ? '' : 's'}.
      </p>
    );
  }
  return (
    <p
      data-testid="test-bench-status"
      className="vdlg-bench__status"
      data-tone="neutral"
    >
      <HelpCircle aria-hidden />
      No validator ran over this payload — validity was not checked.
    </p>
  );
}

/** One finding row (button so keyboard activation reveals the editor range). */
function FindingRow({
  finding,
  index,
  total,
  onSelect,
  onFocusRow,
  style,
}: {
  finding: BenchFinding;
  index: number;
  total: number;
  onSelect: (finding: BenchFinding) => void;
  onFocusRow: () => void;
  style?: React.CSSProperties;
}) {
  return (
    <li aria-setsize={total} aria-posinset={index + 1} style={style} className="list-none">
      <button
        type="button"
        data-testid={`test-bench-finding-${index}`}
        onClick={() => onSelect(finding)}
        onFocus={onFocusRow}
        style={{ height: FINDING_ROW_HEIGHT }}
        className="vdlg-bench__finding"
        title="Reveal in payload editor"
      >
        <span className="vdlg-bench__finding-head">
          <Badge variant="rose">{finding.keyword}</Badge>
          <code className="vdlg-bench__pointer mono">{finding.pointer || '(document root)'}</code>
        </span>
        <span className="vdlg-bench__finding-message">{finding.message}</span>
      </button>
    </li>
  );
}

/**
 * Render a validation result. Renders nothing before the first run so the bench opens quiet.
 */
export function BenchFindingsList({ result, onSelectFinding, ignore, onIgnore, onStopIgnoring }: BenchFindingsListProps) {
  const [scrollTop, setScrollTop] = useState(0);
  const [focusedIndex, setFocusedIndex] = useState<number | null>(null);

  if (!result) return null;

  const findings = result.findings ?? [];
  const total = result.total_findings ?? findings.length;
  const windowed = findings.length > TEST_BENCH_FINDINGS_VIRTUALIZE_ABOVE;
  const rowWindow = windowed
    ? computeWindowedRange({
        rowCount: findings.length,
        rowHeight: FINDING_ROW_HEIGHT,
        viewportHeight: FINDINGS_VIEWPORT_HEIGHT,
        scrollTop,
      })
    : { startIndex: 0, endIndex: findings.length, paddingTop: 0, paddingBottom: 0 };
  const pinnedIndex =
    windowed &&
    focusedIndex !== null &&
    focusedIndex < findings.length &&
    (focusedIndex < rowWindow.startIndex || focusedIndex >= rowWindow.endIndex)
      ? focusedIndex
      : null;

  const renderRow = (finding: BenchFinding, index: number, pinned: boolean) => (
    <FindingRow
      key={`${index}:${finding.pointer}:${finding.keyword}`}
      finding={finding}
      index={index}
      total={findings.length}
      onSelect={onSelectFinding}
      onFocusRow={() => setFocusedIndex(index)}
      style={
        pinned
          ? { position: 'absolute', top: index * FINDING_ROW_HEIGHT, left: 0, right: 0 }
          : undefined
      }
    />
  );

  const diagnostics = result.diagnostics ?? [];
  const entry = judgedEntry(result);
  const notJudged = notJudgedReason(result);

  return (
    <section data-testid="test-bench-findings" className="vdlg-stack" aria-label="Validation result">
      {entry ? (
        <SchemaEntryResult
          entry={entry}
          onReveal={(finding) => onSelectFinding({ pointer: finding.exchangePointer, keyword: finding.keyword ?? finding.code, message: finding.message })}
          ignore={ignore}
          onIgnore={onIgnore}
          onStopIgnoring={onStopIgnoring}
        />
      ) : (
        <StatusLine result={result} />
      )}

      {notJudged ? (
        <p className="hive-quiet" data-testid="test-bench-not-judged">
          Strictness and reading were not applied. {notJudged}
        </p>
      ) : null}

      {!entry && result.truncated ? (
        <p
          data-testid="test-bench-findings-truncated"
          className="vdlg-bench__truncated"
        >
          Showing {findings.length} of {total} findings — the report was truncated. Copy as curl
          and raise <span className="mono">max_findings</span> for the complete report.
        </p>
      ) : null}

      {!entry && findings.length > 0 ? (
        <div
          className={windowed ? 'overflow-y-auto' : undefined}
          style={windowed ? { height: FINDINGS_VIEWPORT_HEIGHT } : undefined}
          onScroll={(event) => setScrollTop(event.currentTarget.scrollTop)}
          role={windowed ? 'region' : undefined}
          tabIndex={windowed ? 0 : undefined}
          aria-label={windowed ? `Findings (${findings.length}, windowed)` : undefined}
        >
          {windowed ? (
            <p className="vdlg-caps">
              windowed — every finding stays reachable by scrolling
            </p>
          ) : null}
          <ul className="vdlg-bench__findings">
            {rowWindow.paddingTop > 0 && <li aria-hidden style={{ height: rowWindow.paddingTop }} />}
            {findings
              .slice(rowWindow.startIndex, rowWindow.endIndex)
              .map((finding, offset) => renderRow(finding, rowWindow.startIndex + offset, false))}
            {rowWindow.paddingBottom > 0 && (
              <li aria-hidden style={{ height: rowWindow.paddingBottom }} />
            )}
            {pinnedIndex !== null ? renderRow(findings[pinnedIndex], pinnedIndex, true) : null}
          </ul>
        </div>
      ) : null}

      {diagnostics.length > 0 ? (
        <div data-testid="test-bench-diagnostics" className="space-y-1">
          <h3 className="vdlg-caps">Diagnostics (limits on the check, not payload failures)</h3>
          <ul className="space-y-1">
            {diagnostics.map((diagnostic, index) => (
              <li
                key={`${diagnostic.code}:${index}`}
                className="vdlg-bench__diagnostic"
              >
                <AlertTriangle className="vdlg-icon-warn" aria-hidden />
                <span>
                  <code className="mono">{diagnostic.code}</code>{' '}
                  {diagnostic.message}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}
