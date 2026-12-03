'use client';

/**
 * The result of one payload check on a published page — SCT-7.5 (#7416).
 *
 * The findings view of the workspace's Check page, read from the same model (`lib/contracts/report`):
 * the verdict, the counts, the operation, and the findings grouped by part with the spec fragment
 * beside what was sent. Nothing can be ignored or saved here.
 */

import {
  SEVERITY_LABEL,
  VERDICT_TEXT,
  groupFindings,
  operationName,
  resolutionText,
  resultTiles,
  shownValue,
  specFragment,
  type Finding,
  type ReportEntry,
} from '../../../../lib/contracts/report';

/** The spec fragment apiome-rest sent with a schema check's finding (SCT-9.3), as text. */
function fragmentSent(finding: Finding): string | null {
  return finding.specFragment === undefined ? null : shownValue(finding.specFragment);
}

/** One finding: what differs, where, and the spec beside what was sent. */
function FindingRow({ finding, spec }: { finding: Finding; spec: unknown }) {
  const expected = specFragment(spec, finding.specPointer) ?? fragmentSent(finding) ?? ('expected' in finding ? shownValue(finding.expected) : null);
  const sent = 'actual' in finding ? shownValue(finding.actual) : null;
  return (
    <li className="cpl-finding" data-testid="payload-finding">
      <p className="cpl-finding__head">
        <span className={`cpl-badge cpl-badge--${finding.severity}`}>{SEVERITY_LABEL[finding.severity]}</span>
        <span>{finding.message}</span>
        <code className="cpl-code">{finding.code}</code>
      </p>
      <p className="cpl-hint">
        at {finding.exchangePointer || '/'}
        {finding.specPointer ? ` · spec #${finding.specPointer}` : ''}
      </p>
      {(expected !== null || sent !== null) && (
        <div className="cpl-compare">
          {expected !== null && (
            <div>
              <div className="cpl-caps">Spec expects</div>
              <pre className="cpl-pre">{expected}</pre>
            </div>
          )}
          {sent !== null && (
            <div>
              <div className="cpl-caps">You sent</div>
              <pre className="cpl-pre">{sent}</pre>
            </div>
          )}
        </div>
      )}
    </li>
  );
}

/**
 * Draw the result of one exchange, or of one payload checked against a schema (SCT-9.11).
 *
 * @param props.entry - Its report entry.
 * @param props.spec - The version's loaded document, for spec fragments.
 * @returns The result.
 */
export function PayloadFindings({ entry, spec }: { entry: ReportEntry; spec: unknown }) {
  const tiles = resultTiles(entry);
  const { operation } = entry.resolution;
  const { schema } = entry;
  // A payload has no request or response side, so its findings are one group.
  const payloadGroups = entry.findings.length > 0 ? [{ title: 'Payload', findings: entry.findings }] : [];
  const groups = schema ? payloadGroups : groupFindings(entry.findings);
  const checked = schema !== null || operation !== null;
  return (
    <div className="cpl-result" data-testid="payload-result">
      <p className="cpl-result__head">
        <span className={`cpl-badge cpl-badge--${entry.verdict}`} data-testid="payload-verdict">
          {VERDICT_TEXT[entry.verdict].label}
        </span>
        <span className="cpl-hint">
          {tiles.errors} {tiles.errors === 1 ? 'error' : 'errors'} · {tiles.warnings}{' '}
          {tiles.warnings === 1 ? 'warning' : 'warnings'} · {tiles.unchecked} unchecked
          {schema ? ` · schema ${schema.name ?? schema.pointer ?? ''}` : ''}
          {operation ? ` · ${operationName(operation)}, ${resolutionText(entry.resolution)}` : ''}
        </span>
      </p>
      {!checked && (
        <p data-testid="payload-unresolved">
          No operation was checked: {entry.resolution.reason || entry.reason || 'the request matches none of this version'}.
        </p>
      )}
      {checked && entry.verdict === 'passed' && groups.length === 0 && (
        <p>Every part that was sent fits the published spec.</p>
      )}
      {entry.verdict !== 'passed' && checked && entry.reason && <p className="cpl-hint">{entry.reason}</p>}
      {groups.map((group) => (
        <section key={group.title} aria-label={group.title}>
          <h6 className="cpl-caps">{group.title}</h6>
          <ul className="cpl-findings">
            {group.findings.map((finding, index) => (
              <FindingRow key={`${finding.code}${finding.exchangePointer}${index}`} finding={finding} spec={spec} />
            ))}
          </ul>
        </section>
      ))}
      {entry.unchecked.length > 0 && (
        <section aria-label="Not checked">
          <h6 className="cpl-caps">Not checked</h6>
          <ul className="cpl-findings">
            {entry.unchecked.map((part, index) => (
              <li key={`${part.exchangePointer}${index}`} className="cpl-finding">
                {part.reason} <span className="cpl-hint">at {part.exchangePointer || '/'}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
