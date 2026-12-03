'use client';

/**
 * SchemaEntryResult (SCT-9.5, #7480): one payload judged against one schema the way a contract
 * check judges it — the verdict, the schema, the strictness and reading it was judged under, four
 * tiles, the required properties the payload leaves out (by name), and each finding with **Spec
 * expects** beside **You sent**.
 *
 * The Test bench tab and **Check a payload → A schema** in Contracts both draw this, from the same
 * answer of `/api/schemas/validate`, so the same payload reads the same in both. Each finding is the
 * Check page's own block (`FindingBlock`); its place is a button that shows it in the payload editor.
 * Only a host that gives `onIgnore` (the Contracts page) offers **Ignore with a reason**.
 */

import { Badge } from '@/app/components/ui/Badge';
import { VERDICT_TEXT, type Finding, type IgnoreRule } from '@lib/contracts-check';
import {
  missingRequired,
  schemaExpectation,
  schemaSent,
  schemaTargetName,
  schemaTiles,
  type SchemaEntry,
} from '@lib/contracts-check-schema';
import { FindingBlock, Tile } from '@/app/components/ade/contractsCheck/ResultCard';

export interface SchemaEntryResultProps {
  /** The judged payload (`judgedEntry` of the validate answer). */
  entry: SchemaEntry;
  /** Show a finding's place in the payload editor. */
  onReveal?: (finding: Finding) => void;
  /** This check's ignore rules (a finding's `ignored.rule` indexes them); `[]` when there are none. */
  ignore?: readonly IgnoreRule[];
  /** Ignore a finding; without it no finding offers **Ignore with a reason**. */
  onIgnore?: (finding: Finding) => void;
  /** Stop ignoring by rule index; without it an ignored finding only says why. */
  onStopIgnoring?: (rule: number) => void;
  /** What the payload's side of a finding is called: **You sent** by default, **Case has** on a run. */
  sentLabel?: string;
}

/**
 * Render one judged payload.
 *
 * @param props - The entry, and what a finding can do.
 * @returns The result.
 */
export function SchemaEntryResult({ entry, onReveal, ignore = [], onIgnore, onStopIgnoring, sentLabel = 'You sent' }: SchemaEntryResultProps) {
  const tiles = schemaTiles(entry);
  const missing = missingRequired(entry);
  const name = schemaTargetName(entry);
  const judgedBy = [entry.profile, entry.mode ? `${entry.mode} reading` : null].filter(Boolean).join(' · ');
  return (
    <div className="ctk-entry" data-testid="schema-entry-result">
      <div className="ctk-operation" data-testid="schema-verdict-line">
        <Badge status={VERDICT_TEXT[entry.verdict].status} dot data-testid="schema-verdict">
          {VERDICT_TEXT[entry.verdict].label}
        </Badge>
        <span className="ctk-mono">schema {name}</span>
        {judgedBy ? <span className="ppub-hint">{judgedBy}</span> : null}
      </div>
      <div className="ctk-tiles" data-testid="schema-tiles">
        <Tile label="Errors" value={tiles.errors} />
        <Tile label="Warnings" value={tiles.warnings} />
        <Tile label="Unchecked" value={tiles.unchecked} />
        <Tile label="Ignored" value={tiles.ignored} />
      </div>

      {missing.length > 0 ? (
        <div className="ppub-hint" data-testid="schema-missing">
          Required, and missing:{' '}
          {missing.map((property, index) => (
            <span key={property}>
              {index > 0 ? ', ' : ''}
              <code className="ctk-code">{property}</code>
            </span>
          ))}
        </div>
      ) : null}

      {entry.verdict === 'passed' && tiles.errors === 0 && entry.findings.length === 0 ? (
        <div className="ctk-passed" data-testid="schema-passed">
          The payload fits <code className="ctk-code">{name}</code>.
        </div>
      ) : entry.reason && entry.unchecked.length === 0 ? (
        <div className="ppub-hint" data-testid="schema-reason">
          {entry.reason}
        </div>
      ) : null}

      {entry.findings.length > 0 ? (
        <ul className="ctk-findings" aria-label="Findings">
          {entry.findings.map((finding, position) => (
            <FindingBlock
              key={`${finding.code}${finding.exchangePointer}${position}`}
              finding={finding}
              expects={schemaExpectation(finding)}
              sent={schemaSent(finding)}
              rule={finding.ignored ? (ignore[finding.ignored.rule] ?? null) : null}
              sentLabel={sentLabel}
              onIgnore={onIgnore ? () => onIgnore(finding) : null}
              onStopIgnoring={onStopIgnoring ? () => finding.ignored && onStopIgnoring(finding.ignored.rule) : null}
              onReveal={onReveal ? () => onReveal(finding) : undefined}
            />
          ))}
        </ul>
      ) : null}

      {entry.unchecked.length > 0 ? (
        <section className="ctk-group" aria-label="Not checked">
          <h3 className="ctk-caps">Not checked</h3>
          <ul className="ctk-findings">
            {entry.unchecked.map((part) => (
              <li key={`${part.part}${part.exchangePointer}`} className="ctk-finding" data-testid="schema-unchecked-part">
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
