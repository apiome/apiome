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
  // Gray, like a draft: an agreement that ran its course is not an error (CAG-1.6, #6980).
  expired: 'paused',
  terminated: 'archived',
  violated: 'failed',
  // Yellow: in effect, but a consent revocation suspended a shared class (CAG-2.5, #6985).
  partially_active: 'partial',
};
