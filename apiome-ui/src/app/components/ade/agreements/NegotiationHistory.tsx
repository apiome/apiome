'use client';

/**
 * The **History** of the Negotiate tab — CAG-1.4 (#6978): every event of the agreement (created,
 * edited, submitted, each proposal and approval, activated) and every comment, newest first, each
 * with who did it, when, and the version the agreement was at. Nothing in it can be edited or
 * removed.
 */

import * as React from 'react';
import { History, MessageSquare } from 'lucide-react';
import { formatWhen, type HistoryEntry } from '@lib/agreement-negotiation';

/**
 * The timeline.
 *
 * @param props - The `entries`, newest first (`historyEntries`).
 * @returns The section.
 */
export function NegotiationHistory({ entries }: { entries: readonly HistoryEntry[] }) {
  return (
    <section className="agn-section" aria-labelledby="agn-history-title">
      <h2 id="agn-history-title" className="agr-section-title">
        History
      </h2>
      {entries.length === 0 ? (
        <p className="agr-note">Nothing has happened to this agreement yet.</p>
      ) : (
        <ol className="agn-history" data-testid="agn-history">
          {entries.map((entry) => {
            const Icon = entry.kind === 'comment' ? MessageSquare : History;
            return (
              <li key={entry.key} className="agn-history__item" data-kind={entry.kind}>
                <Icon className="agn-history__icon" aria-hidden />
                <div className="agn-history__text">
                  <p>
                    <span className="agn-history__actor">{entry.actor}</span> {entry.text}
                  </p>
                  {entry.detail ? <p className="agn-history__detail">{entry.detail}</p> : null}
                  <p className="agr-note">{formatWhen(entry.at)}</p>
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
