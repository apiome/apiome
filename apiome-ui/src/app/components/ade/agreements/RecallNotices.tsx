'use client';

/**
 * The **Data recall** section of the Consent tab — CAG-2.5 (#6985).
 *
 * One row per recall notice a consent revocation sent: the shared class and who revoked consent,
 * the consumer parties told to delete or return the data, the deadline, and how far they got —
 * **Awaiting acknowledgement**, **Acknowledged**, **Deletion confirmed** (late when after the
 * deadline) or **Overdue** (escalated to the workspace administrators as a compliance violation; a
 * breach is opened). **Acknowledge** and **Confirm deletion** record a consumer party's steps. The
 * filter shows **Open** notices by default.
 */

import * as React from 'react';
import { RefreshCw } from 'lucide-react';
import {
  Badge,
  Button,
  EmptyState,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/app/components/ui';
import {
  RECALL_STATES,
  RECALL_STATE_IDS,
  RECALL_STATUSES,
  openSteps,
  recallDeadlineLine,
  type RecallNotice,
  type RecallState,
  type RecallStep,
} from '@lib/agreement-recall';
import { consentClassLine } from '@lib/agreement-consent';
import { fetchRecallNotices } from './agreementsApi';
import { RecallStepDialog } from './RecallStepDialog';

/** What the section has read. */
type Loaded =
  | { phase: 'loading' }
  | { phase: 'failed'; message: string }
  | { phase: 'ready'; notices: RecallNotice[]; more: boolean };

/**
 * The section.
 *
 * @param props - The agreement's id and consumer parties; `reloadKey`, bumped by the tab after a
 *   revocation so the new notice shows; `onChanged`, called after a step so the tab reloads.
 * @returns The section.
 */
export function RecallNotices({
  agreementId,
  consumers,
  reloadKey,
  onChanged,
}: {
  agreementId: string;
  consumers: readonly string[];
  reloadKey: number;
  onChanged: () => void;
}) {
  const [state, setState] = React.useState<RecallState>('open');
  const [loaded, setLoaded] = React.useState<Loaded>({ phase: 'loading' });
  // The time the deadlines count from, taken when the notices are read (not during render).
  const [now, setNow] = React.useState(() => Date.now());
  const [target, setTarget] = React.useState<{ notice: RecallNotice; step: RecallStep } | null>(
    null,
  );

  const load = React.useCallback(async () => {
    const answer = await fetchRecallNotices(agreementId, state);
    setNow(Date.now());
    if (answer.ok) setLoaded({ phase: 'ready', notices: answer.notices, more: answer.more });
    else setLoaded({ phase: 'failed', message: answer.message });
  }, [agreementId, state]);

  React.useEffect(() => {
    void load();
  }, [load, reloadKey]);

  let body: React.ReactNode;
  if (loaded.phase === 'loading') {
    body = <p className="agr-note">Reading the recall notices…</p>;
  } else if (loaded.phase === 'failed') {
    body = (
      <EmptyState
        variant="compact"
        surface={false}
        tone="danger"
        title="The recall notices could not be read"
        description={loaded.message}
        action={
          <Button variant="soft" onClick={() => void load()}>
            <RefreshCw aria-hidden />
            Try again
          </Button>
        }
      />
    );
  } else if (!loaded.notices.length) {
    body = (
      <EmptyState
        variant="compact"
        title={
          state === 'all'
            ? 'No data recalled'
            : `No ${RECALL_STATES[state].toLowerCase()} recall notices`
        }
        description={
          state === 'all'
            ? 'Revoking consent sends the consumer parties a recall notice. None was sent for this agreement.'
            : 'Choose All notices to see every recall this agreement sent.'
        }
        data-testid="agr-recall-empty"
      />
    );
  } else {
    body = (
      <div className="agr-table-wrap">
        <table className="agr-table" data-testid="agr-recall-notices">
          <caption className="sr-only">Data recall notices, newest first</caption>
          <thead>
            <tr>
              <th scope="col">Recalled data</th>
              <th scope="col">Consumer parties</th>
              <th scope="col">Deadline</th>
              <th scope="col">Status</th>
              <th scope="col">
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {loaded.notices.map((notice) => {
              const status = RECALL_STATUSES[notice.status];
              const steps = openSteps(notice);
              return (
                <tr key={notice.id} data-testid={`agr-recall-row-${notice.id}`}>
                  <td>
                    <span className="agc-party">
                      <span className="agc-party__name">{consentClassLine(notice)}</span>
                      <span className="agr-note">
                        {notice.granting_party} revoked consent: {notice.reason}
                      </span>
                    </span>
                  </td>
                  <td>{notice.consumer_parties.join(', ') || '—'}</td>
                  <td className="agr-num">
                    <span
                      className={
                        notice.status === 'overdue' ? 'agk-due agk-due--overdue' : 'agk-due'
                      }
                    >
                      {recallDeadlineLine(notice, now)}
                    </span>
                  </td>
                  <td>
                    <span className="agc-status">
                      <Badge
                        status={status.badge}
                        dot
                        data-testid={`agr-recall-status-${notice.id}`}
                      >
                        {status.label}
                      </Badge>
                      {notice.deletion_party ? (
                        <span className="agr-note">By {notice.deletion_party}</span>
                      ) : notice.acknowledged_party ? (
                        <span className="agr-note">By {notice.acknowledged_party}</span>
                      ) : null}
                      {notice.escalated_at ? (
                        <span className="agk-escalated">Escalated as a compliance violation</span>
                      ) : null}
                    </span>
                  </td>
                  <td className="agd-actions">
                    <span className="agk-actions">
                      {steps.acknowledge ? (
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => setTarget({ notice, step: 'acknowledge' })}
                          aria-label={`Acknowledge the recall of ${notice.class_name} data`}
                          data-testid={`agr-recall-acknowledge-${notice.id}`}
                        >
                          Acknowledge
                        </Button>
                      ) : null}
                      {steps.confirm ? (
                        <Button
                          variant="soft"
                          size="sm"
                          onClick={() => setTarget({ notice, step: 'confirm' })}
                          aria-label={`Confirm the deletion of ${notice.class_name} data`}
                          data-testid={`agr-recall-confirm-${notice.id}`}
                        >
                          Confirm deletion
                        </Button>
                      ) : null}
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    );
  }

  return (
    <section className="agc-section" aria-labelledby="agk-recall-title" data-testid="agr-recall">
      <div className="agc-section__head">
        <div className="agc-head__text">
          <h3 id="agk-recall-title" className="agr-section-title">
            Data recall
          </h3>
          <p className="agr-note">
            Revoking consent tells the consumer parties to delete or return the data by a deadline.
            A recall not confirmed in time is escalated to the workspace administrators.
          </p>
        </div>
        <div className="agc-filter">
          <label htmlFor="agr-recall-filter" className="agr-note">
            Show
          </label>
          <Select value={state} onValueChange={(value) => setState(value as RecallState)}>
            <SelectTrigger
              id="agr-recall-filter"
              className="agc-filter__trigger"
              data-testid="agr-recall-filter"
            >
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {RECALL_STATE_IDS.map((id) => (
                <SelectItem key={id} value={id}>
                  {RECALL_STATES[id]}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>
      {body}
      {loaded.phase === 'ready' && loaded.more ? (
        <p className="agr-note">Showing the newest 200 notices.</p>
      ) : null}
      <RecallStepDialog
        agreementId={agreementId}
        consumers={consumers}
        target={target}
        onOpenChange={(open) => {
          if (!open) setTarget(null);
        }}
        onDone={() => {
          setTarget(null);
          void load();
          onChanged();
        }}
      />
    </section>
  );
}
