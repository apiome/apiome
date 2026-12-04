'use client';

/**
 * The **Negotiate** tab of an agreement — CAG-1.4 (#6978): the multi-party review of an agreement
 * before it is activated.
 *
 * - **Approvals** ({@link ApprovalChecklist}) — which parties have approved the current version;
 *   **Activate agreement** works once every provider and consumer has.
 * - **What changed** — when the current version came from a proposal, the previous version beside
 *   it ({@link AgreementDiffView}).
 * - **Clauses** — each clause with its comment icon ({@link ClauseComments}, a popover thread) and,
 *   while in review, **Propose change** / **Propose removal**; **Propose a clause** adds one. A
 *   proposal is reviewed as a diff and sent from {@link ProposeDialog}; it becomes the next version
 *   and every party approves again.
 * - **General discussion** — comments on the agreement as a whole.
 * - **History** ({@link NegotiationHistory}) — every event and comment.
 *
 * A draft shows **Submit for review** instead; once the agreement has left review the tab is
 * read-only. A write that lost a race with someone else's proposal (`412`) says so and reloads.
 */

import * as React from 'react';
import { Pencil, Plus, RefreshCw, Rocket, Send, Trash2 } from 'lucide-react';
import { Alert, Button, EmptyState } from '@/app/components/ui';
import {
  buildThreads,
  diffAgreement,
  historyEntries,
  proposalOf,
  threadsOn,
  type AgreementComment,
  type AgreementContentLike,
  type AgreementEvent,
  type ApprovalState,
} from '@lib/agreement-negotiation';
import { MAX_TERMS, summarizeTerm, termHeading, type AgreementTerm } from '@lib/agreements';
import type { AgreementFrameApi } from './AgreementFrame';
import { AgreementDiffView } from './AgreementDiffView';
import {
  addComment,
  fetchApprovals,
  fetchComments,
  fetchEvents,
  fetchVersion,
  moveAgreementStatus,
} from './agreementsApi';
import { ApprovalChecklist } from './ApprovalChecklist';
import { ClauseComments } from './ClauseComments';
import { CommentThreads } from './CommentThreads';
import { NegotiationHistory } from './NegotiationHistory';
import { ProposeDialog } from './ProposeDialog';
import { TermDialog } from './TermDialog';

/** What the page read besides the agreement itself. */
interface Loaded {
  approvals: ApprovalState;
  comments: AgreementComment[];
  moreComments: boolean;
  events: AgreementEvent[];
  /** The version before the current one, when the current one came from a proposal. */
  previous: AgreementContentLike | null;
}

/** Which clause the term dialog is open for: the one at `index`, or a new one (`null`). */
type Editing = { index: number | null } | null;

const STALE =
  'Someone else changed this agreement since you opened it. The page now shows their version; check it and try again.';

/**
 * The Negotiate tab.
 *
 * @param props - The agreement and the frame's `update`.
 * @returns The tab's content.
 */
