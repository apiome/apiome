/**
 * The badge word of each agreement status — CAG-1.2 (#6976) — through the shared status
 * vocabulary (`ui/statusVocabulary.ts`), so a status has one colour on every agreements screen.
 */

import type { AgreementStatus } from '@lib/agreements';

/** The status-vocabulary word a `Badge` is given for each agreement status. */
export const AGREEMENT_STATUS_BADGE: Readonly<Record<AgreementStatus, string>> = {
  draft: 'draft',
  in_review: 'review',
  active: 'active',
  expired: 'sunset',
  terminated: 'archived',
  violated: 'failed',
};
