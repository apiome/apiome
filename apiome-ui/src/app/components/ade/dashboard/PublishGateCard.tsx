/**
 * The frame the Publish dialog's testing-gate cards share — PFX-7.3 (#6963), SCT-7.1 (#7412).
 *
 * A heading with its icon, a status badge, and the two states every gate read has before it has an
 * answer: loading, and failed with a retry. What a card says is the gate's own; the frame only
 * keeps the cards drawn alike, side by side and never merged.
 */

import type { LucideIcon } from 'lucide-react';
import type { ReactNode } from 'react';
import { Badge } from '../../ui/Badge';
import { ErrorBanner } from '../../ui/ErrorState';
import { LoadingState } from '../../ui/LoadingState';
import type { StatusTone } from '../../ui/statusVocabulary';

export interface PublishGateCardProps {
  /** The gate's name, as the card's heading reads. */
  title: string;
  icon: LucideIcon;
  /** Prefix of the card's test ids: `<testId>-panel`, `-loading`, `-error`, `-status`. */
  testId: string;
  /** Set while the first answer is being read: what is being checked. */
  loading?: string | null;
  /** Set when the read failed. */
  error?: { title: string; description: string; onRetry: () => void } | null;
  /** The verdict's badge. */
  status?: { label: string; tone: StatusTone };
  /** Draw the warning hairline (the gate warns or blocks). */
  warn?: boolean;
  children?: ReactNode;
}

/**
 * Render one gate card. See {@link PublishGateCardProps}.
 *
 * @returns The card, its loading state, or its error banner.
 */
export function PublishGateCard({ title, icon: Icon, testId, loading, error, status, warn, children }: PublishGateCardProps) {
  if (error) return <ErrorBanner {...error} data-testid={`${testId}-error`} />;
  return (
    <div
      className={warn && !loading ? 'ver-gate ver-gate--warn' : 'ver-gate'}
      data-testid={loading ? `${testId}-loading` : `${testId}-panel`}
    >
      <div className="ver-gate__head">
        <h3 className="ver-gate__title">
          <Icon aria-hidden />
          {title}
        </h3>
        {!loading && status ? (
          <Badge variant={status.tone} data-testid={`${testId}-status`}>
            {status.label}
          </Badge>
        ) : null}
      </div>
      {loading ? (
        <LoadingState
          className="ver-gate__loading"
          minHeightClassName="min-h-0"
          spinnerSize="sm"
          message={loading}
        />
      ) : (
        children
      )}
    </div>
  );
}
