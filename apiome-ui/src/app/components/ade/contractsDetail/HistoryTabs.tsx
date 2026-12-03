'use client';

/**
 * The **Runs** and **Revisions** tabs of a contract's page (SCT-6.4, #7406), to
 * `docs/mockups/contract-testing/contract.html`.
 *
 * - {@link RunsTab}: the contract's newest runs — number, version, what started it, verdict, when; a
 *   run's number opens its page and the foot links every run of the contract (SCT-6.5).
 * - {@link RevisionsTab}: every revision of its cases — who changed what and when — and, beside
 *   it, what the chosen revision changed, as a diff of its cases against the revision before.
 *
 * Both read through the page's proxies and hold only what they read.
 */

import * as React from 'react';
import Link from 'next/link';
import { Badge, EmptyState, ErrorBanner, SkeletonTableRows } from '@/app/components/ui';
import { formatRunWhen } from '@lib/contracts-overview';
import {
  revisionChange,
  revisionDiff,
  revisionName,
  runTrigger,
  runVerdict,
  type RevisionDiff,
  type RevisionRow,
  type RunRow,
} from '@lib/contracts-detail';
import { runRoute, runsRoute } from '@lib/contracts-runs';
import { failed, fetchRevision, fetchRevisions, fetchRuns } from './detailApi';
import { runLiveMark } from '@lib/contracts-live';

/** How many runs the Runs tab lists. */
export const RUNS_SHOWN = 10;

/**
 * The Runs tab: the contract's newest runs.
 *
 * @param props - The contract's handle, and a number that changes when the runs should be read again.
 * @returns The table.
 */
export function RunsTab({ slug, version }: { slug: string; version: number }) {
  const [runs, setRuns] = React.useState<RunRow[] | null>(null);
  const [error, setError] = React.useState<string | null>(null);

  const load = React.useCallback(async () => {
    setRuns(null);
    setError(null);
    const answer = await fetchRuns(slug, RUNS_SHOWN);
    if (failed(answer)) setError(answer.failure);
    else setRuns(answer);
  }, [slug]);

  React.useEffect(() => {
    void load();
  }, [load, version]);

  if (error) {
    return <ErrorBanner title="Could not load the runs." description={error} onRetry={() => void load()} retryLabel="Try again" data-testid="ctd-runs-error" />;
  }
  if (runs !== null && runs.length === 0) {
    return (
      <EmptyState
        variant="compact"
        titleAs="h2"
        title="No runs yet"
        description="Run now checks every enabled case against the versions the policy names."
        data-testid="ctd-runs-empty"
      />
    );
  }
  return (
    <section className="ctx-table-wrap" aria-label="Runs of this contract" data-testid="ctd-runs">
      <div className="ppx__table-wrap">
        <table className="ppx__table ctx-table">
          <caption className="sr-only">The newest runs of this contract</caption>
          <thead>
            <tr>
              <th scope="col">Run</th>
              <th scope="col">Version</th>
              <th scope="col">Revision</th>
              <th scope="col">Started by</th>
              <th scope="col">Verdict</th>
              <th scope="col">When</th>
            </tr>
          </thead>
          {runs === null ? (
            <SkeletonTableRows columns={['3rem', '5rem', '3rem', '30%', '8rem', '9rem']} data-testid="ctd-runs-skeleton" />
          ) : (
            <tbody>
              {runs.map((run) => {
                const verdict = runVerdict(run);
                return (
                  <tr key={run.number} data-testid={`ctd-run-${run.number}`}>
                    <th scope="row" className="ctc-num">
                      <Link className="ctk-link" href={runRoute(slug, run.number)}>
                        #{run.number}
                      </Link>
                    </th>
                    <td className="ppx__mono">{run.version_label ?? '—'}</td>
                    <td className="ctc-num">{revisionName(run.revision_number)}</td>
                    <td>
                      {runTrigger(run)}
                      {runLiveMark(run) ? (
                        <span className="crn-live-mark" data-testid={`ctd-run-live-${run.number}`}>
                          {runLiveMark(run)}
                        </span>
                      ) : null}
                    </td>
                    <td>
                      <Badge status={verdict.status} dot>
                        {verdict.label}
                      </Badge>
                    </td>
                    <td className="ppx__when">{formatRunWhen(run.finished_at ?? run.started_at)}</td>
                  </tr>
                );
              })}
            </tbody>
          )}
        </table>
      </div>
      {runs !== null ? (
        <div className="ctx-table-foot">
          <span className="ppx__meta" data-testid="ctd-runs-count">
            {runs.length < RUNS_SHOWN ? `${runs.length === 1 ? '1 run' : `${runs.length} runs`}` : `The newest ${RUNS_SHOWN} runs`} ·{' '}
            <Link className="ctk-link" href={runsRoute({ contract: slug, date: 'any' })} data-testid="ctd-runs-all">
              Every run of this contract
            </Link>
          </span>
        </div>
      ) : null}
    </section>
  );
}

/** What the diff pane shows. */
type DiffState = { number: number; diff: RevisionDiff | null; error: string | null };

/**
 * The Revisions tab: the revisions, and what the chosen one changed.
 *
 * @param props - The contract's handle, a number that changes when the revisions should be read
 *   again, and the revision to open on (the newest when left out).
 * @returns The table and the diff.
 */
