'use client';

/**
 * A discussion on one clause or on the agreement — CAG-1.4 (#6978): its threads, oldest first, each
 * with its replies, and a composer. **Reply** on a thread points the composer at it; **Comment**
 * opens a new thread. Used inside a clause's comment popover and for the agreement's general
 * discussion.
 *
 * Comments are never edited or deleted. When the agreement is not in review the composer is left
 * out and the threads are read-only.
 */

import * as React from 'react';
import { CornerDownRight, X } from 'lucide-react';
import { Button, Textarea } from '@/app/components/ui';
import {
  MAX_COMMENT_BODY,
  formatWhen,
  type AgreementComment,
  type CommentThread,
} from '@lib/agreement-negotiation';

/**
 * One comment.
 *
 * @param props - The comment, and whether it is a reply.
 * @returns The comment's block.
 */
function CommentBlock({ comment, reply = false }: { comment: AgreementComment; reply?: boolean }) {
  return (
    <div className="agn-comment" data-reply={reply ? 'true' : undefined} data-testid="agn-comment">
      <p className="agn-comment__meta">
        <span className="agn-comment__author">{comment.author || 'Someone'}</span>
        <span>
          {formatWhen(comment.created_at)} · on version {comment.version}
        </span>
      </p>
      <p className="agn-comment__body">{comment.body}</p>
    </div>
  );
}

/**
 * The threads and the composer.
 *
 * @param props - `threads` to show; `idPrefix` for the composer's ids (unique per discussion);
 *   `canComment` (the agreement is in review); `onSubmit` with the text and the thread replied to
 *   (`null` for a new thread), resolving to an error message or `null`; `emptyText` when there
 *   are no threads; `label` naming what the composer comments on.
 * @returns The discussion.
 */
export function CommentThreads({
  threads,
  idPrefix,
  canComment,
  onSubmit,
  emptyText,
  label,
}: {
  threads: readonly CommentThread[];
  idPrefix: string;
  canComment: boolean;
  onSubmit: (body: string, parentId: string | null) => Promise<string | null>;
  emptyText: string;
  label: string;
}) {
  const [text, setText] = React.useState('');
  const [replyTo, setReplyTo] = React.useState<AgreementComment | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [failure, setFailure] = React.useState<string | null>(null);
  const field = React.useRef<HTMLTextAreaElement | null>(null);

  const send = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!text.trim()) {
      setFailure('Write a comment first.');
      return;
    }
    setBusy(true);
    setFailure(null);
    const problem = await onSubmit(text.trim(), replyTo?.id ?? null);
    setBusy(false);
    if (problem) {
      setFailure(problem);
      return;
    }
    setText('');
    setReplyTo(null);
  };

  const startReply = (comment: AgreementComment) => {
    setReplyTo(comment);
    field.current?.focus();
  };

  const fieldId = `${idPrefix}-text`;
  return (
    <div className="agn-threads" data-testid={`${idPrefix}-threads`}>
      {threads.length === 0 ? (
        <p className="agr-note" data-testid={`${idPrefix}-empty`}>
          {emptyText}
        </p>
      ) : (
        <ul className="agn-thread-list">
          {threads.map((thread) => (
            <li key={thread.root.id} className="agn-thread" data-testid="agn-thread">
              <CommentBlock comment={thread.root} />
              {thread.replies.map((reply) => (
                <CommentBlock key={reply.id} comment={reply} reply />
              ))}
              {canComment ? (
                <Button
                  size="sm"
                  variant="ghost"
                  className="agn-thread__reply"
                  onClick={() => startReply(thread.root)}
                  data-testid="agn-reply"
                >
                  <CornerDownRight aria-hidden />
                  Reply
                </Button>
              ) : null}
            </li>
          ))}
        </ul>
      )}
      {canComment ? (
        <form onSubmit={send} noValidate className="agn-composer">
          {replyTo ? (
            <p className="agn-composer__replying" data-testid={`${idPrefix}-replying`}>
              <span>Replying to {replyTo.author || 'a comment'}</span>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => setReplyTo(null)}
                aria-label="Stop replying and start a new thread"
              >
                <X aria-hidden />
                New thread instead
              </Button>
            </p>
          ) : null}
          <label className="agn-composer__label" htmlFor={fieldId}>
            {replyTo ? 'Your reply' : label}
          </label>
          <Textarea
            id={fieldId}
            ref={field}
            rows={3}
            value={text}
            maxLength={MAX_COMMENT_BODY}
            onChange={(event) => setText(event.target.value)}
            aria-invalid={failure ? true : undefined}
            aria-describedby={failure ? `${fieldId}-error` : undefined}
            data-testid={`${idPrefix}-text`}
          />
          {failure ? (
            <p className="agr-error" id={`${fieldId}-error`} role="alert">
              {failure}
            </p>
          ) : null}
          <div className="agn-composer__actions">
            <Button
              type="submit"
              size="sm"
              disabled={busy}
              title={busy ? 'Sending the comment…' : undefined}
              data-testid={`${idPrefix}-send`}
            >
              {replyTo ? 'Reply' : 'Comment'}
            </Button>
          </div>
        </form>
      ) : null}
    </div>
  );
}
