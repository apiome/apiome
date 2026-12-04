'use client';

/**
 * The comment icon of one clause on the Negotiate tab — CAG-1.4 (#6978). It shows how many comments
 * the clause has and opens a Radix `Popover` holding the clause's threads and a composer, like a
 * margin comment in a document review.
 */

import * as React from 'react';
import * as Popover from '@radix-ui/react-popover';
import { MessageSquare, X } from 'lucide-react';
import { Button } from '@/app/components/ui';
import { countComments, type CommentThread } from '@lib/agreement-negotiation';
import { CommentThreads } from './CommentThreads';

/**
 * The comment button and its popover.
 *
 * @param props - `index` of the clause (for test ids), its `heading`, its `threads`, whether the
 *   agreement takes comments, and `onSubmit` (see {@link CommentThreads}).
 * @returns The button; the popover when open.
 */
export function ClauseComments({
  index,
  heading,
  threads,
  canComment,
  onSubmit,
}: {
  index: number;
  heading: string;
  threads: readonly CommentThread[];
  canComment: boolean;
  onSubmit: (body: string, parentId: string | null) => Promise<string | null>;
}) {
  const count = countComments(threads);
  const titleId = `agn-clause-${index}-comments-title`;
  return (
    <Popover.Root>
      <Popover.Trigger asChild>
        <Button
          size="sm"
          variant={count ? 'soft' : 'ghost'}
          aria-haspopup="dialog"
          aria-label={`Comments on ${heading}: ${count}`}
          data-testid={`agn-clause-${index}-comments`}
        >
          <MessageSquare aria-hidden />
          {count}
        </Button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          className="tnt-menu agn-pop"
          sideOffset={4}
          align="end"
          collisionPadding={16}
          aria-labelledby={titleId}
          data-testid={`agn-clause-${index}-popover`}
        >
          <div className="agn-pop__head">
            <h3 className="agn-pop__title" id={titleId}>
              Comments on {heading}
            </h3>
            <Popover.Close asChild>
              <Button size="sm" variant="ghost" aria-label="Close comments">
                <X aria-hidden />
              </Button>
            </Popover.Close>
          </div>
          <CommentThreads
            threads={threads}
            idPrefix={`agn-clause-${index}`}
            canComment={canComment}
            onSubmit={onSubmit}
            emptyText={
              canComment ? 'No comments on this clause yet.' : 'Nobody commented on this clause.'
            }
            label="Comment on this clause"
          />
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}