export function RevisionsTab({ slug, version, initial }: { slug: string; version: number; initial?: number | null }) {
  const [revisions, setRevisions] = React.useState<RevisionRow[] | null>(null);
  const [more, setMore] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [shown, setShown] = React.useState<DiffState | null>(null);

  const open = React.useCallback(
    async (number: number) => {
      setShown({ number, diff: null, error: null });
      const [after, before] = await Promise.all([fetchRevision(slug, number), number > 1 ? fetchRevision(slug, number - 1) : Promise.resolve(null)]);
      const problem = failed(after) ? after.failure : before && failed(before) ? before.failure : null;
      setShown((current) => {
        if (!current || current.number !== number) return current;
        if (problem || failed(after) || (before && failed(before))) return { number, diff: null, error: problem };
        return { number, diff: revisionDiff(before ? before.cases : [], after.cases), error: null };
      });
    },
    [slug],
  );

  const load = React.useCallback(async () => {
    setRevisions(null);
    setError(null);
    const answer = await fetchRevisions(slug);
    if (failed(answer)) {
      setError(answer.failure);
      return;
    }
    setRevisions(answer.items);
    setMore(answer.next_before !== null);
    const first = answer.items.find((item) => item.number === initial) ?? answer.items[0];
    if (first) void open(first.number);
  }, [slug, initial, open]);

  React.useEffect(() => {
    void load();
  }, [load, version]);

  if (error) {
    return (
      <ErrorBanner title="Could not load the revisions." description={error} onRetry={() => void load()} retryLabel="Try again" data-testid="ctd-revisions-error" />
    );
  }
  if (revisions !== null && revisions.length === 0) {
    return (
      <EmptyState
        variant="compact"
        titleAs="h2"
        title="No revisions yet"
        description="A revision is saved each time the cases change."
        data-testid="ctd-revisions-empty"
      />
    );
  }
  return (
    <div className="ctd-split" data-testid="ctd-revisions">
      <section className="ctx-table-wrap" aria-label="Revisions">
        <div className="ppx__table-wrap">
          <table className="ppx__table ctx-table">
            <caption className="sr-only">Revisions of this contract’s cases, newest first</caption>
            <thead>
              <tr>
                <th scope="col">Revision</th>
                <th scope="col">Change</th>
                <th scope="col">By</th>
                <th scope="col">When</th>
              </tr>
            </thead>
            {revisions === null ? (
              <SkeletonTableRows columns={['3rem', '45%', '25%', '9rem']} data-testid="ctd-revisions-skeleton" />
            ) : (
              <tbody>
                {revisions.map((revision) => (
                  <tr key={revision.number} aria-selected={shown?.number === revision.number} data-testid={`ctd-revision-${revision.number}`}>
                    <th scope="row">
                      <button
                        type="button"
                        className="ctc-link ppx__mono"
                        aria-label={`Show what ${revisionName(revision.number)} changed`}
                        onClick={() => void open(revision.number)}
                        data-testid={`ctd-revision-open-${revision.number}`}
                      >
                        {revisionName(revision.number)}
                      </button>
                    </th>
                    <td>{revisionChange(revision)}</td>
                    <td>{revision.author_label ?? <span className="ppx__muted">—</span>}</td>
                    <td className="ppx__when">{formatRunWhen(revision.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            )}
          </table>
        </div>
        {more ? (
          <div className="ctx-table-foot">
            <span className="ppx__meta">The newest 50 revisions.</span>
          </div>
        ) : null}
      </section>

      <section className="ppub-card ctd-diff" aria-label={shown ? `What ${revisionName(shown.number)} changed` : 'What the revision changed'} data-testid="ctd-diff">
        {shown ? (
          <>
            <h2 className="ppub-caps" data-testid="ctd-diff-title">
              {shown.number > 1 ? `${revisionName(shown.number - 1)} → ${revisionName(shown.number)}` : `${revisionName(1)} · the first cases`}
            </h2>
            {shown.error ? (
              <ErrorBanner
                title="Could not load the revision."
                description={shown.error}
                onRetry={() => void open(shown.number)}
                retryLabel="Try again"
                data-testid="ctd-diff-error"
              />
            ) : shown.diff === null ? (
              <p className="ppub-hint" role="status">
                Reading the cases…
              </p>
            ) : (
              <>
                <p className="ctd-diff__summary" data-testid="ctd-diff-summary">
                  {shown.diff.summary}
                </p>
                {shown.diff.lines.length > 0 ? (
                  <pre className="ctk-pre ctd-diff__code" tabIndex={0} aria-label="Case diff" data-testid="ctd-diff-lines">
                    {shown.diff.lines.map((line, index) => (
                      <span key={index} className={`ctd-diff__line ctd-diff__line--${line.kind}`}>
                        {line.kind === 'add' ? '+ ' : line.kind === 'del' ? '- ' : '  '}
                        {line.text}
                        {'\n'}
                      </span>
                    ))}
                  </pre>
                ) : null}
              </>
            )}
          </>
        ) : (
          <p className="ppub-hint">Choose a revision to see what it changed.</p>
        )}
      </section>
    </div>
  );
}