export function NegotiationView({ agreement, update }: AgreementFrameApi) {
  const [loaded, setLoaded] = React.useState<Loaded | null>(null);
  const [failure, setFailure] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<{
    tone: 'warn' | 'danger';
    text: string;
  } | null>(null);
  const [status, setStatus] = React.useState('');
  const [busy, setBusy] = React.useState(false);
  const [editing, setEditing] = React.useState<Editing>(null);
  const [proposed, setProposed] = React.useState<AgreementTerm[] | null>(null);

  const { id, version } = agreement;
  const inReview = agreement.status === 'in_review';

  const load = React.useCallback(async () => {
    setFailure(null);
    const [approvals, comments, events] = await Promise.all([
      fetchApprovals(id),
      fetchComments(id),
      fetchEvents(id),
    ]);
    const failed = [approvals, comments, events].find((answer) => !answer.ok);
    if (failed && !failed.ok) {
      setFailure(failed.message);
      return;
    }
    if (!approvals.ok || !comments.ok || !events.ok) return;
    let previous: AgreementContentLike | null = null;
    if (version > 1 && proposalOf(events.events, version)) {
      const before = await fetchVersion(id, version - 1);
      if (before.ok) previous = before.version;
    }
    setLoaded({
      approvals: approvals.approvals,
      comments: comments.comments,
      moreComments: comments.more,
      events: events.events,
      previous,
    });
  }, [id, version]);

  // Read on arrival, and again whenever the agreement moves to another version or status.
  React.useEffect(() => {
    void load();
  }, [load, agreement.status]);

  /** Show that the page was behind, and bring the agreement and everything on the tab up to date. */
  const onStale = React.useCallback(() => {
    setNotice({ tone: 'warn', text: STALE });
    update();
    void load();
  }, [update, load]);

  const threads = React.useMemo(() => buildThreads(loaded?.comments ?? []), [loaded]);
  const entries = React.useMemo(
    () => historyEntries(loaded?.events ?? [], loaded?.comments ?? [], agreement.terms),
    [loaded, agreement.terms],
  );
  const whatChanged = React.useMemo(
    () => (loaded?.previous ? diffAgreement(loaded.previous, agreement) : null),
    [loaded, agreement],
  );
  const proposal = loaded ? proposalOf(loaded.events, version) : null;

  /**
   * Send a comment and add it to the page.
   *
   * @param body - The text.
   * @param termId - The clause, or `null` for the agreement.
   * @param parentId - The thread replied to, or `null`.
   * @returns What went wrong, or `null`.
   */
  const comment = async (
    body: string,
    termId: string | null,
    parentId: string | null,
  ): Promise<string | null> => {
    const answer = await addComment(id, body, { termId, parentId });
    if (!answer.ok) {
      if (answer.status === 409) {
        update();
        return 'This agreement is no longer in review, so it takes no more comments.';
      }
      return answer.message;
    }
    setLoaded((was) => (was ? { ...was, comments: [...was.comments, answer.comment] } : was));
    setStatus('Comment added.');
    return null;
  };

  /**
   * Submit the draft for review, or activate the agreement.
   *
   * @param action - `submit` or `activate`.
   */
  const move = async (action: 'submit' | 'activate') => {
    setBusy(true);
    setNotice(null);
    const answer = await moveAgreementStatus(id, action);
    setBusy(false);
    if (answer.ok) {
      update(answer.agreement);
      setStatus(
        action === 'submit'
          ? 'Submitted for review. Each party can now comment, propose changes and approve.'
          : 'The agreement is active.',
      );
      return;
    }
    if (answer.code === 'approvals_incomplete') {
      setNotice({ tone: 'warn', text: answer.message });
      void load();
    } else if (answer.status === 409) {
      onStale();
    } else {
      setNotice({ tone: 'danger', text: answer.message });
    }
  };

  /** The term dialog finished: build the proposed list and open the diff. */
  const onTermDone = (term: AgreementTerm) => {
    if (!editing) return;
    const next =
      editing.index === null
        ? [...agreement.terms, term]
        : agreement.terms.map((was, index) => (index === editing.index ? term : was));
    setEditing(null);
    setProposed(next);
  };

  if (failure) {
    return (
      <EmptyState
        variant="compact"
        surface={false}
        tone="danger"
        title="The negotiation could not be read"
        description={failure}
        action={
          <Button variant="soft" onClick={() => void load()}>
            <RefreshCw aria-hidden />
            Try again
          </Button>
        }
      />
    );
  }
  if (!loaded) {
    return (
      <p className="agr-note" data-testid="agn-loading">
        Reading the negotiation…
      </p>
    );
  }

  const general = threadsOn(threads, null);
  const canActivate = inReview && loaded.approvals.complete;
  return (
    <div className="agn" data-testid="agn">
      {agreement.status === 'draft' ? (
        <Alert variant="info" data-testid="agn-draft">
          <div className="agr-problem">
            <span>
              This agreement is a draft. Submit it for review to let each party comment, propose
              changes and approve. Once submitted it is changed through proposals only.
            </span>
            <Button
              onClick={() => void move('submit')}
              disabled={busy}
              title={busy ? 'Submitting the agreement…' : undefined}
              data-testid="agn-submit"
            >
              <Send aria-hidden />
              Submit for review
            </Button>
          </div>
        </Alert>
      ) : null}
      {!inReview && agreement.status !== 'draft' ? (
        <Alert variant="info" data-testid="agn-closed">
          The negotiation is closed: this agreement has left review. Its approvals, discussion and
          history are kept as they were.
        </Alert>
      ) : null}
      {notice ? (
        <Alert variant={notice.tone} data-testid="agn-notice">
          {notice.text}
        </Alert>
      ) : null}
      <p className="agr-note" role="status" data-testid="agn-status">
        {status}
      </p>

      <div className="agn-approvals">
        <ApprovalChecklist
          agreementId={id}
          state={loaded.approvals}
          onApproved={(approvals) => {
            setLoaded((was) => (was ? { ...was, approvals } : was));
            setStatus('Approval recorded.');
            void fetchEvents(id).then((answer) => {
              if (answer.ok) setLoaded((was) => (was ? { ...was, events: answer.events } : was));
            });
          }}
          onStale={onStale}
        />
        {inReview ? (
          <div className="agn-approvals__action">
            <Button
              onClick={() => void move('activate')}
              disabled={busy || !canActivate}
              title={
                !canActivate
                  ? `Waiting for the approval of ${loaded.approvals.missing.join(', ')}.`
                  : busy
                    ? 'Activating the agreement…'
                    : undefined
              }
              data-testid="agn-activate"
            >
              <Rocket aria-hidden />
              Activate agreement
            </Button>
          </div>
        ) : null}
      </div>

      {whatChanged && loaded.previous ? (
        <section className="agn-section" aria-labelledby="agn-changed-title">
          <h2 id="agn-changed-title" className="agr-section-title">
            What changed in version {version}
          </h2>
          <p className="agr-note" data-testid="agn-changed-by">
            Proposed by {proposal?.actor || 'someone'}
            {proposal?.reason ? `: ${proposal.reason}` : '.'}
          </p>
          <AgreementDiffView
            diff={whatChanged}
            beforeLabel={`Version ${version - 1}`}
            afterLabel={`Version ${version}`}
            caption={`Version ${version - 1} compared with version ${version}`}
            idPrefix="agn-changed"
          />
        </section>
      ) : null}

      <section className="agn-section" aria-labelledby="agn-clauses-title">
        <div className="agr-terms__head">
          <div>
            <h2 id="agn-clauses-title" className="agr-section-title">
              Clauses
            </h2>
            <p className="agr-note">
              {inReview
                ? 'Open a clause’s comments to discuss it, or propose a change to it.'
                : 'Each clause with the comments made on it.'}
            </p>
          </div>
          {inReview ? (
            <Button
              variant="outline"
              onClick={() => setEditing({ index: null })}
              disabled={agreement.terms.length >= MAX_TERMS}
              title={
                agreement.terms.length >= MAX_TERMS
                  ? `An agreement holds at most ${MAX_TERMS} clauses.`
                  : undefined
              }
              data-testid="agn-propose-clause"
            >
              <Plus aria-hidden />
              Propose a clause
            </Button>
          ) : null}
        </div>
        {agreement.terms.length === 0 ? (
          <p className="agr-note" data-testid="agn-no-clauses">
            This agreement has no SLA clauses.
          </p>
        ) : (
          <ul className="agn-clauses" data-testid="agn-clauses">
            {agreement.terms.map((term, index) => {
              const heading = termHeading(term);
              const termId = term.id ?? null;
              return (
                <li
                  key={term.id ?? index}
                  className="agn-clause"
                  data-testid={`agn-clause-${index}`}
                >
                  <div className="agn-clause__text">
                    <h3 className="agn-clause__title">{heading}</h3>
                    <p className="agn-clause__summary">{summarizeTerm(term)}</p>
                  </div>
                  <div className="agn-clause__actions">
                    {termId ? (
                      <ClauseComments
                        index={index}
                        heading={heading}
                        threads={threadsOn(threads, termId)}
                        canComment={inReview}
                        onSubmit={(body, parentId) => comment(body, termId, parentId)}
                      />
                    ) : null}
                    {inReview ? (
                      <>
                        <Button
                          size="sm"
                          variant="soft"
                          onClick={() => setEditing({ index })}
                          data-testid={`agn-clause-${index}-propose`}
                        >
                          <Pencil aria-hidden />
                          Propose change
                        </Button>
                        <Button
                          size="sm"
                          variant="danger-soft"
                          onClick={() =>
                            setProposed(agreement.terms.filter((_, at) => at !== index))
                          }
                          data-testid={`agn-clause-${index}-remove`}
                        >
                          <Trash2 aria-hidden />
                          Propose removal
                        </Button>
                      </>
                    ) : null}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section className="agn-section" aria-labelledby="agn-general-title">
        <h2 id="agn-general-title" className="agr-section-title">
          General discussion
        </h2>
        {loaded.moreComments ? (
          <p className="agr-note" data-testid="agn-more-comments">
            Showing the first {loaded.comments.length.toLocaleString('en-US')} comments. The REST
            API lists them all.
          </p>
        ) : null}
        <CommentThreads
          threads={general}
          idPrefix="agn-general"
          canComment={inReview}
          onSubmit={(body, parentId) => comment(body, null, parentId)}
          emptyText={
            inReview
              ? 'No comments on the agreement as a whole yet.'
              : 'Nobody commented on the agreement as a whole.'
          }
          label="Comment on the agreement"
        />
      </section>

      <NegotiationHistory entries={entries} />

      <TermDialog
        open={editing !== null}
        onOpenChange={(next) => (next ? null : setEditing(null))}
        term={editing && editing.index !== null ? (agreement.terms[editing.index] ?? null) : null}
        onSave={onTermDone}
        saveLabel="Review proposal"
      />
      <ProposeDialog
        agreement={agreement}
        terms={proposed}
        onOpenChange={(next) => (next ? null : setProposed(null))}
        onProposed={(next) => {
          update(next);
          setNotice(null);
          setStatus(
            `Proposal sent as version ${next.version}. Every party is asked to approve again.`,
          );
        }}
        onStale={onStale}
      />
    </div>
  );
}
