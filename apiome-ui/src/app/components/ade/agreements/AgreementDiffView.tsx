'use client';

/**
 * The diff of two contents of an agreement — CAG-1.4 (#6978): for every clause that differs, the
 * current wording beside the proposed one, then the other fields that changed. Used before a
 * proposal is sent ("current vs. proposed") and after ("what changed in version N").
 */

import * as React from 'react';
import { Badge } from '@/app/components/ui';
import {
  changeLabel,
  termLine,
  type AgreementDiff,
  type TermChange,
} from '@lib/agreement-negotiation';
import { termHeading } from '@lib/agreements';

/** The status-vocabulary word each kind of change wears. */
const CHANGE_BADGE: Readonly<Record<TermChange['kind'], string>> = {
  added: 'active',
  removed: 'failed',
  changed: 'review',
  unchanged: 'draft',
};

/**
 * The diff.
 *
 * @param props - The `diff`; the column headings (`beforeLabel`, `afterLabel`); `caption` for the
 *   table; `idPrefix` for test ids.
 * @returns A table of the clauses that differ and a list of the other fields, or a note that
 *   nothing differs.
 */
export function AgreementDiffView({
  diff,
  beforeLabel,
  afterLabel,
  caption,
  idPrefix,
}: {
  diff: AgreementDiff;
  beforeLabel: string;
  afterLabel: string;
  caption: string;
  idPrefix: string;
}) {
  const changes = diff.terms.filter((change) => change.kind !== 'unchanged');
  const same = diff.terms.length - changes.length;
  if (!diff.changed) {
    return (
      <p className="agr-note" data-testid={`${idPrefix}-same`}>
        Nothing differs.
      </p>
    );
  }
  return (
    <div className="agn-diff" data-testid={idPrefix}>
      {changes.length ? (
        <div className="agr-table-wrap" tabIndex={0} role="group" aria-label={caption}>
          <table className="agr-table agn-diff__table">
            <caption className="sr-only">{caption}</caption>
            <thead>
              <tr>
                <th scope="col">Clause</th>
                <th scope="col">Change</th>
                <th scope="col">{beforeLabel}</th>
                <th scope="col">{afterLabel}</th>
              </tr>
            </thead>
            <tbody>
              {changes.map((change, index) => {
                const term = change.after ?? change.before;
                return (
                  <tr
                    key={`${change.kind}-${term?.id ?? index}`}
                    data-change={change.kind}
                    data-testid={`${idPrefix}-row`}
                  >
                    <th scope="row">{term ? termHeading(term) : 'Clause'}</th>
                    <td>
                      <Badge status={CHANGE_BADGE[change.kind]}>{changeLabel(change)}</Badge>
                    </td>
                    <td className="agn-diff__before">{termLine(change.before)}</td>
                    <td className="agn-diff__after">{termLine(change.after)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : null}
      {diff.fields.length ? (
        <dl className="agn-diff__fields">
          {diff.fields.map((field) => (
            <div key={field.label} className="agn-diff__field" data-testid={`${idPrefix}-field`}>
              <dt>{field.label}</dt>
              <dd>
                <span className="agn-diff__before">{field.before}</span>
                <span aria-hidden> → </span>
                <span className="sr-only"> changes to </span>
                <span className="agn-diff__after">{field.after}</span>
              </dd>
            </div>
          ))}
        </dl>
      ) : null}
      {same ? (
        <p className="agr-note">
          {same} {same === 1 ? 'clause is' : 'clauses are'} unchanged.
        </p>
      ) : null}
    </div>
  );
}
