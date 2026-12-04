'use client';

/**
 * The **Preview** tab of an agreement — CAG-1.2 (#6976): the terms as a legal-style document.
 *
 * The agreement's title, its parties by role, when it is in effect, then a **Service levels**
 * article with one numbered section per clause, in the editor's order. Each section is the clause's
 * summary as a sentence, followed by what is measured, the exclusions, what happens to data on
 * termination and the clause's own description. Then the agreement's legal text (CAG-1.3, #6977) as
 * a **Terms and conditions** article, one paragraph per blank-line-separated block; a draft has
 * **Edit legal text** ({@link LegalTextDialog}). **Print** uses the browser's print.
 */

import * as React from 'react';
import { PencilLine, Printer } from 'lucide-react';
import { Button } from '@/app/components/ui';
import {
  STATUS_LABELS,
  summarizeTerm,
  termHeading,
  type Agreement,
  type AgreementTerm,
} from '@lib/agreements';
import { legalParagraphs } from '@lib/agreement-templates';
import type { AgreementFrameApi } from './AgreementFrame';
import { LegalTextDialog } from './LegalTextDialog';

/** How each role is named in the document. */
const ROLE_TITLES = { provider: 'Provider', consumer: 'Consumer', observer: 'Observer' } as const;

/**
 * A sentence from a summary: capital first letter (a percentile keeps its `p`), full stop.
 *
 * @param text - The summary.
 * @returns The sentence.
 */
function sentence(text: string): string {
  const trimmed = text.trim();
  if (!trimmed) return '';
  // A percentile (`p95 latency …`) keeps its lower case; anything else starts with a capital.
  const body = /^p\d/.test(trimmed) ? trimmed : trimmed.charAt(0).toUpperCase() + trimmed.slice(1);
  return /[.!?]$/.test(body) ? body : `${body}.`;
}

/**
 * The sentences of one clause, in reading order.
 *
 * @param term - The clause.
 * @returns The sentences.
 */
export function clauseSentences(term: AgreementTerm): string[] {
  const lines = [sentence(summarizeTerm(term))];
  if (term.scope?.trim()) lines.push(sentence(`Measurement: ${term.scope}`));
  if (term.exclusions?.trim())
    lines.push(sentence(`Excluded from the measurement: ${term.exclusions}`));
  if (term.description?.trim()) lines.push(sentence(term.description));
  return lines;
}

/**
 * When the agreement is in effect, in words.
 *
 * @param agreement - The agreement.
 * @returns The sentence.
 */
export function effectiveSentence(agreement: Agreement): string {
  const { effective_start: start, effective_end: end, renewal_date: renewal } = agreement;
  let text: string;
  if (start && end) text = `This agreement is in effect from ${start} to ${end}`;
  else if (start) text = `This agreement is in effect from ${start}, with no end date`;
  else if (end) text = `This agreement is in effect until ${end}`;
  else text = 'This agreement has no effective dates yet';
  return `${text}${renewal ? `, and is up for renewal on ${renewal}` : ''}.`;
}

/**
 * The agreement as a read-only, legal-style document: title, parties by role, effective dates, one
 * numbered section per clause and the legal text. The **Preview** tab shows it, and the **Sign**
 * tab (CAG-1.5, #6979) shows the same document above the signature block, so what a party signs is
 * what the preview showed.
 *
 * @param props - The agreement, and the test id of the article (`agr-preview` by default).
 * @returns The document.
 */
export function AgreementDocument({
  agreement,
  testId = 'agr-preview',
}: {
  agreement: Agreement;
  testId?: string;
}) {
  const paragraphs = legalParagraphs(agreement.legal_text);
  const roles = (['provider', 'consumer', 'observer'] as const).filter((role) =>
    agreement.parties.some((party) => party.role === role),
  );
  return (
    <article className="agr-doc" aria-labelledby="agr-doc-title" data-testid={testId}>
      <h2 id="agr-doc-title" className="agr-doc__title">
        {agreement.title}
      </h2>
      {agreement.description ? <p className="agr-doc__lead">{agreement.description}</p> : null}

      <h3 className="agr-doc__heading">Parties</h3>
      <dl className="agr-doc__parties">
        {roles.map((role) => (
          <div key={role} className="agr-doc__party">
            <dt>{ROLE_TITLES[role]}</dt>
            <dd>
              {agreement.parties
                .filter((party) => party.role === role)
                .map((party) =>
                  party.organization ? `${party.name} (${party.organization})` : party.name,
                )
                .join('; ')}
            </dd>
          </div>
        ))}
      </dl>
      <p className="agr-doc__text">{effectiveSentence(agreement)}</p>

      <h3 className="agr-doc__heading">Service levels</h3>
      {agreement.terms.length === 0 ? (
        <p className="agr-doc__text">No service levels have been agreed.</p>
      ) : (
        <ol className="agr-doc__clauses">
          {agreement.terms.map((term, index) => (
            <li
              key={term.id ?? index}
              className="agr-doc__clause"
              data-testid={`agr-preview-clause-${index}`}
            >
              <h4 className="agr-doc__clause-title">
                {index + 1}. {termHeading(term)}
              </h4>
              <p className="agr-doc__text">{clauseSentences(term).join(' ')}</p>
            </li>
          ))}
        </ol>
      )}

      {paragraphs.length ? (
        <section aria-labelledby="agr-doc-legal" data-testid="agr-preview-legal">
          <h3 id="agr-doc-legal" className="agr-doc__heading">
            Terms and conditions
          </h3>
          {paragraphs.map((paragraph, index) => (
            <p key={index} className="agr-doc__text agr-doc__legal">
              {paragraph}
            </p>
          ))}
        </section>
      ) : null}
    </article>
  );
}

/**
 * The Preview tab.
 *
 * @param props - The agreement.
 * @returns The document.
 */
export function TermsPreview({ agreement, update }: AgreementFrameApi) {
  const [editing, setEditing] = React.useState(false);
  return (
    <div className="agr-preview">
      <div className="agr-preview__bar">
        <p className="agr-note">
          {STATUS_LABELS[agreement.status]} · version {agreement.version}
        </p>
        <div className="agr-preview__actions">
          {agreement.status === 'draft' ? (
            <Button
              size="sm"
              variant="soft"
              onClick={() => setEditing(true)}
              data-testid="agr-preview-edit-legal"
            >
              <PencilLine aria-hidden />
              Edit legal text
            </Button>
          ) : null}
          <Button
            size="sm"
            variant="soft"
            onClick={() => window.print()}
            data-testid="agr-preview-print"
          >
            <Printer aria-hidden />
            Print
          </Button>
        </div>
      </div>
      <AgreementDocument agreement={agreement} />
      <LegalTextDialog
        open={editing}
        onOpenChange={setEditing}
        agreement={agreement}
        onSaved={(next) => update(next)}
      />
    </div>
  );
}
